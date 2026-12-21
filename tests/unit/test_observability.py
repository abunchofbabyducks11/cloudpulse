import json
import logging

from cloudpulse.domain.models import CheckResult, CheckStatus, ErrorCode
from cloudpulse.observability.logging import JsonFormatter, request_id_var
from cloudpulse.observability.metrics import Metrics


def make_record(**extra: object) -> logging.LogRecord:
    record = logging.LogRecord(
        name="cloudpulse.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_json_formatter_includes_context_and_extras() -> None:
    token = request_id_var.set("request-1")
    try:
        formatted = JsonFormatter().format(make_record(status_code=200, duration_ms=12.5))
    finally:
        request_id_var.reset(token)

    payload = json.loads(formatted)
    assert payload["message"] == "hello world"
    assert payload["level"] == "INFO"
    assert payload["logger"] == "cloudpulse.test"
    assert payload["request_id"] == "request-1"
    assert payload["status_code"] == 200
    assert payload["duration_ms"] == 12.5
    assert payload["timestamp"].endswith("Z")


def test_metrics_record_checks_scheduler_and_http() -> None:
    metrics = Metrics()
    metrics.record_check(
        "api",
        CheckResult(status=CheckStatus.UP, latency_ms=250, http_status=200),
    )
    metrics.record_check(
        "api",
        CheckResult(
            status=CheckStatus.DOWN,
            latency_ms=1000,
            error_code=ErrorCode.TIMEOUT,
        ),
    )
    metrics.record_scheduler_cycle(1000.0, 2)
    metrics.observe_http_request("GET", "/api/v1/services", 200, 0.05)

    body, content_type = metrics.render()
    text = body.decode("utf-8")

    assert "text/plain" in content_type
    assert 'cloudpulse_checks_total{result="up",service_id="api"} 1.0' in text
    assert 'cloudpulse_checks_total{result="down",service_id="api"} 1.0' in text
    assert 'cloudpulse_service_up{service_id="api"} 0.0' in text
    assert "cloudpulse_scheduler_last_cycle_timestamp_seconds 1000.0" in text
    assert "cloudpulse_scheduler_inflight_checks 2.0" in text
    assert (
        'cloudpulse_http_requests_total{method="GET",route="/api/v1/services",status="200"} 1.0'
        in text
    )
