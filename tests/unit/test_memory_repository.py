import asyncio
from datetime import UTC, datetime, timedelta, timezone

import pytest

from cloudpulse.domain.models import (
    CheckRecord,
    CheckResult,
    CheckStatus,
)
from cloudpulse.storage.memory import InMemoryCheckRepository


def make_record(
    service_id: str = "api",
    scheduled_at: datetime | None = None,
    completed_at: datetime | None = None,
) -> CheckRecord:
    slot = scheduled_at or datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    return CheckRecord(
        service_id=service_id,
        scheduled_at=slot,
        completed_at=completed_at or slot,
        result=CheckResult(status=CheckStatus.UP, latency_ms=10, http_status=200),
    )


def test_save_if_absent_stores_first_record_and_rejects_duplicate_slot() -> None:
    async def scenario() -> None:
        repository = InMemoryCheckRepository()
        first = make_record()
        duplicate = make_record()

        assert await repository.save_if_absent(first) is True
        assert await repository.save_if_absent(duplicate) is False
        assert repository.records_for_service("api") == (first,)

    asyncio.run(scenario())


def test_latest_returns_most_recent_slot() -> None:
    async def scenario() -> None:
        repository = InMemoryCheckRepository()
        earlier = make_record(scheduled_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
        later = make_record(scheduled_at=datetime(2026, 1, 1, 12, 1, tzinfo=UTC))

        await repository.save_if_absent(later)
        await repository.save_if_absent(earlier)

        assert await repository.latest_for_service("api") == later
        assert await repository.latest_for_service("missing") is None

    asyncio.run(scenario())


def test_records_are_separate_per_service_and_ordered_by_slot() -> None:
    async def scenario() -> None:
        repository = InMemoryCheckRepository()
        second_slot = make_record(scheduled_at=datetime(2026, 1, 1, 12, 1, tzinfo=UTC))
        first_slot = make_record(scheduled_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
        other_service = make_record(service_id="other")

        await repository.save_if_absent(second_slot)
        await repository.save_if_absent(first_slot)
        await repository.save_if_absent(other_service)

        assert repository.records_for_service("api") == (first_slot, second_slot)
        assert repository.records_for_service("other") == (other_service,)

    asyncio.run(scenario())


def test_check_record_normalizes_timezone_to_utc() -> None:
    plus_two = timezone(timedelta(hours=2))
    record = make_record(scheduled_at=datetime(2026, 1, 1, 14, 0, tzinfo=plus_two))

    assert record.scheduled_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert record.scheduled_at.tzinfo is UTC


def test_check_record_requires_aware_and_ordered_timestamps() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        make_record(scheduled_at=datetime(2026, 1, 1, 12, 0))

    with pytest.raises(ValueError, match="must not be earlier"):
        make_record(
            scheduled_at=datetime(2026, 1, 1, 12, 1, tzinfo=UTC),
            completed_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        )
