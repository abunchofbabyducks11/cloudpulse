"""Persistence interface for check records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from cloudpulse.domain.models import CheckRecord


@dataclass(frozen=True)
class CheckPage:
    """One page of check history, newest first."""

    records: tuple[CheckRecord, ...]
    next_cursor: str | None = None


class CheckRepository(Protocol):
    """Storage operations required by the scheduler and API."""

    async def save_if_absent(self, record: CheckRecord) -> bool:
        """Store a record unless its service and slot already exist.

        Returns True when stored and False when a record for that slot exists.
        """
        ...

    async def latest_for_service(self, service_id: str) -> CheckRecord | None:
        """Return the most recent stored record for a service, if any."""
        ...

    async def list_for_service(
        self,
        service_id: str,
        *,
        start: datetime,
        end: datetime,
        limit: int,
        cursor: str | None = None,
    ) -> CheckPage:
        """Return records in [start, end], newest first, with pagination."""
        ...

    async def ping(self) -> None:
        """Raise an exception if the backing store is unreachable."""
        ...
