"""Prometheus-compatible application metrics."""

from __future__ import annotations

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

from cloudpulse.domain.models import CheckResult, CheckStatus


class Metrics:
    """Application metrics with an isolated Prometheus registry."""

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.checks_total = Counter(
            "cloudpulse_checks_total",
            "Total number of checks by service and result.",
            ["service_id", "result"],
            registry=self.registry,
        )
        self.check_duration_seconds = Histogram(
            "cloudpulse_check_duration_seconds",
            "Check latency in seconds by service.",
            ["service_id"],
            buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
            registry=self.registry,
        )
        self.service_up = Gauge(
            "cloudpulse_service_up",
            "1 if the latest check was up or degraded, 0 if down.",
            ["service_id"],
            registry=self.registry,
        )
        self.scheduler_last_cycle = Gauge(
            "cloudpulse_scheduler_last_cycle_timestamp_seconds",
            "Unix timestamp of the most recent scheduler cycle.",
            registry=self.registry,
        )
        self.scheduler_inflight = Gauge(
            "cloudpulse_scheduler_inflight_checks",
            "Number of checks in flight after the latest scheduler cycle.",
            registry=self.registry,
        )
        self.http_requests_total = Counter(
            "cloudpulse_http_requests_total",
            "API HTTP requests by method, route and status.",
            ["method", "route", "status"],
            registry=self.registry,
        )
        self.http_request_duration_seconds = Histogram(
            "cloudpulse_http_request_duration_seconds",
            "API request duration in seconds by method and route.",
            ["method", "route"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
            registry=self.registry,
        )

    def record_check(self, service_id: str, result: CheckResult) -> None:
        self.checks_total.labels(service_id=service_id, result=result.status.value).inc()
        self.check_duration_seconds.labels(service_id=service_id).observe(
            result.latency_ms / 1000.0
        )
        self.service_up.labels(service_id=service_id).set(
            0.0 if result.status is CheckStatus.DOWN else 1.0
        )

    def record_scheduler_cycle(self, timestamp_seconds: float, in_flight: int) -> None:
        self.scheduler_last_cycle.set(timestamp_seconds)
        self.scheduler_inflight.set(in_flight)

    def observe_http_request(
        self,
        method: str,
        route: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        self.http_requests_total.labels(method=method, route=route, status=str(status_code)).inc()
        self.http_request_duration_seconds.labels(method=method, route=route).observe(
            max(0.0, duration_seconds)
        )

    def render(self) -> tuple[bytes, str]:
        return generate_latest(self.registry), CONTENT_TYPE_LATEST
