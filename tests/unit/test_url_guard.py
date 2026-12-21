import ipaddress
import socket
from collections.abc import Sequence

import pytest

from cloudpulse.monitoring.url_guard import (
    BlockedTargetError,
    IPAddress,
    TargetResolutionError,
    UrlGuard,
    UrlGuardError,
    is_public_address,
    normalize_ip_address,
    resolve_hostname,
)

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:4700:4700::1111"


def fake_resolver(addresses: Sequence[str]):  # type: ignore[no-untyped-def]
    def resolve(hostname: str, port: int) -> Sequence[str]:
        return addresses

    return resolve


def allow_loopback_for_tests(address: IPAddress) -> bool:
    """Test-only policy: allow loopback so local fixture servers can be probed."""
    return address.is_loopback or is_public_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "93.184.216.34",
        "8.8.8.8",
        "1.1.1.1",
        "2606:4700:4700::1111",
        "2001:4860:4860::8888",
        "::ffff:8.8.8.8",
    ],
)
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public_address(ipaddress.ip_address(address)) is True


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.1.2.3",
        "0.0.0.0",
        "10.0.0.1",
        "172.16.0.1",
        "172.31.255.255",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "192.0.2.1",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::1",
        "::",
        "fc00::1",
        "fd12:3456::1",
        "fe80::1",
        "ff02::1",
        "fec0::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::ffff:10.0.0.1",
    ],
)
def test_private_loopback_and_special_addresses_are_blocked(address: str) -> None:
    assert is_public_address(ipaddress.ip_address(address)) is False


def test_ipv4_mapped_ipv6_is_normalized_to_ipv4() -> None:
    assert normalize_ip_address(ipaddress.ip_address("::ffff:8.8.8.8")) == ipaddress.ip_address(
        "8.8.8.8"
    )


def test_valid_public_target_is_returned_with_addresses() -> None:
    guard = UrlGuard(
        resolver=fake_resolver([PUBLIC_V4, PUBLIC_V6, PUBLIC_V4]),
    )

    target = guard.validate("https://example.com/health?full=1")

    assert target.url == "https://example.com/health?full=1"
    assert target.scheme == "https"
    assert target.hostname == "example.com"
    assert target.port == 443
    assert target.addresses == (
        ipaddress.ip_address(PUBLIC_V4),
        ipaddress.ip_address(PUBLIC_V6),
    )


@pytest.mark.parametrize(
    ("url", "expected_port"),
    [
        ("http://example.com/health", 80),
        ("https://example.com/health", 443),
        ("http://example.com:80/health", 80),
        ("https://example.com:443/health", 443),
    ],
)
def test_default_and_explicit_allowed_ports(url: str, expected_port: int) -> None:
    seen: list[tuple[str, int]] = []

    def resolver(hostname: str, port: int) -> Sequence[str]:
        seen.append((hostname, port))
        return [PUBLIC_V4]

    target = UrlGuard(resolver=resolver).validate(url)

    assert target.port == expected_port
    assert seen == [("example.com", expected_port)]


def test_mapped_public_address_is_returned_as_ipv4() -> None:
    guard = UrlGuard(resolver=fake_resolver(["::ffff:8.8.8.8"]))

    target = guard.validate("https://example.com")

    assert target.addresses == (ipaddress.ip_address("8.8.8.8"),)


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "10.0.0.1", "169.254.169.254", "::1", "fe80::1", "::ffff:127.0.0.1"],
)
def test_default_guard_blocks_non_public_destinations(address: str) -> None:
    guard = UrlGuard(resolver=fake_resolver([address]))

    with pytest.raises(BlockedTargetError, match="blocked address"):
        guard.validate("https://example.com/health")


def test_mixed_public_and_private_answers_are_rejected() -> None:
    guard = UrlGuard(resolver=fake_resolver([PUBLIC_V4, "10.0.0.1"]))

    with pytest.raises(BlockedTargetError, match="blocked address"):
        guard.validate("https://example.com/health")


@pytest.mark.parametrize("port", [22, 25, 8080, 8443, 65535])
def test_disallowed_ports_are_rejected_before_resolution(port: int) -> None:
    called = False

    def resolver(hostname: str, resolved_port: int) -> Sequence[str]:
        nonlocal called
        called = True
        return [PUBLIC_V4]

    with pytest.raises(BlockedTargetError, match="port"):
        UrlGuard(resolver=resolver).validate(f"https://example.com:{port}/health")

    assert called is False


def test_empty_resolution_is_rejected() -> None:
    guard = UrlGuard(resolver=fake_resolver([]))

    with pytest.raises(TargetResolutionError, match="did not resolve"):
        guard.validate("https://example.com")


def test_invalid_address_from_resolver_is_rejected() -> None:
    guard = UrlGuard(resolver=fake_resolver(["not-an-ip"]))

    with pytest.raises(TargetResolutionError, match="invalid address"):
        guard.validate("https://example.com")


def test_resolution_error_propagates() -> None:
    def resolver(hostname: str, port: int) -> Sequence[str]:
        raise TargetResolutionError("dns failed")

    with pytest.raises(TargetResolutionError, match="dns failed"):
        UrlGuard(resolver=resolver).validate("https://example.com")


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "example.com/health",
        "ftp://example.com/health",
        "http:///health",
        "http://user:pass@example.com/health",
        "http://example.com/health#fragment",
        "http://example.com:0/health",
        "http://example.com:99999/health",
        "http://example.com/with space",
    ],
)
def test_malformed_urls_are_rejected_without_resolution(url: str) -> None:
    called = False

    def resolver(hostname: str, port: int) -> Sequence[str]:
        nonlocal called
        called = True
        return [PUBLIC_V4]

    with pytest.raises(UrlGuardError):
        UrlGuard(resolver=resolver).validate(url)

    assert called is False


def test_non_string_url_is_rejected() -> None:
    with pytest.raises(UrlGuardError, match="string"):
        UrlGuard(resolver=fake_resolver([PUBLIC_V4])).validate(123)  # type: ignore[arg-type]


def test_test_dependency_injection_allows_local_fixture_server() -> None:
    fixture_port = 8765
    production_guard = UrlGuard(
        resolver=fake_resolver(["127.0.0.1"]),
        allowed_ports={fixture_port},
    )
    local_test_guard = UrlGuard(
        resolver=fake_resolver(["127.0.0.1"]),
        allowed_ports={fixture_port},
        address_policy=allow_loopback_for_tests,
    )

    with pytest.raises(BlockedTargetError, match="blocked address"):
        production_guard.validate(f"http://127.0.0.1:{fixture_port}/health")

    target = local_test_guard.validate(f"http://127.0.0.1:{fixture_port}/health")
    assert target.addresses == (ipaddress.ip_address("127.0.0.1"),)
    assert target.port == fixture_port


def test_default_resolver_uses_getaddrinfo(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int, int]] = []

    def fake_getaddrinfo(host: str, port: int, *, type: int):  # type: ignore[no-untyped-def]
        calls.append((host, port, type))
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_V4, port)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (PUBLIC_V6, port, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_V4, port)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    assert resolve_hostname("example.com", 443) == (PUBLIC_V4, PUBLIC_V6)
    assert calls == [("example.com", 443, socket.SOCK_STREAM)]


def test_default_resolver_converts_gaierror(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo(host: str, port: int, *, type: int):  # type: ignore[no-untyped-def]
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with pytest.raises(TargetResolutionError, match="could not resolve"):
        resolve_hostname("does-not-resolve.invalid", 443)
