import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from cloudpulse.domain.models import (
    CheckRecord,
    CheckResult,
    CheckStatus,
    ErrorCode,
)
from cloudpulse.storage.bootstrap import create_table_if_not_exists
from cloudpulse.storage.cursor import InvalidCursorError
from cloudpulse.storage.dynamodb import DynamoDBCheckRepository, create_dynamodb_client

TABLE_NAME = "cloudpulse-test-checks"


@pytest.fixture
def dynamodb_repository(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    with mock_aws():
        client = create_dynamodb_client(region="us-east-1")
        create_table_if_not_exists(client, TABLE_NAME)
        yield DynamoDBCheckRepository(TABLE_NAME, client=client, retention_days=30), client


def make_record(
    service_id: str = "api",
    slot: datetime | None = None,
    *,
    status: CheckStatus = CheckStatus.UP,
    latency_ms: int = 25,
    http_status: int | None = 200,
    error_code: ErrorCode | None = None,
) -> CheckRecord:
    scheduled = slot or datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    return CheckRecord(
        service_id=service_id,
        scheduled_at=scheduled,
        completed_at=scheduled + timedelta(seconds=1),
        result=CheckResult(
            status=status,
            latency_ms=latency_ms,
            http_status=http_status,
            error_code=error_code,
        ),
    )


def test_table_has_ttl_enabled(dynamodb_repository) -> None:
    _, client = dynamodb_repository
    ttl = client.describe_time_to_live(TableName=TABLE_NAME)["TimeToLiveDescription"]

    assert ttl["TimeToLiveStatus"] == "ENABLED"
    assert ttl["AttributeName"] == "expires_at"


def test_save_if_absent_rejects_duplicate_slot(dynamodb_repository) -> None:
    repository, _ = dynamodb_repository

    async def scenario() -> None:
        first = make_record()
        duplicate = make_record()
        assert await repository.save_if_absent(first) is True
        assert await repository.save_if_absent(duplicate) is False
        assert await repository.latest_for_service("api") == first

    asyncio.run(scenario())


def test_round_trip_up_and_down_results(dynamodb_repository) -> None:
    repository, _ = dynamodb_repository
    up = make_record(slot=datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
    down = make_record(
        slot=datetime(2026, 1, 1, 12, 1, tzinfo=UTC),
        status=CheckStatus.DOWN,
        latency_ms=5000,
        http_status=None,
        error_code=ErrorCode.TIMEOUT,
    )

    async def scenario() -> None:
        await repository.save_if_absent(up)
        await repository.save_if_absent(down)
        assert await repository.latest_for_service("api") == down

    asyncio.run(scenario())


def test_item_stores_ttl_and_expected_attributes(dynamodb_repository) -> None:
    repository, client = dynamodb_repository
    record = make_record()

    async def scenario() -> None:
        await repository.save_if_absent(record)

    asyncio.run(scenario())
    item = client.get_item(
        TableName=TABLE_NAME,
        Key={
            "service_id": {"S": "api"},
            "scheduled_at": {"S": "2026-01-01T12:00:00.000000Z"},
        },
    )["Item"]

    assert item["status"] == {"S": "up"}
    assert item["http_status"] == {"N": "200"}
    expected_expiry = int((datetime(2026, 1, 31, 12, 0, tzinfo=UTC)).timestamp())
    assert item["expires_at"] == {"N": str(expected_expiry)}


def test_list_for_service_orders_filters_and_paginates(dynamodb_repository) -> None:
    repository, _ = dynamodb_repository
    base = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    records = [make_record(slot=base + timedelta(minutes=index)) for index in range(5)]

    async def scenario() -> None:
        for record in records:
            await repository.save_if_absent(record)

        first = await repository.list_for_service(
            "api",
            start=base + timedelta(minutes=1),
            end=base + timedelta(minutes=4),
            limit=2,
        )
        assert [record.scheduled_at for record in first.records] == [
            base + timedelta(minutes=4),
            base + timedelta(minutes=3),
        ]
        assert first.next_cursor is not None

        second = await repository.list_for_service(
            "api",
            start=base + timedelta(minutes=1),
            end=base + timedelta(minutes=4),
            limit=2,
            cursor=first.next_cursor,
        )
        assert [record.scheduled_at for record in second.records] == [
            base + timedelta(minutes=2),
            base + timedelta(minutes=1),
        ]
        # DynamoDB may return a LastEvaluatedKey when the page size is reached
        # exactly at the end of the data set; following it yields an empty page.
        assert second.next_cursor is not None
        third = await repository.list_for_service(
            "api",
            start=base + timedelta(minutes=1),
            end=base + timedelta(minutes=4),
            limit=2,
            cursor=second.next_cursor,
        )
        assert third.records == ()
        assert third.next_cursor is None

    asyncio.run(scenario())


def test_invalid_cursor_is_rejected(dynamodb_repository) -> None:
    repository, _ = dynamodb_repository

    async def scenario() -> None:
        with pytest.raises(InvalidCursorError):
            await repository.list_for_service(
                "api",
                start=datetime(2026, 1, 1, tzinfo=UTC),
                end=datetime(2026, 1, 2, tzinfo=UTC),
                limit=10,
                cursor="not-a-valid-cursor",
            )
        with pytest.raises(InvalidCursorError):
            await repository.list_for_service(
                "api",
                start=datetime(2026, 1, 1, tzinfo=UTC),
                end=datetime(2026, 1, 2, tzinfo=UTC),
                limit=10,
                cursor="eyJFeGNsdXNpdmVTdGFydEtleSI6IHt9fQ",
            )

    asyncio.run(scenario())


def test_ping_and_missing_table_errors(dynamodb_repository) -> None:
    repository, client = dynamodb_repository
    missing = DynamoDBCheckRepository("does-not-exist", client=client)

    async def scenario() -> None:
        await repository.ping()
        with pytest.raises(ClientError):
            await missing.ping()

    asyncio.run(scenario())
