"""DynamoDB implementation of the check repository."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
from botocore.exceptions import ClientError

from cloudpulse.domain.models import (
    CheckRecord,
    CheckResult,
    CheckStatus,
    ErrorCode,
)
from cloudpulse.storage.cursor import InvalidCursorError, decode_cursor, encode_cursor
from cloudpulse.storage.repository import CheckPage

_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def format_timestamp(value: datetime) -> str:
    """Format an aware datetime as a fixed-width UTC sort key."""
    return value.astimezone(UTC).strftime(_TIMESTAMP_FORMAT)


def parse_timestamp(value: str) -> datetime:
    """Parse a fixed-width UTC timestamp back into an aware datetime."""
    return datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)


def create_dynamodb_client(*, region: str, endpoint_url: str | None = None) -> Any:
    kwargs: dict[str, Any] = {"region_name": region}
    if endpoint_url:
        kwargs["endpoint_url"] = endpoint_url
    return boto3.client("dynamodb", **kwargs)


class DynamoDBCheckRepository:
    """Persist check records in a single DynamoDB table."""

    def __init__(
        self,
        table_name: str,
        *,
        region: str = "us-east-1",
        endpoint_url: str | None = None,
        retention_days: int = 30,
        client: Any | None = None,
    ) -> None:
        if not table_name:
            raise ValueError("table_name must not be empty")
        if retention_days < 1:
            raise ValueError("retention_days must be at least 1")
        self._table_name = table_name
        self._retention_days = retention_days
        self._client = (
            client
            if client is not None
            else create_dynamodb_client(region=region, endpoint_url=endpoint_url)
        )

    async def save_if_absent(self, record: CheckRecord) -> bool:
        return await asyncio.to_thread(self._save_if_absent_sync, record)

    async def latest_for_service(self, service_id: str) -> CheckRecord | None:
        return await asyncio.to_thread(self._latest_for_service_sync, service_id)

    async def list_for_service(
        self,
        service_id: str,
        *,
        start: datetime,
        end: datetime,
        limit: int,
        cursor: str | None = None,
    ) -> CheckPage:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        return await asyncio.to_thread(
            self._list_for_service_sync,
            service_id,
            start,
            end,
            limit,
            cursor,
        )

    async def ping(self) -> None:
        await asyncio.to_thread(self._client.describe_table, TableName=self._table_name)

    def _save_if_absent_sync(self, record: CheckRecord) -> bool:
        item = self._to_item(record)
        try:
            self._client.put_item(
                TableName=self._table_name,
                Item=item,
                ConditionExpression=(
                    "attribute_not_exists(service_id) AND attribute_not_exists(scheduled_at)"
                ),
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise
        return True

    def _latest_for_service_sync(self, service_id: str) -> CheckRecord | None:
        response = self._client.query(
            TableName=self._table_name,
            KeyConditionExpression="service_id = :service_id",
            ExpressionAttributeValues={":service_id": {"S": service_id}},
            ScanIndexForward=False,
            Limit=1,
        )
        items = response.get("Items", [])
        return self._from_item(items[0]) if items else None

    def _list_for_service_sync(
        self,
        service_id: str,
        start: datetime,
        end: datetime,
        limit: int,
        cursor: str | None,
    ) -> CheckPage:
        params: dict[str, Any] = {
            "TableName": self._table_name,
            "KeyConditionExpression": (
                "service_id = :service_id AND scheduled_at BETWEEN :start AND :end"
            ),
            "ExpressionAttributeValues": {
                ":service_id": {"S": service_id},
                ":start": {"S": format_timestamp(start)},
                ":end": {"S": format_timestamp(end)},
            },
            "ScanIndexForward": False,
            "Limit": limit,
        }

        if cursor is not None:
            payload = decode_cursor(cursor)
            exclusive_start_key = payload.get("ExclusiveStartKey")
            if (
                not isinstance(exclusive_start_key, dict)
                or exclusive_start_key.get("service_id", {}).get("S") != service_id
                or "scheduled_at" not in exclusive_start_key
            ):
                raise InvalidCursorError("invalid cursor")
            params["ExclusiveStartKey"] = exclusive_start_key

        response = self._client.query(**params)
        records = tuple(self._from_item(item) for item in response.get("Items", []))
        next_cursor = None
        last_key = response.get("LastEvaluatedKey")
        if last_key:
            next_cursor = encode_cursor({"ExclusiveStartKey": last_key})
        return CheckPage(records=records, next_cursor=next_cursor)

    def _to_item(self, record: CheckRecord) -> dict[str, Any]:
        result = record.result
        item: dict[str, Any] = {
            "service_id": {"S": record.service_id},
            "scheduled_at": {"S": format_timestamp(record.scheduled_at)},
            "completed_at": {"S": format_timestamp(record.completed_at)},
            "status": {"S": result.status.value},
            "latency_ms": {"N": str(result.latency_ms)},
            "expires_at": {
                "N": str(
                    int((record.scheduled_at + timedelta(days=self._retention_days)).timestamp())
                )
            },
        }
        if result.http_status is not None:
            item["http_status"] = {"N": str(result.http_status)}
        if result.error_code is not None:
            item["error_code"] = {"S": result.error_code.value}
        return item

    def _from_item(self, item: dict[str, Any]) -> CheckRecord:
        try:
            error_code_raw = item.get("error_code", {}).get("S")
            result = CheckResult(
                status=CheckStatus(item["status"]["S"]),
                latency_ms=int(item["latency_ms"]["N"]),
                http_status=(int(item["http_status"]["N"]) if "http_status" in item else None),
                error_code=ErrorCode(error_code_raw) if error_code_raw is not None else None,
            )
            return CheckRecord(
                service_id=item["service_id"]["S"],
                scheduled_at=parse_timestamp(item["scheduled_at"]["S"]),
                completed_at=parse_timestamp(item["completed_at"]["S"]),
                result=result,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("stored check item is invalid") from exc
