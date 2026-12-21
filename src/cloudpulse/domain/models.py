"""Core domain models for monitored services."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from urllib.parse import urlsplit

_SERVICE_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
_MAX_NAME_LENGTH = 100


class HttpMethod(StrEnum):
    """HTTP methods supported by the health checker."""

    GET = "GET"
    HEAD = "HEAD"


class CheckStatus(StrEnum):
    """Outcome of a single health check."""

    UP = "up"
    DEGRADED = "degraded"
    DOWN = "down"


class ErrorCode(StrEnum):
    """Machine-readable reason a check failed."""

    TIMEOUT = "TIMEOUT"
    DNS_ERROR = "DNS_ERROR"
    CONNECTION_ERROR = "CONNECTION_ERROR"
    TLS_ERROR = "TLS_ERROR"
    UNEXPECTED_STATUS = "UNEXPECTED_STATUS"
    REDIRECT_BLOCKED = "REDIRECT_BLOCKED"
    BLOCKED_TARGET = "BLOCKED_TARGET"
    INTERNAL_ERROR = "INTERNAL_ERROR"


def _is_int(value: object) -> bool:
    """Return True for integers, excluding booleans (a subclass of int)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_url(value: str) -> str:
    """Validate the basic structure of a monitoring URL.

    DNS resolution and private-address rejection are handled separately by the
    URL guard when checks run.
    """
    url = value.strip()
    if not url:
        raise ValueError("url must not be empty")

    if any(char.isspace() or ord(char) < 32 for char in url):
        raise ValueError("url must not contain whitespace or control characters")

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("url must use http or https")
    if not parsed.hostname:
        raise ValueError("url must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("url must not include credentials")
    if parsed.fragment:
        raise ValueError("url must not include a fragment")

    try:
        port = parsed.port
    except ValueError:
        raise ValueError("url has an invalid port") from None
    if port is not None and port < 1:
        raise ValueError("url has an invalid port")

    return url


@dataclass(frozen=True)
class ServiceConfig:
    """Validated configuration for one monitored service."""

    id: str
    name: str
    url: str
    method: HttpMethod = HttpMethod.GET
    expected_status_codes: tuple[int, ...] | None = None
    interval_seconds: int = 60
    timeout_seconds: int = 5
    degraded_latency_ms: int | None = None
    enabled: bool = True
    follow_redirects: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not _SERVICE_ID_PATTERN.fullmatch(self.id):
            raise ValueError(
                "id must be 1-32 lowercase letters, digits or hyphens, "
                "starting and ending with a letter or digit"
            )

        if not isinstance(self.name, str):
            raise ValueError("name must be a string")
        name = self.name.strip()
        if not name:
            raise ValueError("name must not be empty")
        if len(name) > _MAX_NAME_LENGTH:
            raise ValueError(f"name must be at most {_MAX_NAME_LENGTH} characters")

        if not isinstance(self.url, str):
            raise ValueError("url must be a string")
        url = _validate_url(self.url)

        if not isinstance(self.method, HttpMethod):
            raise ValueError("method must be GET or HEAD")

        if not _is_int(self.interval_seconds) or not 30 <= self.interval_seconds <= 3600:
            raise ValueError("interval_seconds must be an integer between 30 and 3600")

        if not _is_int(self.timeout_seconds) or not 1 <= self.timeout_seconds <= 30:
            raise ValueError("timeout_seconds must be an integer between 1 and 30")
        if self.timeout_seconds >= self.interval_seconds:
            raise ValueError("timeout_seconds must be less than interval_seconds")

        if self.degraded_latency_ms is not None:
            if not _is_int(self.degraded_latency_ms) or self.degraded_latency_ms <= 0:
                raise ValueError("degraded_latency_ms must be a positive integer")

        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a boolean")
        if not isinstance(self.follow_redirects, bool):
            raise ValueError("follow_redirects must be a boolean")

        expected_status_codes: tuple[int, ...] | None = None
        if self.expected_status_codes is not None:
            if isinstance(self.expected_status_codes, (str, bytes)):
                raise ValueError("expected_status_codes must be a sequence of integers")
            try:
                codes = tuple(self.expected_status_codes)
            except TypeError:
                raise ValueError("expected_status_codes must be a sequence of integers") from None

            if not codes:
                raise ValueError("expected_status_codes must not be empty")
            for code in codes:
                if not _is_int(code) or not 100 <= code <= 599:
                    raise ValueError(
                        "expected_status_codes must contain integers between 100 and 599"
                    )
            expected_status_codes = tuple(sorted(set(codes)))

        object.__setattr__(self, "name", name)
        object.__setattr__(self, "url", url)
        object.__setattr__(self, "expected_status_codes", expected_status_codes)


@dataclass(frozen=True)
class CheckResult:
    """Classified outcome of one health probe."""

    status: CheckStatus
    latency_ms: int
    http_status: int | None = None
    error_code: ErrorCode | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, CheckStatus):
            raise ValueError("status must be a CheckStatus")
        if not _is_int(self.latency_ms) or self.latency_ms < 0:
            raise ValueError("latency_ms must be a non-negative integer")
        if self.http_status is not None and (
            not _is_int(self.http_status) or not 100 <= self.http_status <= 599
        ):
            raise ValueError("http_status must be an integer between 100 and 599")
        if self.error_code is not None and not isinstance(self.error_code, ErrorCode):
            raise ValueError("error_code must be an ErrorCode")
        if self.status is CheckStatus.DOWN:
            if self.error_code is None:
                raise ValueError("down results require an error_code")
        else:
            if self.error_code is not None:
                raise ValueError("successful results must not have an error_code")
            if self.http_status is None:
                raise ValueError("successful results require an http_status")


@dataclass(frozen=True)
class CheckRecord:
    """A check result assigned to a service and scheduled slot."""

    service_id: str
    scheduled_at: datetime
    completed_at: datetime
    result: CheckResult

    def __post_init__(self) -> None:
        if not isinstance(self.service_id, str) or not _SERVICE_ID_PATTERN.fullmatch(
            self.service_id
        ):
            raise ValueError("service_id must be a valid service id")
        if not isinstance(self.result, CheckResult):
            raise ValueError("result must be a CheckResult")

        if not isinstance(self.scheduled_at, datetime) or self.scheduled_at.tzinfo is None:
            raise ValueError("scheduled_at must be timezone-aware")
        if not isinstance(self.completed_at, datetime) or self.completed_at.tzinfo is None:
            raise ValueError("completed_at must be timezone-aware")

        scheduled_at = self.scheduled_at.astimezone(UTC)
        completed_at = self.completed_at.astimezone(UTC)
        if completed_at < scheduled_at:
            raise ValueError("completed_at must not be earlier than scheduled_at")

        object.__setattr__(self, "scheduled_at", scheduled_at)
        object.__setattr__(self, "completed_at", completed_at)
