import asyncio
import ipaddress
from collections.abc import Iterable
from typing import Any

import httpcore
import httpx
import pytest

from cloudpulse.monitoring.transport import PinnedHTTPTransport, PinnedNetworkBackend
from cloudpulse.monitoring.url_guard import IPAddress, ValidatedTarget

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:4700:4700::1111"


def make_target(
    addresses: Iterable[IPAddress] = (),
    *,
    hostname: str = "example.com",
    port: int = 443,
) -> ValidatedTarget:
    address_tuple = tuple(addresses) or (
        ipaddress.ip_address(PUBLIC_V4),
        ipaddress.ip_address(PUBLIC_V6),
    )
    return ValidatedTarget(
        url=f"https://{hostname}/health",
        scheme="https",
        hostname=hostname,
        port=port,
        addresses=address_tuple,
    )


class FakeDelegate(httpcore.AsyncNetworkBackend):
    def __init__(self, failing_hosts: Iterable[str] = ()) -> None:
        self.calls: list[tuple[str, int]] = []
        self.failing_hosts = set(failing_hosts)
        self.stream = object()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        self.calls.append((host, port))
        if host in self.failing_hosts:
            raise httpcore.ConnectError(f"could not connect to {host}")
        return self.stream  # type: ignore[return-value]

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        raise AssertionError("unix sockets should not be used")

    async def sleep(self, seconds: float) -> None:
        return None


def test_backend_connects_to_pinned_ip_not_hostname() -> None:
    delegate = FakeDelegate()
    backend = PinnedNetworkBackend(make_target(), delegate=delegate)

    stream = asyncio.run(backend.connect_tcp(host="example.com", port=443, timeout=5.0))

    assert stream is delegate.stream
    assert delegate.calls == [(PUBLIC_V4, 443)]


def test_backend_falls_back_to_next_validated_address() -> None:
    delegate = FakeDelegate(failing_hosts={PUBLIC_V4})
    backend = PinnedNetworkBackend(make_target(), delegate=delegate)

    stream = asyncio.run(backend.connect_tcp(host="example.com", port=443, timeout=5.0))

    assert stream is delegate.stream
    assert delegate.calls == [(PUBLIC_V4, 443), (PUBLIC_V6, 443)]


def test_backend_raises_when_all_validated_addresses_fail() -> None:
    delegate = FakeDelegate(failing_hosts={PUBLIC_V4, PUBLIC_V6})
    backend = PinnedNetworkBackend(make_target(), delegate=delegate)

    with pytest.raises(httpcore.ConnectError, match="could not connect"):
        asyncio.run(backend.connect_tcp(host="example.com", port=443, timeout=5.0))

    assert delegate.calls == [(PUBLIC_V4, 443), (PUBLIC_V6, 443)]


@pytest.mark.parametrize(
    ("host", "port"),
    [("other.example", 443), ("example.com", 8443)],
)
def test_backend_rejects_connection_for_different_target(host: str, port: int) -> None:
    delegate = FakeDelegate()
    backend = PinnedNetworkBackend(make_target(), delegate=delegate)

    with pytest.raises(httpcore.ConnectError, match="validated target"):
        asyncio.run(backend.connect_tcp(host=host, port=port, timeout=5.0))

    assert delegate.calls == []


def test_backend_requires_at_least_one_address() -> None:
    target = make_target()
    empty_target = ValidatedTarget(
        url=target.url,
        scheme=target.scheme,
        hostname=target.hostname,
        port=target.port,
        addresses=(),
    )

    with pytest.raises(ValueError, match="at least one validated address"):
        PinnedNetworkBackend(empty_target)


def test_transport_rejects_request_for_different_target() -> None:
    async def scenario() -> None:
        transport = PinnedHTTPTransport(make_target())
        try:
            request = httpx.Request("GET", "https://other.example/health")
            with pytest.raises(httpx.ConnectError, match="pinned target"):
                await transport.handle_async_request(request)
        finally:
            await transport.aclose()

    asyncio.run(scenario())
