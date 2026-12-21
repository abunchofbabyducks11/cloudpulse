import asyncio
import inspect
import shutil
import socket
import ssl
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from cloudpulse.domain.models import (
    CheckResult,
    CheckStatus,
    ErrorCode,
    HttpMethod,
    ServiceConfig,
)
from cloudpulse.monitoring.checker import HttpChecker
from cloudpulse.monitoring.url_guard import (
    IPAddress,
    TargetResolutionError,
    UrlGuard,
    is_public_address,
)

Responder = Callable[
    [str, str, dict[str, str]],
    tuple[int, dict[str, str], bytes] | None | Any,
]


def allow_loopback_for_tests(address: IPAddress) -> bool:
    return address.is_loopback or is_public_address(address)


class FakeClock:
    def __init__(self, *values: float) -> None:
        self._values = iter(values)

    def __call__(self) -> float:
        return next(self._values)


class FixtureServer:
    """Small asyncio HTTP/HTTPS server used only by tests."""

    def __init__(
        self,
        responder: Responder,
        *,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self._responder = responder
        self._ssl_context = ssl_context
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self.port = 0

    async def __aenter__(self) -> "FixtureServer":
        self._server = await asyncio.start_server(
            self._handle, "127.0.0.1", 0, ssl=self._ssl_context
        )
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: Any,
    ) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _handle(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            raw = await reader.readuntil(b"\r\n\r\n")
            lines = raw.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    key, value = line.split(":", 1)
                    headers[key.strip().lower()] = value.strip()

            self.requests.append((method, target, headers))
            result = self._responder(method, target, headers)
            if inspect.isawaitable(result):
                result = await result
            if result is None:
                return

            status, response_headers, body = result
            if method == "HEAD":
                body = b""
            reason = {
                200: "OK",
                204: "No Content",
                302: "Found",
                500: "Internal Server Error",
            }.get(status, "Status")
            merged_headers = {"Content-Length": str(len(body)), "Connection": "close"}
            merged_headers.update(response_headers)
            head = (
                f"HTTP/1.1 {status} {reason}\r\n"
                + "".join(f"{key}: {value}\r\n" for key, value in merged_headers.items())
                + "\r\n"
            )
            writer.write(head.encode("latin-1") + body)
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.CancelledError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError, ssl.SSLError):
                pass
            if task is not None:
                self._tasks.discard(task)


def make_service(url: str, **overrides: object) -> ServiceConfig:
    values: dict[str, object] = {
        "id": "fixture",
        "name": "Fixture",
        "url": url,
        "timeout_seconds": 1,
    }
    values.update(overrides)
    return ServiceConfig(**values)  # type: ignore[arg-type]


def make_local_guard(
    port: int,
    resolver: Callable[[str, int], Sequence[str]] | None = None,
) -> UrlGuard:
    return UrlGuard(
        resolver=resolver if resolver is not None else (lambda host, p: ("127.0.0.1",)),
        allowed_ports={port},
        address_policy=allow_loopback_for_tests,
    )


def test_checker_returns_up_and_connects_to_pinned_address() -> None:
    async def scenario() -> None:
        async with FixtureServer(lambda method, target, headers: (200, {}, b"ok")) as server:
            url = f"http://fixture.test:{server.port}/health"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(10.0, 10.25),
            )

            result = await checker.check(make_service(url))

            assert result == CheckResult(
                status=CheckStatus.UP,
                latency_ms=250,
                http_status=200,
            )
            method, target, headers = server.requests[0]
            assert method == "GET"
            assert target == "/health"
            assert headers["host"] == f"fixture.test:{server.port}"

    asyncio.run(scenario())


def test_checker_uses_configured_http_method() -> None:
    async def scenario() -> None:
        async with FixtureServer(lambda method, target, headers: (204, {}, b"")) as server:
            url = f"http://fixture.test:{server.port}/health"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(1.0, 1.01),
            )

            result = await checker.check(
                make_service(
                    url,
                    method=HttpMethod.HEAD,
                    expected_status_codes=(204,),
                )
            )

            assert result.status is CheckStatus.UP
            assert result.http_status == 204
            assert server.requests[0][0] == "HEAD"

    asyncio.run(scenario())


def test_checker_marks_slow_success_as_degraded() -> None:
    async def scenario() -> None:
        async with FixtureServer(lambda method, target, headers: (200, {}, b"")) as server:
            url = f"http://fixture.test:{server.port}/health"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(10.0, 10.25),
            )

            result = await checker.check(make_service(url, degraded_latency_ms=200))

            assert result.status is CheckStatus.DEGRADED
            assert result.latency_ms == 250
            assert result.http_status == 200
            assert result.error_code is None

    asyncio.run(scenario())


def test_checker_latency_equal_to_degraded_threshold_is_up() -> None:
    async def scenario() -> None:
        async with FixtureServer(lambda method, target, headers: (200, {}, b"")) as server:
            url = f"http://fixture.test:{server.port}/health"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(10.0, 10.25),
            )

            result = await checker.check(make_service(url, degraded_latency_ms=250))

            assert result.status is CheckStatus.UP

    asyncio.run(scenario())


