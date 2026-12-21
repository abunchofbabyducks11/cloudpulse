"""Periodic scheduling of service health checks."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Protocol

from cloudpulse.domain.models import (
    CheckRecord,
    CheckResult,
    CheckStatus,
    ErrorCode,
    ServiceConfig,
)
from cloudpulse.storage.repository import CheckRepository

logger = logging.getLogger(__name__)

WaitForWakeup = Callable[[float, asyncio.Event], Awaitable[None]]


class ServiceChecker(Protocol):
    """Anything that can check one configured service."""

    async def check(self, service: ServiceConfig) -> CheckResult: ...


class SchedulerMetrics(Protocol):
    """Metrics hooks used by the scheduler."""

    def record_check(self, service_id: str, result: CheckResult) -> None: ...

    def record_scheduler_cycle(self, timestamp_seconds: float, in_flight: int) -> None: ...


def utc_now() -> datetime:
    """Return the current timezone-aware UTC time."""
    return datetime.now(UTC)


def _require_aware(now: datetime) -> None:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")


def current_slot(now: datetime, interval_seconds: int) -> datetime:
    """Return the UTC start of the interval bucket containing now."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    _require_aware(now)

    whole_seconds = math.floor(now.timestamp())
    slot_seconds = whole_seconds - (whole_seconds % interval_seconds)
    return datetime.fromtimestamp(slot_seconds, tz=UTC)


def seconds_until_next_boundary(now: datetime, interval_seconds: int) -> float:
    """Return the positive number of seconds until the next interval boundary."""
    slot = current_slot(now, interval_seconds)
    next_boundary = slot + timedelta(seconds=interval_seconds)
    return (next_boundary - now).total_seconds()


async def _wait_for_wakeup(delay: float, stop_event: asyncio.Event) -> None:
    if delay <= 0:
        return
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=delay)
    except TimeoutError:
        pass


class Scheduler:
    """Run checks on aligned slots and persist their results."""

    def __init__(
        self,
        services: Sequence[ServiceConfig],
        checker: ServiceChecker,
        repository: CheckRepository,
        *,
        max_concurrency: int = 8,
        shutdown_timeout: float = 10.0,
        clock: Callable[[], datetime] = utc_now,
        wait: WaitForWakeup | None = None,
        metrics: SchedulerMetrics | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        if shutdown_timeout < 0:
            raise ValueError("shutdown_timeout must not be negative")

        service_ids = [service.id for service in services]
        if len(service_ids) != len(set(service_ids)):
            raise ValueError("service ids must be unique")

        self._services = tuple(service for service in services if service.enabled)
        self._checker = checker
        self._repository = repository
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._shutdown_timeout = shutdown_timeout
        self._clock = clock
        self._wait = wait if wait is not None else _wait_for_wakeup
        self._metrics = metrics
        self._last_slots: dict[str, datetime] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    async def run(self, stop_event: asyncio.Event) -> None:
        """Schedule checks until stop_event is set, then drain in-flight work."""
        try:
            while not stop_event.is_set():
                now = self._clock()
                self._schedule_due(now)
                if self._metrics is not None:
                    in_flight = sum(1 for task in self._tasks.values() if not task.done())
                    self._metrics.record_scheduler_cycle(now.timestamp(), in_flight)

                if not self._services:
                    await stop_event.wait()
                    break

                delay = min(
                    seconds_until_next_boundary(now, service.interval_seconds)
                    for service in self._services
                )
                await self._wait(delay, stop_event)
        finally:
            await self._shutdown()

    def _schedule_due(self, now: datetime) -> None:
        for service in self._services:
            slot = current_slot(now, service.interval_seconds)
            if self._last_slots.get(service.id) == slot:
                continue

            self._last_slots[service.id] = slot
            task = self._tasks.get(service.id)
            if task is not None and not task.done():
                logger.warning(
                    "Skipping slot %s for service %s: previous check is still running",
                    slot.isoformat(),
                    service.id,
                )
                continue

            self._tasks[service.id] = asyncio.create_task(
                self._run_check(service, slot),
                name=f"cloudpulse-check-{service.id}",
            )

    async def _run_check(self, service: ServiceConfig, slot: datetime) -> None:
        async with self._semaphore:
            try:
                result = await self._checker.check(service)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected error while checking service %s", service.id)
                result = CheckResult(
                    status=CheckStatus.DOWN,
                    latency_ms=0,
                    error_code=ErrorCode.INTERNAL_ERROR,
                )

            if self._metrics is not None:
                try:
                    self._metrics.record_check(service.id, result)
                except Exception:
                    logger.exception("Failed to record metrics for service %s", service.id)

            record = CheckRecord(
                service_id=service.id,
                scheduled_at=slot,
                completed_at=self._clock(),
                result=result,
            )

            try:
                stored = await self._repository.save_if_absent(record)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Failed to store check result for service %s", service.id)
                return

            if not stored:
                logger.info(
                    "Ignoring duplicate result for service %s slot %s",
                    service.id,
                    slot.isoformat(),
                )

    async def _shutdown(self) -> None:
        all_tasks = list(self._tasks.values())
        self._tasks.clear()
        tasks = [task for task in all_tasks if not task.done()]
        already_done = [task for task in all_tasks if task.done()]

        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=self._shutdown_timeout)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            already_done.extend(done)

        for task in already_done:
            if not task.cancelled():
                task.exception()
