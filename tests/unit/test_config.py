from pathlib import Path

import pytest

from cloudpulse.config import ConfigError, Settings, load_services


def test_settings_defaults() -> None:
    settings = Settings.from_env({})

    assert settings.config_path == Path("config/services.yaml")
    assert settings.table_name == "cloudpulse-checks"
    assert settings.aws_region == "us-east-1"
    assert settings.dynamodb_endpoint_url is None
    assert settings.storage_backend == "dynamodb"
    assert settings.log_level == "INFO"
    assert settings.retention_days == 30
    assert settings.max_concurrency == 8
    assert settings.shutdown_timeout == 10.0
    assert settings.app_version == "dev"


def test_settings_read_overrides() -> None:
    settings = Settings.from_env(
        {
            "CLOUDPULSE_STORAGE": "MEMORY",
            "CLOUDPULSE_LOG_LEVEL": "debug",
            "CLOUDPULSE_TABLE_NAME": "my-table",
            "CLOUDPULSE_AWS_REGION": "eu-west-2",
            "CLOUDPULSE_DYNAMODB_ENDPOINT_URL": "http://dynamodb:8000",
            "CLOUDPULSE_CONFIG_PATH": "/tmp/services.yaml",
            "CLOUDPULSE_RETENTION_DAYS": "14",
            "CLOUDPULSE_MAX_CONCURRENCY": "4",
            "CLOUDPULSE_SHUTDOWN_TIMEOUT": "2.5",
            "CLOUDPULSE_APP_VERSION": "abc123",
        }
    )

    assert settings.storage_backend == "memory"
    assert settings.log_level == "DEBUG"
    assert settings.table_name == "my-table"
    assert settings.aws_region == "eu-west-2"
    assert settings.dynamodb_endpoint_url == "http://dynamodb:8000"
    assert settings.config_path == Path("/tmp/services.yaml")
    assert settings.retention_days == 14
    assert settings.max_concurrency == 4
    assert settings.shutdown_timeout == 2.5
    assert settings.app_version == "abc123"


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"CLOUDPULSE_STORAGE": "sqlite"}, "CLOUDPULSE_STORAGE"),
        ({"CLOUDPULSE_LOG_LEVEL": "verbose"}, "CLOUDPULSE_LOG_LEVEL"),
        ({"CLOUDPULSE_RETENTION_DAYS": "zero"}, "CLOUDPULSE_RETENTION_DAYS"),
        ({"CLOUDPULSE_RETENTION_DAYS": "0"}, "CLOUDPULSE_RETENTION_DAYS"),
        ({"CLOUDPULSE_MAX_CONCURRENCY": "0"}, "CLOUDPULSE_MAX_CONCURRENCY"),
        ({"CLOUDPULSE_SHUTDOWN_TIMEOUT": "soon"}, "CLOUDPULSE_SHUTDOWN_TIMEOUT"),
        ({"CLOUDPULSE_TABLE_NAME": " "}, "CLOUDPULSE_TABLE_NAME"),
    ],
)
def test_invalid_settings_are_rejected(env: dict[str, str], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        Settings.from_env(env)


def test_load_services_reads_valid_yaml(tmp_path: Path) -> None:
    config_path = tmp_path / "services.yaml"
    config_path.write_text(
        """
services:
  - id: example
    name: Example
    url: https://example.com/health
    interval_seconds: 30
    timeout_seconds: 5
  - id: other
    name: Other
    url: https://other.example/health
    degraded_latency_ms: 500
""",
        encoding="utf-8",
    )

    services = load_services(config_path)

    assert [service.id for service in services] == ["example", "other"]
    assert services[0].interval_seconds == 30
    assert services[1].degraded_latency_ms == 500


def test_load_services_allows_empty_list(tmp_path: Path) -> None:
    config_path = tmp_path / "services.yaml"
    config_path.write_text("services: []\n", encoding="utf-8")

    assert load_services(config_path) == ()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not: a: valid: yaml: [", "invalid YAML"),
        ("services: not-a-list\n", "must be a list"),
        ("other: []\n", "top-level 'services'"),
        ("services:\n  - id: ok\n    name: Missing URL\n", "invalid fields"),
        (
            "services:\n  - id: ok\n    name: Valid\n    url: https://example.com\n"
            "  - id: ok\n    name: Duplicate\n    url: https://other.example\n",
            "duplicate service id",
        ),
        (
            "services:\n  - id: Bad_ID\n    name: Bad\n    url: https://example.com\n",
            r"services\[0\] is invalid",
        ),
    ],
)
def test_load_services_reports_invalid_configuration(
    tmp_path: Path, content: str, message: str
) -> None:
    config_path = tmp_path / "services.yaml"
    config_path.write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError, match=message):
        load_services(config_path)


def test_load_services_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="could not read"):
        load_services(tmp_path / "missing.yaml")
