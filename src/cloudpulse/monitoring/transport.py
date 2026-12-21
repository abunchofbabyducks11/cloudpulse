"""HTTP transport that connects only to validated destination IP addresses."""

from __future__ import annotations

import ipaddress
import ssl
import time
from collections.abc import AsyncIterable, AsyncIterator
from typing import Any

import httpcore
import httpx

from cloudpulse.monitoring.url_guard import ValidatedTarget

_HTTPCORE_ERROR_MAP: tuple[tuple[type[Exception], type[httpx.HTTPError]], ...] = (
    (httpcore.ConnectTimeout, httpx.ConnectTimeout),
    (httpcore.ReadTimeout, httpx.ReadTimeout),
    (httpcore.WriteTimeout, httpx.WriteTimeout),
    (httpcore.PoolTimeout, httpx.PoolTimeout),
    (httpcore.TimeoutException, httpx.TimeoutException),
    (httpcore.ConnectError, httpx.ConnectError),
    (httpcore.ReadError, httpx.ReadError),
    (httpcore.WriteError, httpx.WriteError),
    (httpcore.ProxyError, httpx.ProxyError),
    (httpcore.UnsupportedProtocol, httpx.UnsupportedProtocol),
    (httpcore.LocalProtocolError, httpx.LocalProtocolError),
    (httpcore.RemoteProtocolError, httpx.RemoteProtocolError),
    (httpcore.ProtocolError, httpx.ProtocolError),
    (httpcore.NetworkError, httpx.NetworkError),
)


def _normalize_host(host: str) -> str:
    """Normalize a hostname or IP literal for comparison."""
    host = host.rstrip(".").lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return host.encode("idna").decode("ascii").lower()
    return host


def _url_port(url: httpx.URL) -> int:
    if url.port is not None:
        return url.port
    return 443 if url.scheme == "https" else 80


def _map_httpcore_exception(exc: Exception) -> httpx.HTTPError | None:
    for httpcore_cls, httpx_cls in _HTTPCORE_ERROR_MAP:
        if isinstance(exc, httpcore_cls):
            return httpx_cls(str(exc))
    return None


class PinnedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Connect to validated IP addresses only, never re-resolve the hostname."""

    def __init__(
        self,
        target: ValidatedTarget,
        *,
        delegate: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        if not target.addresses:
            raise ValueError("target must have at least one validated address")
        self._target = target
        self._expected_host = _normalize_host(target.hostname)
        self._delegate = delegate if delegate is not None else httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        if port != self._target.port or _normalize_host(host) != self._expected_host:
            raise httpcore.ConnectError("connection does not match the validated target")

        deadline = None if timeout is None else time.monotonic() + timeout
        last_error: httpcore.ConnectError | httpcore.ConnectTimeout | None = None

        for address in self._target.addresses:
            remaining: float | None = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise httpcore.ConnectTimeout(
                        "timed out connecting to validated addresses"
                    ) from last_error

            try:
                return await self._delegate.connect_tcp(
                    host=str(address),
                    port=port,
                    timeout=remaining,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc

        if last_error is None:
            raise httpcore.ConnectError("could not connect to validated addresses")
        raise last_error

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("unix sockets are not supported by the pinned transport")

    async def sleep(self, seconds: float) -> None:
        await self._delegate.sleep(seconds)


class _PinnedResponseStream(httpx.AsyncByteStream):
    def __init__(self, stream: AsyncIterable[bytes]) -> None:
        self._stream = stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._stream:
            yield chunk

    async def aclose(self) -> None:
        await self._stream.aclose()  # type: ignore[attr-defined]


class PinnedHTTPTransport(httpx.AsyncBaseTransport):
    """httpx transport pinned to one validated target."""

    def __init__(
        self,
        target: ValidatedTarget,
        *,
        ssl_context: ssl.SSLContext | None = None,
        network_backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        if ssl_context is None:
            ssl_context = httpx.create_ssl_context(verify=True, trust_env=False)

        self._target = target
        self._expected_host = _normalize_host(target.hostname)
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl_context,
            max_connections=1,
            max_keepalive_connections=0,
            keepalive_expiry=0.0,
            http1=True,
            http2=False,
            retries=0,
            network_backend=(
                network_backend if network_backend is not None else PinnedNetworkBackend(target)
            ),
        )

    def _ensure_matches_target(self, request: httpx.Request) -> None:
        host = request.url.host
        if (
            request.url.scheme != self._target.scheme
            or host is None
            or _normalize_host(host) != self._expected_host
            or _url_port(request.url) != self._target.port
        ):
            raise httpx.ConnectError("request does not match the pinned target", request=request)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self._ensure_matches_target(request)
        if not isinstance(request.stream, httpx.AsyncByteStream):
            raise TypeError("request stream must be an AsyncByteStream")

        httpcore_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )

        try:
            httpcore_response = await self._pool.handle_async_request(httpcore_request)
        except Exception as exc:
            mapped = _map_httpcore_exception(exc)
            if mapped is None:
                raise
            raise mapped from exc

        return httpx.Response(
            status_code=httpcore_response.status,
            headers=httpcore_response.headers,
            stream=_PinnedResponseStream(httpcore_response.stream),
            extensions=httpcore_response.extensions,
        )

    async def aclose(self) -> None:
        await self._pool.aclose()
