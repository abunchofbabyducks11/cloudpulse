"""Pydantic response schemas for the REST API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from cloudpulse.domain.models import CheckStatus, ErrorCode, HttpMethod


class CheckItem(BaseModel):
    scheduled_at: datetime
    completed_at: datetime
    status: CheckStatus
    latency_ms: int
    http_status: int | None
    error_code: ErrorCode | None


class LastCheck(BaseModel):
    scheduled_at: datetime
    completed_at: datetime
    status: CheckStatus
    latency_ms: int
    http_status: int | None
    error_code: ErrorCode | None


class ServiceItem(BaseModel):
    id: str
    name: str
    url: str
    method: HttpMethod
    enabled: bool
    interval_seconds: int
    timeout_seconds: int
    degraded_latency_ms: int | None
    current_status: Literal["up", "degraded", "down", "unknown"]
    last_check: LastCheck | None


class ServiceList(BaseModel):
    items: list[ServiceItem]
    count: int


class CheckList(BaseModel):
    items: list[CheckItem]
    next_cursor: str | None


class SummaryResponse(BaseModel):
    service_id: str
    window_start: datetime
    window_end: datetime
    checks_total: int
    up: int
    degraded: int
    down: int
    availability_pct: float | None
    avg_latency_ms: float | None
    p95_latency_ms: int | None


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, str]
    version: str
