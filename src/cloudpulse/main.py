"""Application entry point used by Uvicorn and Docker."""

from __future__ import annotations

from fastapi import FastAPI

from cloudpulse.api.app import create_app
from cloudpulse.config import Settings, load_services
from cloudpulse.observability.logging import configure_logging
from cloudpulse.storage.dynamodb import DynamoDBCheckRepository
from cloudpulse.storage.memory import InMemoryCheckRepository
from cloudpulse.storage.repository import CheckRepository


def build_repository(settings: Settings) -> CheckRepository:
    if settings.storage_backend == "memory":
        return InMemoryCheckRepository()
    return DynamoDBCheckRepository(
        settings.table_name,
        region=settings.aws_region,
        endpoint_url=settings.dynamodb_endpoint_url,
        retention_days=settings.retention_days,
    )


def build_app(settings: Settings) -> FastAPI:
    services = load_services(settings.config_path)
    repository = build_repository(settings)
    return create_app(settings, services, repository)


def _create_default_app() -> FastAPI:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    return build_app(settings)


app = _create_default_app()