def test_checker_classifies_unexpected_and_expected_status_codes() -> None:
    async def scenario() -> None:
        async with FixtureServer(lambda method, target, headers: (500, {}, b"")) as server:
            url = f"http://fixture.test:{server.port}/health"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(1.0, 1.1, 2.0, 2.1),
            )

            unexpected = await checker.check(make_service(url))
            expected = await checker.check(make_service(url, expected_status_codes=(500,)))

            assert unexpected == CheckResult(
                status=CheckStatus.DOWN,
                latency_ms=100,
                http_status=500,
                error_code=ErrorCode.UNEXPECTED_STATUS,
            )
            assert expected.status is CheckStatus.UP
            assert expected.http_status == 500

    asyncio.run(scenario())


def test_checker_does_not_follow_redirects_by_default() -> None:
    async def scenario() -> None:
        def responder(method: str, target: str, headers: dict[str, str]):
            if target == "/start":
                return 302, {"Location": "/final"}, b""
            return 200, {}, b"ok"

        async with FixtureServer(responder) as server:
            url = f"http://fixture.test:{server.port}/start"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(1.0, 1.01),
            )

            result = await checker.check(make_service(url))

            assert result.status is CheckStatus.DOWN
            assert result.http_status == 302
            assert result.error_code is ErrorCode.UNEXPECTED_STATUS
            assert [request[1] for request in server.requests] == ["/start"]

    asyncio.run(scenario())


def test_checker_follows_redirects_when_enabled() -> None:
    async def scenario() -> None:
        def responder(method: str, target: str, headers: dict[str, str]):
            if target == "/start":
                return 302, {"Location": "/final"}, b""
            return 200, {}, b"ok"

        async with FixtureServer(responder) as server:
            url = f"http://fixture.test:{server.port}/start"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(1.0, 1.2),
            )

            result = await checker.check(make_service(url, follow_redirects=True))

            assert result.status is CheckStatus.UP
            assert result.http_status == 200
            assert [request[1] for request in server.requests] == ["/start", "/final"]

    asyncio.run(scenario())


def test_checker_blocks_redirect_to_private_address() -> None:
    async def scenario() -> None:
        def responder(method: str, target: str, headers: dict[str, str]):
            return 302, {"Location": f"http://blocked.test:{server.port}/secret"}, b""

        def resolver(hostname: str, port: int) -> Sequence[str]:
            if hostname == "blocked.test":
                return ("169.254.169.254",)
            return ("127.0.0.1",)

        async with FixtureServer(responder) as server:
            url = f"http://fixture.test:{server.port}/start"
            checker = HttpChecker(
                make_local_guard(server.port, resolver),
                clock=FakeClock(1.0, 1.1),
            )

            result = await checker.check(make_service(url, follow_redirects=True))

            assert result.status is CheckStatus.DOWN
            assert result.http_status is None
            assert result.error_code is ErrorCode.REDIRECT_BLOCKED
            assert [request[1] for request in server.requests] == ["/start"]

    asyncio.run(scenario())


def test_checker_limits_redirect_chain() -> None:
    async def scenario() -> None:
        async with FixtureServer(
            lambda method, target, headers: (
                302,
                {"Location": "/loop"},
                b"",
            )
        ) as server:
            url = f"http://fixture.test:{server.port}/loop"
            checker = HttpChecker(
                make_local_guard(server.port),
                max_redirects=1,
                clock=FakeClock(1.0, 1.1),
            )

            result = await checker.check(make_service(url, follow_redirects=True))

            assert result.status is CheckStatus.DOWN
            assert result.error_code is ErrorCode.REDIRECT_BLOCKED
            assert len(server.requests) == 2

    asyncio.run(scenario())


def test_checker_maps_resolution_failure() -> None:
    def resolver(hostname: str, port: int) -> Sequence[str]:
        raise TargetResolutionError("dns failed")

    guard = UrlGuard(resolver=resolver, allowed_ports={80})
    checker = HttpChecker(guard, clock=FakeClock(5.0, 5.1))

    result = asyncio.run(checker.check(make_service("http://fixture.test/health")))

    assert result == CheckResult(
        status=CheckStatus.DOWN,
        latency_ms=100,
        http_status=None,
        error_code=ErrorCode.DNS_ERROR,
    )


def test_checker_blocks_private_target_without_connecting() -> None:
    guard = UrlGuard(
        resolver=lambda host, port: ("127.0.0.1",),
        allowed_ports={80},
    )
    checker = HttpChecker(guard, clock=FakeClock(5.0, 5.1))

    result = asyncio.run(checker.check(make_service("http://127.0.0.1/health")))

    assert result.status is CheckStatus.DOWN
    assert result.error_code is ErrorCode.BLOCKED_TARGET
    assert result.http_status is None


def test_checker_maps_connection_failure() -> None:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    checker = HttpChecker(make_local_guard(port), clock=FakeClock(5.0, 5.1))
    result = asyncio.run(checker.check(make_service(f"http://fixture.test:{port}/health")))

    assert result.status is CheckStatus.DOWN
    assert result.error_code is ErrorCode.CONNECTION_ERROR
    assert result.http_status is None


