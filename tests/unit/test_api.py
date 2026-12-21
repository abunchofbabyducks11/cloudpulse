import asyncio
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from cloudpulse.api.app import create_app
from cloudpulse.config import Settings
from cloudpulse.domain.models import (
    CheckRecord,
    CheckResult,
    CheckStatus,
    ErrorCode,
    ServiceConfig,
)
from cloudpulse.storage.memory import InMemoryCheckRepository

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)


def make_service(
    service_id: str = "api",
    *,
    enabled: bool = True,
) -> ServiceConfig:
    return ServiceConfig(
        id=service_id,
        name=service_id.upper(),
        url=f"https://{service_id}.example.com/health",
        interval_seconds=60,
        timeout_seconds=5,
        enabled=enabled,
    )


def make_record(
    slot: datetime,
    status: CheckStatus = CheckStatus.UP,
    latency_ms: int = 100,
    http_status: int | None = 200,
    error_code: ErrorCode | None = None,
    service_id: str = "api",
) -> CheckRecord:
    return CheckRecord(
        service_id=service_id,
        scheduled_at=slot,
        completed_at=slot + timedelta(milliseconds=latency_ms),
        result=CheckResult(
            status=status,
            latency_ms=latency_ms,
            http_status=http_status,
            error_code=error_code,
        ),
    )


def seed_repository() -> InMemoryCheckRepository:
    repository = InMemoryCheckRepository()

    async def seed() -> None:
        await repository.save_if_absent(
            make_record(
                NOW - timedelta(days=40),
                status=CheckStatus.DOWN,
                http_status=None,
                error_code=ErrorCode.TIMEOUT,
            )
        )
        await repository.save_if_absent(make_record(NOW - timedelta(hours=2), latency_ms=100))
        await repository.save_if_absent(
            make_record(
                NOW - timedelta(hours=1),
                status=CheckStatus.DEGRADED,
                latency_ms=300,
            )
        )
        await repository.save_if_absent(
            make_record(
                NOW - timedelta(minutes=30),
                status=CheckStatus.DOWN,
                latency_ms=5000,
                http_status=None,
                error_code=ErrorCode.TIMEOUT,
            )
        )
        await repository.save_if_absent(make_record(NOW - timedelta(minutes=10), latency_ms=200))

    asyncio.run(seed())
    return repository


def make_client(
    repository: InMemoryCheckRepository | None = None,
    *,
    services: list[ServiceConfig] | None = None,
) -> tuple[TestClient, object]:
    settings = Settings(app_version="test-sha", retention_days=30)
    repository = repository if repository is not None else seed_repository()
    services = (
        services
        if services is not None
        else [make_service(), make_service("disabled", enabled=False)]
    )
    app = create_app(
        settings,
        services,
        repository,
        start_scheduler=False,
        clock=lambda: NOW,
    )
    return TestClient(app), app


def test_health_endpoints() -> None:
    client, _ = make_client()
    with client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")

    assert live.status_code == 200
    assert live.json() == {"status": "ok"}
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "checks": {"storage": "ok"},
        "version": "test-sha",
    }


def test_readiness_failure_returns_503() -> None:
    class FailingRepository(InMemoryCheckRepository):
        async def ping(self) -> None:
            raise RuntimeError("store down")

    client, _ = make_client(FailingRepository())
    with client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    assert response.json()["checks"]["storage"] == "failed"


def test_list_services_and_filters() -> None:
    client, _ = make_client()
    with client:
        all_services = client.get("/api/v1/services")
        by_status = client.get("/api/v1/services", params={"status": "up"})
        disabled = client.get("/api/v1/services", params={"enabled": "false"})
        bad_status = client.get("/api/v1/services", params={"status": "broken"})

    assert all_services.status_code == 200
    payload = all_services.json()
    assert payload["count"] == 2
    api = next(item for item in payload["items"] if item["id"] == "api")
    assert api["current_status"] == "up"
    assert api["last_check"]["status"] == "up"
    assert api["last_check"]["latency_ms"] == 200
    disabled_item = next(item for item in payload["items"] if item["id"] == "disabled")
    assert disabled_item["current_status"] == "unknown"
    assert disabled_item["last_check"] is None
    assert [item["id"] for item in by_status.json()["items"]] == ["api"]
    assert [item["id"] for item in disabled.json()["items"]] == ["disabled"]
    assert bad_status.status_code == 422
    assert bad_status.headers["content-type"].startswith("application/problem+json")


