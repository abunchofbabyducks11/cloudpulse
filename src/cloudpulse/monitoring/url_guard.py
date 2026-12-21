"""SSRF-safe URL validation and destination address checks."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
HostResolver = Callable[[str, int], Sequence[str]]
AddressPolicy = Callable[[IPAddress], bool]

DEFAULT_ALLOWED_PORTS: frozenset[int] = frozenset({80, 443})


class UrlGuardError(ValueError):
    """Base error raised when a monitoring URL is rejected."""


class BlockedTargetError(UrlGuardError):
    """The target uses a disallowed port or resolves to a blocked address."""


class TargetResolutionError(UrlGuardError):
    """The target hostname could not be resolved to a valid IP address."""


@dataclass(frozen=True)
class ValidatedTarget:
    """A URL whose destination addresses have passed the guard."""

    url: str
    scheme: str
    hostname: str
    port: int
    addresses: tuple[IPAddress, ...]


def normalize_ip_address(address: IPAddress) -> IPAddress:
    """Unwrap IPv4-mapped IPv6 addresses so IPv4 policy applies to them."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def is_public_address(address: IPAddress) -> bool:
    """Return True only for globally routable unicast addresses."""
    normalized = normalize_ip_address(address)
    if not normalized.is_global:
        return False
    if (
        normalized.is_private
        or normalized.is_loopback
        or normalized.is_link_local
        or normalized.is_multicast
        or normalized.is_reserved
        or normalized.is_unspecified
    ):
        return False
    if isinstance(normalized, ipaddress.IPv6Address) and normalized.is_site_local:
        return False
    return True


def resolve_hostname(hostname: str, port: int) -> tuple[str, ...]:
    """Resolve a hostname using the operating system resolver."""
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise TargetResolutionError(f"could not resolve hostname {hostname!r}") from exc

    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    return tuple(addresses)


class UrlGuard:
    """Validate a monitoring URL and its resolved destination addresses."""

    def __init__(
        self,
        *,
        resolver: HostResolver = resolve_hostname,
        address_policy: AddressPolicy = is_public_address,
        allowed_ports: Iterable[int] = DEFAULT_ALLOWED_PORTS,
    ) -> None:
        self._resolver = resolver
        self._address_policy = address_policy
        self._allowed_ports = frozenset(allowed_ports)

    def validate(self, url: str) -> ValidatedTarget:
        """Validate a URL and return its approved target details.

        Raises:
            UrlGuardError: the URL is malformed.
            BlockedTargetError: the port or a resolved address is disallowed.
            TargetResolutionError: DNS resolution failed or returned no valid
                addresses.
        """
        if not isinstance(url, str):
            raise UrlGuardError("url must be a string")

        cleaned = url.strip()
        if not cleaned:
            raise UrlGuardError("url must not be empty")
        if any(char.isspace() or ord(char) < 32 for char in cleaned):
            raise UrlGuardError("url must not contain whitespace or control characters")

        parsed = urlsplit(cleaned)
        if parsed.scheme not in {"http", "https"}:
            raise UrlGuardError("url must use http or https")

        hostname = parsed.hostname
        if not hostname:
            raise UrlGuardError("url must include a hostname")
        if parsed.username is not None or parsed.password is not None:
            raise UrlGuardError("url must not include credentials")
        if parsed.fragment:
            raise UrlGuardError("url must not include a fragment")

        try:
            explicit_port = parsed.port
        except ValueError:
            raise UrlGuardError("url has an invalid port") from None
        if explicit_port is not None and explicit_port < 1:
            raise UrlGuardError("url has an invalid port")

        port = explicit_port
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        if port not in self._allowed_ports:
            raise BlockedTargetError(f"port {port} is not allowed")

        resolved = self._resolver(hostname, port)
        addresses: list[IPAddress] = []
        for raw_address in resolved:
            try:
                address = ipaddress.ip_address(raw_address)
            except ValueError:
                raise TargetResolutionError(
                    f"resolver returned an invalid address for {hostname!r}"
                ) from None
            address = normalize_ip_address(address)

            if not self._address_policy(address):
                raise BlockedTargetError(
                    f"target {hostname!r} resolves to blocked address {address}"
                )
            if address not in addresses:
                addresses.append(address)

        if not addresses:
            raise TargetResolutionError(f"hostname {hostname!r} did not resolve to any address")

        return ValidatedTarget(
            url=cleaned,
            scheme=parsed.scheme,
            hostname=hostname,
            port=port,
            addresses=tuple(addresses),
        )
