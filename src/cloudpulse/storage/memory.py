"""In-memory check repository for local development and tests."""

from __future__ import annotations

from datetime import UTC, datetime

from cloudpulse.domain.models import CheckRecord
from cloudpulse.storage.cursor import InvalidCursorError, decode_cursor, encode_cursor
from cloudpulse.storage.repository import CheckPage


class InMemoryCheckRepository:
    """Store check records in memory, keyed by service and scheduled slot."""

    def __init__(self) -> None:
        self._records: dict[str, dict[datetime, CheckRecord]] = {}

    async def save_if_absent(self, record: CheckRecord) -> bool:
        records = self._records.setdefault(record.service_id, {})
        if record.scheduled_at in records:
            return False
        records[record.scheduled_at] = record
        return True

    async def latest_for_service(self, service_id: str) -> CheckRecord | None:
        records = self._records.get(service_id)
        if not records:
            return None
        return records[max(records)]

    async def list_for_service(
        self,
        service_id: str,
        *,
        start: datetime,
        end: datetime,
        limit: int,
        cursor: str | None = None,
    ) -> CheckPage:
        records = self._records.get(service_id, {})
        matching = [record for slot, record in records.items() if start <= slot <= end]
        matching.sort(key=lambda record: record.scheduled_at, reverse=True)

        if cursor is not None:
            payload = decode_cursor(cursor)
            after_raw = payload.get("after")
            if not isinstance(after_raw, str):
                raise InvalidCursorError("invalid cursor")
            try:
                after = datetime.fromisoformat(after_raw).astimezone(UTC)
            except ValueError:
                raise InvalidCursorError("invalid cursor") from None
            matching = [record for record in matching if record.scheduled_at < after]

        page_records = matching[:limit]
        next_cursor = None
        if len(matching) > limit and page_records:
            next_cursor = encode_cursor({"after": page_records[-1].scheduled_at.isoformat()})
        return CheckPage(records=tuple(page_records), next_cursor=next_cursor)

    async def ping(self) -> None:
        return None

    def records_for_service(self, service_id: str) -> tuple[CheckRecord, ...]:
        """Return all records for a service in scheduled-time order."""
        records = self._records.get(service_id, {})
        return tuple(records[slot] for slot in sorted(records))