def test_get_service_and_not_found_problem() -> None:
    client, _ = make_client()
    with client:
        found = client.get("/api/v1/services/api")
        missing = client.get("/api/v1/services/missing", headers={"X-Request-ID": "request-123"})

    assert found.status_code == 200
    assert found.json()["id"] == "api"
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    body = missing.json()
    assert body["title"] == "Service Not Found"
    assert body["status"] == 404
    assert body["request_id"] == "request-123"


def test_check_history_defaults_and_pagination() -> None:
    client, _ = make_client()
    with client:
        first = client.get("/api/v1/services/api/checks", params={"limit": 2})
        assert first.status_code == 200
        first_body = first.json()
        assert [item["scheduled_at"] for item in first_body["items"]] == [
            (NOW - timedelta(minutes=10)).isoformat().replace("+00:00", "Z"),
            (NOW - timedelta(minutes=30)).isoformat().replace("+00:00", "Z"),
        ]
        assert first_body["items"][1]["error_code"] == "TIMEOUT"
        assert first_body["next_cursor"] is not None

        second = client.get(
            "/api/v1/services/api/checks",
            params={"limit": 2, "cursor": first_body["next_cursor"]},
        )
        assert second.status_code == 200
        second_body = second.json()
        assert [item["scheduled_at"] for item in second_body["items"]] == [
            (NOW - timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
            (NOW - timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
        ]
        assert second_body["next_cursor"] is None


def test_check_history_validation_errors() -> None:
    client, _ = make_client()
    with client:
        invalid_cursor = client.get("/api/v1/services/api/checks", params={"cursor": "bad!"})
        too_old = client.get(
            "/api/v1/services/api/checks",
            params={"from": (NOW - timedelta(days=31)).isoformat()},
        )
        reversed_range = client.get(
            "/api/v1/services/api/checks",
            params={
                "from": NOW.isoformat(),
                "to": (NOW - timedelta(hours=1)).isoformat(),
            },
        )
        too_wide = client.get(
            "/api/v1/services/api/checks",
            params={
                "from": (NOW - timedelta(days=29)).isoformat(),
                "to": (NOW + timedelta(days=2)).isoformat(),
            },
        )
        naive = client.get(
            "/api/v1/services/api/checks",
            params={"from": "2026-01-02T10:00:00"},
        )
        unknown = client.get("/api/v1/services/missing/checks")

    assert invalid_cursor.status_code == 400
    assert too_old.status_code == 400
    assert reversed_range.status_code == 400
    assert too_wide.status_code == 400
    assert naive.status_code == 400
    assert unknown.status_code == 404
    for response in [invalid_cursor, too_old, reversed_range, too_wide, naive]:
        assert response.headers["content-type"].startswith("application/problem+json")


def test_summary_windows_and_latency_statistics() -> None:
    client, _ = make_client()
    with client:
        day = client.get("/api/v1/services/api/summary", params={"window": "24h"})
        hour = client.get("/api/v1/services/api/summary", params={"window": "1h"})
        empty = client.get("/api/v1/services/disabled/summary")
        bad_window = client.get("/api/v1/services/api/summary", params={"window": "7d"})

    assert day.status_code == 200
    day_body = day.json()
    assert day_body["checks_total"] == 4
    assert day_body["up"] == 2
    assert day_body["degraded"] == 1
    assert day_body["down"] == 1
    assert day_body["availability_pct"] == 75.0
    assert day_body["avg_latency_ms"] == 200.0
    assert day_body["p95_latency_ms"] == 300

    assert hour.json()["checks_total"] == 3
    assert hour.json()["up"] == 1
    assert hour.json()["degraded"] == 1
    assert hour.json()["down"] == 1
    assert hour.json()["availability_pct"] == 66.67

    assert empty.status_code == 200
    assert empty.json()["checks_total"] == 0
    assert empty.json()["availability_pct"] is None
    assert empty.json()["avg_latency_ms"] is None
    assert empty.json()["p95_latency_ms"] is None
    assert bad_window.status_code == 422


def test_request_id_and_prometheus_metrics() -> None:
    client, app = make_client()
    with client:
        response = client.get("/api/v1/services", headers={"X-Request-ID": "abc-123"})
        app.state.metrics.record_check(
            "api",
            CheckResult(status=CheckStatus.UP, latency_ms=250, http_status=200),
        )
        metrics = client.get("/metrics")

    assert response.headers["x-request-id"] == "abc-123"
    assert metrics.status_code == 200
    assert metrics.headers["content-type"].startswith("text/plain")
    body = metrics.text
    assert 'cloudpulse_checks_total{result="up",service_id="api"} 1.0' in body
    assert 'cloudpulse_service_up{service_id="api"} 1.0' in body
    assert "cloudpulse_http_requests_total" in body
