"""Application settings and monitored-service configuration loading."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from cloudpulse.domain.models import ServiceConfig

StorageBackend = Literal["dynamodb", "memory"]
_VALID_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}


class ConfigError(ValueError):
    """Raised when application or service configuration is invalid."""


@dataclass(frozen=True)
class Settings:
    """Runtime settings read from CLOUDPULSE_* environment variables."""

    config_path: Path = Path("config/services.yaml")
    table_name: str = "cloudpulse-checks"
    aws_region: str = "us-east-1"
    dynamodb_endpoint_url: str | None = None
    storage_backend: StorageBackend = "dynamodb"
    log_level: str = "INFO"
    retention_days: int = 30
    max_concurrency: int = 8
    shutdown_timeout: float = 10.0
    app_version: str = "dev"

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if environ is None else environ

        storage_raw = env.get("CLOUDPULSE_STORAGE", "dynamodb").strip().lower()
        if storage_raw not in {"dynamodb", "memory"}:
            raise ConfigError("CLOUDPULSE_STORAGE must be 'dynamodb' or 'memory'")
        storage_backend: StorageBackend = "memory" if storage_raw == "memory" else "dynamodb"

        log_level = env.get("CLOUDPULSE_LOG_LEVEL", "INFO").strip().upper()
        if log_level not in _VALID_LOG_LEVELS:
            raise ConfigError(
                "CLOUDPULSE_LOG_LEVEL must be one of: " + ", ".join(sorted(_VALID_LOG_LEVELS))
            )

        endpoint = env.get("CLOUDPULSE_DYNAMODB_ENDPOINT_URL", "").strip() or None
        table_name = env.get("CLOUDPULSE_TABLE_NAME", "cloudpulse-checks").strip()
        if not table_name:
            raise ConfigError("CLOUDPULSE_TABLE_NAME must not be empty")

        aws_region = env.get("CLOUDPULSE_AWS_REGION", "us-east-1").strip()
        if not aws_region:
            raise ConfigError("CLOUDPULSE_AWS_REGION must not be empty")

        settings = cls(
            config_path=Path(env.get("CLOUDPULSE_CONFIG_PATH", "config/services.yaml")),
            table_name=table_name,
            aws_region=aws_region,
            dynamodb_endpoint_url=endpoint,
            storage_backend=storage_backend,
            log_level=log_level,
            retention_days=_parse_int(env, "CLOUDPULSE_RETENTION_DAYS", 30, minimum=1),
            max_concurrency=_parse_int(env, "CLOUDPULSE_MAX_CONCURRENCY", 8, minimum=1),
            shutdown_timeout=_parse_float(env, "CLOUDPULSE_SHUTDOWN_TIMEOUT", 10.0, minimum=0.0),
            app_version=env.get("CLOUDPULSE_APP_VERSION", "dev").strip() or "dev",
        )
        return settings


def _parse_int(env: Mapping[str, str], name: str, default: int, *, minimum: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}")
    return value


def _parse_float(env: Mapping[str, str], name: str, default: float, *, minimum: float) -> float:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number") from None
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}")
    return value


def load_services(path: Path) -> tuple[ServiceConfig, ...]:
    """Load and validate monitored services from a YAML file."""
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"could not read service configuration {str(path)!r}: {exc}") from exc

    try:
        document = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {str(path)!r}: {exc}") from exc

    if not isinstance(document, dict) or "services" not in document:
        raise ConfigError(f"{str(path)!r} must contain a top-level 'services' list")

    raw_services = document["services"]
    if raw_services is None:
        raw_services = []
    if not isinstance(raw_services, list):
        raise ConfigError("'services' must be a list")

    services: list[ServiceConfig] = []
    seen_ids: set[str] = set()
    for index, entry in enumerate(raw_services):
        if not isinstance(entry, dict):
            raise ConfigError(f"services[{index}] must be a mapping")
        try:
            service = ServiceConfig(**entry)
        except TypeError as exc:
            raise ConfigError(f"services[{index}] has invalid fields: {exc}") from exc
        except ValueError as exc:
            raise ConfigError(f"services[{index}] is invalid: {exc}") from exc
        if service.id in seen_ids:
            raise ConfigError(f"duplicate service id {service.id!r}")
        seen_ids.add(service.id)
        services.append(service)

    return tuple(services)
