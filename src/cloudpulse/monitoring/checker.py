"""HTTP health checker with pinned destination addresses."""

from __future__ import annotations

import ssl
import time
from collections.abc import Callable
from urllib.parse import urljoin

import httpx

from cloudpulse.domain.models import (
    CheckResult,
    CheckStatus,
    ErrorCode,
    ServiceConfig,
)
from cloudpulse.monitoring.transport import PinnedHTTPTransport
from cloudpulse.monitoring.url_guard import (
    TargetResolutionError,
    UrlGuard,
    UrlGuardError,
    ValidatedTarget,
)

_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 5


def _is_expected_status(status_code: int, expected: tuple[int, ...] | None) -> bool:
    if expected is None:
        return 200 <= status_code < 300
    return status_code in expected


def _caused_by_tls(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, ssl.SSLError):
            return True
        seen.add(id(current))
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return False


class HttpChecker:
    """Check one configured service over a pinned-IP HTTP transport."""

    def __init__(
        self,
        guard: UrlGuard,
        *,
        ssl_context: ssl.SSLContext | None = None,
        max_redirects: int = _MAX_REDIRECTS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_redirects < 0:
            raise ValueError("max_redirects must not be negative")
        self._guard = guard
        self._ssl_context = (
            ssl_context
            if ssl_context is not None
            else httpx.create_ssl_context(verify=True, trust_env=False)
        )
        self._max_redirects = max_redirects
        self._clock = clock

    async def check(self, service: ServiceConfig) -> CheckResult:
        """Probe a service and return its classified result."""
        started = self._clock()
        current_url = service.url
        redirect_count = 0

        while True:
            try:
                target = self._guard.validate(current_url)
            except TargetResolutionError:
                error_code = (
                    ErrorCode.REDIRECT_BLOCKED if redirect_count > 0 else ErrorCode.DNS_ERROR
                )
                return self._failure(started, error_code)
            except UrlGuardError:
                error_code = (
                    ErrorCode.REDIRECT_BLOCKED if redirect_count > 0 else ErrorCode.BLOCKED_TARGET
                )
                return self._failure(started, error_code)

            try:
                http_status, location = await self._probe(service, target)
            except httpx.TimeoutException:
                return self._failure(started, ErrorCode.TIMEOUT)
            except httpx.HTTPError as exc:
                error_code = (
                    ErrorCode.TLS_ERROR if _caused_by_tls(exc) else ErrorCode.CONNECTION_ERROR
                )
                return self._failure(started, error_code)
            except Exception:
                return self._failure(started, ErrorCode.INTERNAL_ERROR)

            if service.follow_redirects and http_status in _REDIRECT_STATUS_CODES and location:
                if redirect_count >= self._max_redirects:
                    return self._failure(started, ErrorCode.REDIRECT_BLOCKED)
                current_url = urljoin(current_url, location)
                redirect_count += 1
                continue
            break

        latency_ms = self._elapsed_ms(started)
        if _is_expected_status(http_status, service.expected_status_codes):
            if service.degraded_latency_ms is not None and latency_ms > service.degraded_latency_ms:
                return CheckResult(
                    status=CheckStatus.DEGRADED,
                    latency_ms=latency_ms,
                    http_status=http_status,
                )
            return CheckResult(
                status=CheckStatus.UP,
                latency_ms=latency_ms,
                http_status=http_status,
            )

        return CheckResult(
            status=CheckStatus.DOWN,
            latency_ms=latency_ms,
            http_status=http_status,
            error_code=ErrorCode.UNEXPECTED_STATUS,
        )

    async def _probe(
        self,
        service: ServiceConfig,
        target: ValidatedTarget,
    ) -> tuple[int, str | None]:
        transport = PinnedHTTPTransport(target, ssl_context=self._ssl_context)
        timeout = httpx.Timeout(service.timeout_seconds)
        async with httpx.AsyncClient(
            transport=transport,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            async with client.stream(service.method.value, target.url) as response:
                return response.status_code, response.headers.get("location")

    def _elapsed_ms(self, started: float) -> int:
        return round(max(0.0, self._clock() - started) * 1000)

    def _failure(
        self,
        started: float,
        error_code: ErrorCode,
        http_status: int | None = None,
    ) -> CheckResult:
        return CheckResult(
            status=CheckStatus.DOWN,
            latency_ms=self._elapsed_ms(started),
            http_status=http_status,
            error_code=error_code,
        )