def test_checker_maps_timeout() -> None:
    async def scenario() -> None:
        async def slow_response(method: str, target: str, headers: dict[str, str]):
            await asyncio.sleep(2)
            return 200, {}, b"late"

        async with FixtureServer(slow_response) as server:
            url = f"http://fixture.test:{server.port}/health"
            checker = HttpChecker(
                make_local_guard(server.port),
                clock=FakeClock(1.0, 2.0),
            )

            result = await checker.check(make_service(url, timeout_seconds=1))

            assert result.status is CheckStatus.DOWN
            assert result.error_code is ErrorCode.TIMEOUT
            assert result.http_status is None

    asyncio.run(scenario())


@pytest.fixture(scope="module")
def tls_material(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    if shutil.which("openssl") is None:
        pytest.skip("openssl CLI is required for TLS tests")

    directory = tmp_path_factory.mktemp("tls")
    ca_key = directory / "ca.key"
    ca_cert = directory / "ca.pem"
    server_key = directory / "server.key"
    server_csr = directory / "server.csr"
    server_cert = directory / "server.pem"
    ext_file = directory / "server.ext"

    def run_openssl(*args: str) -> None:
        subprocess.run(
            ["openssl", *args],
            check=True,
            capture_output=True,
            text=True,
        )

    run_openssl(
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(ca_key),
        "-out",
        str(ca_cert),
        "-days",
        "1",
        "-subj",
        "/CN=CloudPulse Test CA",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
        "-addext",
        "keyUsage=critical,keyCertSign,cRLSign",
    )
    run_openssl(
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(server_key),
        "-out",
        str(server_csr),
        "-subj",
        "/CN=fixture.test",
    )
    ext_file.write_text(
        "subjectAltName=DNS:fixture.test\n"
        "basicConstraints=critical,CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n",
        encoding="utf-8",
    )
    run_openssl(
        "x509",
        "-req",
        "-in",
        str(server_csr),
        "-CA",
        str(ca_cert),
        "-CAkey",
        str(ca_key),
        "-CAcreateserial",
        "-out",
        str(server_cert),
        "-days",
        "1",
        "-extfile",
        str(ext_file),
    )
    return {
        "ca": ca_cert,
        "cert": server_cert,
        "key": server_key,
    }


def test_checker_https_uses_original_hostname_for_sni_cert_and_host_header(
    tls_material: dict[str, Path],
) -> None:
    async def scenario() -> None:
        sni_names: list[str | None] = []
        server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ssl.load_cert_chain(
            certfile=str(tls_material["cert"]),
            keyfile=str(tls_material["key"]),
        )

        def record_sni(
            ssl_object: ssl.SSLObject,
            server_name: str | None,
            context: ssl.SSLContext,
        ) -> None:
            sni_names.append(server_name)

        server_ssl.sni_callback = record_sni
        client_ssl = ssl.create_default_context(cafile=str(tls_material["ca"]))

        async with FixtureServer(
            lambda method, target, headers: (200, {}, b"secure"),
            ssl_context=server_ssl,
        ) as server:
            url = f"https://fixture.test:{server.port}/secure"
            checker = HttpChecker(
                make_local_guard(server.port),
                ssl_context=client_ssl,
                clock=FakeClock(1.0, 1.05),
            )

            result = await checker.check(make_service(url))

            assert result.status is CheckStatus.UP
            assert result.http_status == 200
            assert sni_names[0] == "fixture.test"
            assert server.requests[0][2]["host"] == f"fixture.test:{server.port}"

    asyncio.run(scenario())


def test_checker_https_rejects_certificate_for_different_hostname(
    tls_material: dict[str, Path],
) -> None:
    async def scenario() -> None:
        server_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ssl.load_cert_chain(
            certfile=str(tls_material["cert"]),
            keyfile=str(tls_material["key"]),
        )
        client_ssl = ssl.create_default_context(cafile=str(tls_material["ca"]))

        async with FixtureServer(
            lambda method, target, headers: (200, {}, b"secure"),
            ssl_context=server_ssl,
        ) as server:
            url = f"https://wrong.test:{server.port}/secure"
            checker = HttpChecker(
                make_local_guard(server.port),
                ssl_context=client_ssl,
                clock=FakeClock(1.0, 1.05),
            )

            result = await checker.check(make_service(url))

            assert result.status is CheckStatus.DOWN
            assert result.http_status is None
            assert result.error_code is ErrorCode.TLS_ERROR
            assert server.requests == []

    asyncio.run(scenario())


def test_check_result_invariants() -> None:
    with pytest.raises(ValueError, match="require an error_code"):
        CheckResult(status=CheckStatus.DOWN, latency_ms=10)

    with pytest.raises(ValueError, match="require an http_status"):
        CheckResult(status=CheckStatus.UP, latency_ms=10)

    with pytest.raises(ValueError, match="must not have an error_code"):
        CheckResult(
            status=CheckStatus.UP,
            latency_ms=10,
            http_status=200,
            error_code=ErrorCode.INTERNAL_ERROR,
        )
