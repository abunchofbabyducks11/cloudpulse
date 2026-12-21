"""FastAPI application factory and REST endpoints."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from cloudpulse.api.schemas import (
    CheckItem,
    CheckList,
    LastCheck,
    ReadyResponse,
    ServiceItem,
    ServiceList,
    SummaryResponse,
)
from cloudpulse.config import Settings
from cloudpulse.domain.models import (
    CheckRecord,
    CheckStatus,
    ServiceConfig,
)
from cloudpulse.monitoring.checker import HttpChecker
from cloudpulse.monitoring.scheduler import Scheduler, ServiceChecker, utc_now
from cloudpulse.monitoring.url_guard import UrlGuard
from cloudpulse.observability.logging import request_id_var
from cloudpulse.observability.metrics import Metrics
from cloudpulse.storage.cursor import InvalidCursorError
from cloudpulse.storage.repository import CheckRepository

logger = logging.getLogger(__name__)

_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_IGNORED_LOG_PATHS = {"/health/live", "/health/ready", "/metrics"}
_WINDOW_DURATIONS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "24h": timedelta(hours=24),
}


def _problem_response(
    request: Request,
    status_code: int,
    title: str,
    detail: str,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": title,
            "status": status_code,
            "detail": detail,
            "instance": request.url.path,
            "request_id": request_id_var.get(),
        },
    )


def _to_check_item(record: CheckRecord) -> CheckItem:
    return CheckItem(
        scheduled_at=record.scheduled_at,
        completed_at=record.completed_at,
        status=record.result.status,
        latency_ms=record.result.latency_ms,
        http_status=record.result.http_status,
        error_code=record.result.error_code,
    )


def _to_service_item(
    service: ServiceConfig,
    latest: CheckRecord | None,
) -> ServiceItem:
    current_status: Literal["up", "degraded", "down", "unknown"] = (
        latest.result.status.value if latest is not None else "unknown"
    )
    last_check = None
    if latest is not None:
        last_check = LastCheck(
            scheduled_at=latest.scheduled_at,
            completed_at=latest.completed_at,
            status=latest.result.status,
            latency_ms=latest.result.latency_ms,
            http_status=latest.result.http_status,
            error_code=latest.result.error_code,
        )
    return ServiceItem(
        id=service.id,
        name=service.name,
        url=service.url,
        method=service.method,
        enabled=service.enabled,
        interval_seconds=service.interval_seconds,
        timeout_seconds=service.timeout_seconds,
        degraded_latency_ms=service.degraded_latency_ms,
        current_status=current_status,
        last_check=last_check,
    )


def _normalize_utc(value: datetime, field_name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone offset")
    return value.astimezone(UTC)


def create_app(
    settings: Settings,
    services: Sequence[ServiceConfig],
    repository: CheckRepository,
    *,
    metrics: Metrics | None = None,
    checker: ServiceChecker | None = None,
    start_scheduler: bool = True,
    clock: Callable[[], datetime] = utc_now,
) -> FastAPI:
    """Create the API app with injected settings, configuration and storage."""
    service_ids = [service.id for service in services]
    if len(service_ids) != len(set(service_ids)):
        raise ValueError("service ids must be unique")

    service_map = {service.id: service for service in services}
    sorted_services = tuple(sorted(services, key=lambda service: service.id))
    metrics = metrics if metrics is not None else Metrics()

    scheduler: Scheduler | None = None
    if start_scheduler:
        scheduler = Scheduler(
            sorted_services,
            checker if checker is not None else HttpChecker(UrlGuard()),
            repository,
            max_concurrency=settings.max_concurrency,
            shutdown_timeout=settings.shutdown_timeout,
            metrics=metrics,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop_event = asyncio.Event()
        task: asyncio.Task[None] | None = None
        app.state.stop_event = stop_event
        app.state.scheduler_task = None

        if scheduler is not None:
            task = asyncio.create_task(scheduler.run(stop_event), name="cloudpulse-scheduler")
            app.state.scheduler_task = task

        try:
            yield
        finally:
            stop_event.set()
            if task is not None:
                try:
                    await task
                except Exception:
                    logger.exception("Scheduler stopped with an error")

    app = FastAPI(
        title="CloudPulse",
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.services = service_map
    app.state.repository = repository
    app.state.metrics = metrics
    app.state.clock = clock
    app.state.scheduler = scheduler

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return _problem_response(request, 422, "Validation Error", "Request validation failed")

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _problem_response(request, exc.status_code, "HTTP Error", str(exc.detail))

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
        incoming = request.headers.get("x-request-id")
        request_id = (
            incoming if incoming and _REQUEST_ID_PATTERN.fullmatch(incoming) else uuid.uuid4().hex
        )
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception(
                "unhandled request error",
                extra={"method": request.method, "path": request.url.path},
            )
            request_id_var.reset(token)
            raise

        duration = time.perf_counter() - started
        response.headers["X-Request-ID"] = request_id
        path = request.url.path
        if path not in _IGNORED_LOG_PATHS:
            route = getattr(request.scope.get("route"), "path", None) or "unmatched"
            metrics.observe_http_request(request.method, route, response.status_code, duration)
            logger.info(
                "request completed",
                extra={
                    "method": request.method,
                    "path": path,
                    "status_code": response.status_code,
                    "duration_ms": round(duration * 1000, 2),
                },
            )
        request_id_var.reset(token)
        return response

    @app.get("/health/live")
    async def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", response_model=ReadyResponse)
    async def health_ready(request: Request) -> JSONResponse:
        checks: dict[str, str] = {}
        try:
            await asyncio.wait_for(repository.ping(), timeout=1.0)
            checks["storage"] = "ok"
        except Exception:
            checks["storage"] = "failed"

        scheduler_task = getattr(request.app.state, "scheduler_task", None)
        if scheduler_task is not None:
            checks["scheduler"] = "ok" if not scheduler_task.done() else "failed"

        ready = all(value == "ok" for value in checks.values())
        payload = ReadyResponse(
            status="ready" if ready else "not_ready",
            checks=checks,
            version=settings.app_version,
        )
        return JSONResponse(
            status_code=200 if ready else 503,
            content=payload.model_dump(),
        )

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint() -> Response:
        body, content_type = metrics.render()
        return Response(content=body, headers={"Content-Type": content_type})

    @app.get("/api/v1/services", response_model=ServiceList)
    async def list_services(
        enabled: bool | None = Query(None),
        status: Literal["up", "degraded", "down", "unknown"] | None = Query(None),
    ) -> ServiceList:
        candidates = [
            service for service in sorted_services if enabled is None or service.enabled is enabled
        ]
        latest_records = await asyncio.gather(
            *(repository.latest_for_service(service.id) for service in candidates)
        )
        items = [
            _to_service_item(service, latest)
            for service, latest in zip(candidates, latest_records, strict=True)
        ]
        if status is not None:
            items = [item for item in items if item.current_status == status]
        return ServiceList(items=items, count=len(items))

    @app.get("/api/v1/services/{service_id}", response_model=ServiceItem)
    async def get_service(request: Request, service_id: str) -> ServiceItem | JSONResponse:
        service = service_map.get(service_id)
        if service is None:
            return _problem_response(
                request, 404, "Service Not Found", f"Service {service_id!r} is not configured"
            )
        latest = await repository.latest_for_service(service_id)
        return _to_service_item(service, latest)

    @app.get("/api/v1/services/{service_id}/checks", response_model=CheckList)
    async def get_checks(
        request: Request,
        service_id: str,
        from_: Annotated[datetime | None, Query(alias="from")] = None,
        to: datetime | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        cursor: str | None = None,
    ) -> CheckList | JSONResponse:
        if service_id not in service_map:
            return _problem_response(
                request, 404, "Service Not Found", f"Service {service_id!r} is not configured"
            )

        now = _normalize_utc(clock(), "now")
        try:
            to_utc = _normalize_utc(to if to is not None else now, "to")
            from_utc = _normalize_utc(
                from_ if from_ is not None else to_utc - timedelta(hours=24), "from"
            )
        except ValueError as exc:
            return _problem_response(request, 400, "Invalid Time Range", str(exc))

        retention = timedelta(days=settings.retention_days)
        cutoff = now - retention
        if from_utc > to_utc:
            return _problem_response(
                request, 400, "Invalid Time Range", "'from' must not be after 'to'"
            )
        if from_utc < cutoff:
            return _problem_response(
                request,
                400,
                "Invalid Time Range",
                f"'from' must be within the last {settings.retention_days} days",
            )
        if to_utc - from_utc > retention:
            return _problem_response(
                request,
                400,
                "Invalid Time Range",
                f"time range must not exceed {settings.retention_days} days",
            )

        try:
            page = await repository.list_for_service(
                service_id,
                start=from_utc,
                end=to_utc,
                limit=limit,
                cursor=cursor,
            )
        except InvalidCursorError:
            return _problem_response(
                request, 400, "Invalid Cursor", "The pagination cursor is invalid"
            )

        return CheckList(
            items=[_to_check_item(record) for record in page.records],
            next_cursor=page.next_cursor,
        )

    @app.get("/api/v1/services/{service_id}/summary", response_model=SummaryResponse)
    async def get_summary(
        request: Request,
        service_id: str,
        window: Literal["1h", "6h", "24h"] = "24h",
    ) -> SummaryResponse | JSONResponse:
        if service_id not in service_map:
            return _problem_response(
                request, 404, "Service Not Found", f"Service {service_id!r} is not configured"
            )

        end = _normalize_utc(clock(), "now")
        start = end - _WINDOW_DURATIONS[window]

        records: list[CheckRecord] = []
        cursor: str | None = None
        while True:
            page = await repository.list_for_service(
                service_id,
                start=start,
                end=end,
                limit=1000,
                cursor=cursor,
            )
            records.extend(page.records)
            cursor = page.next_cursor
            if cursor is None or len(records) >= 3000:
                break

        up = sum(1 for record in records if record.result.status is CheckStatus.UP)
        degraded = sum(1 for record in records if record.result.status is CheckStatus.DEGRADED)
        down = sum(1 for record in records if record.result.status is CheckStatus.DOWN)
        total = len(records)

        latencies = sorted(
            record.result.latency_ms
            for record in records
            if record.result.status is not CheckStatus.DOWN
        )
        availability_pct = round((up + degraded) / total * 100, 2) if total else None
        avg_latency_ms = round(sum(latencies) / len(latencies), 2) if latencies else None
        p95_latency_ms = None
        if latencies:
            index = max(0, math.ceil(0.95 * len(latencies)) - 1)
            p95_latency_ms = latencies[index]

        return SummaryResponse(
            service_id=service_id,
            window_start=start,
            window_end=end,
            checks_total=total,
            up=up,
            degraded=degraded,
            down=down,
            availability_pct=availability_pct,
            avg_latency_ms=avg_latency_ms,
            p95_latency_ms=p95_latency_ms,
        )

    return app
