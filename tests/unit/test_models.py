from dataclasses import FrozenInstanceError

import pytest

from cloudpulse.domain.models import HttpMethod, ServiceConfig


def make_config(**overrides: object) -> ServiceConfig:
    values: dict[str, object] = {
        "id": "example-api",
        "name": "Example API",
        "url": "https://example.com/health",
    }
    values.update(overrides)
    return ServiceConfig(**values)  # type: ignore[arg-type]


def test_defaults_are_applied() -> None:
    config = make_config()

    assert config.method is HttpMethod.GET
    assert config.expected_status_codes is None
    assert config.interval_seconds == 60
    assert config.timeout_seconds == 5
    assert config.degraded_latency_ms is None
    assert config.enabled is True
    assert config.follow_redirects is False


def test_valid_custom_values_are_accepted() -> None:
    config = make_config(
        name="  Example API  ",
        url="  http://example.com:8080/status?full=1  ",
        method=HttpMethod.HEAD,
        expected_status_codes=(204, 200, 200),
        interval_seconds=30,
        timeout_seconds=29,
        degraded_latency_ms=250,
        enabled=False,
        follow_redirects=True,
    )

    assert config.name == "Example API"
    assert config.url == "http://example.com:8080/status?full=1"
    assert config.method is HttpMethod.HEAD
    assert config.expected_status_codes == (200, 204)
    assert config.interval_seconds == 30
    assert config.timeout_seconds == 29
    assert config.degraded_latency_ms == 250
    assert config.enabled is False
    assert config.follow_redirects is True


def test_config_is_immutable() -> None:
    config = make_config()

    with pytest.raises(FrozenInstanceError):
        config.name = "Changed"  # type: ignore[misc]


@pytest.mark.parametrize(
    "service_id",
    ["", "Example", "example_api", "-example", "example-", "a" * 33, "example api"],
)
def test_invalid_id_is_rejected(service_id: str) -> None:
    with pytest.raises(ValueError, match="id must be"):
        make_config(id=service_id)


@pytest.mark.parametrize("service_id", ["a", "a1", "example-api", "a" * 32])
def test_valid_id_is_accepted(service_id: str) -> None:
    assert make_config(id=service_id).id == service_id


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_invalid_name_is_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="name must"):
        make_config(name=name)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "example.com/health",
        "ftp://example.com/file",
        "http:///path",
        "http://user:password@example.com/health",
        "http://example.com/health#section",
        "http://example.com:0/health",
        "http://example.com:99999/health",
        "http://example.com/with space",
    ],
)
def test_invalid_url_is_rejected(url: str) -> None:
    with pytest.raises(ValueError, match="url"):
        make_config(url=url)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://example.com/health",
        "https://sub.example.com/health?format=json",
        "https://127.0.0.1:8443/health",
    ],
)
def test_structurally_valid_url_is_accepted(url: str) -> None:
    assert make_config(url=url).url == url


@pytest.mark.parametrize("interval", [29, 0, -1, 3601, 60.0, "60", True])
def test_invalid_interval_is_rejected(interval: object) -> None:
    with pytest.raises(ValueError, match="interval_seconds must be"):
        make_config(interval_seconds=interval)


@pytest.mark.parametrize("timeout", [0, 31, -1, 5.0, "5", True])
def test_invalid_timeout_is_rejected(timeout: object) -> None:
    with pytest.raises(ValueError, match="timeout_seconds must be"):
        make_config(timeout_seconds=timeout)


def test_timeout_must_be_less_than_interval() -> None:
    with pytest.raises(ValueError, match="timeout_seconds must be less than"):
        make_config(interval_seconds=30, timeout_seconds=30)


@pytest.mark.parametrize("latency", [0, -1, 1.5, "100", True])
def test_invalid_degraded_latency_is_rejected(latency: object) -> None:
    with pytest.raises(ValueError, match="degraded_latency_ms must be"):
        make_config(degraded_latency_ms=latency)


@pytest.mark.parametrize(
    "codes",
    [(), (99,), (600,), (200, "201"), (True,), "200"],
)
def test_invalid_expected_status_codes_are_rejected(codes: object) -> None:
    with pytest.raises(ValueError, match="expected_status_codes must"):
        make_config(expected_status_codes=codes)


@pytest.mark.parametrize("field", ["enabled", "follow_redirects"])
def test_boolean_fields_require_booleans(field: str) -> None:
    with pytest.raises(ValueError, match=f"{field} must be a boolean"):
        make_config(**{field: "yes"})


def test_method_must_be_http_method_enum() -> None:
    with pytest.raises(ValueError, match="method must be"):
        make_config(method="GET")
