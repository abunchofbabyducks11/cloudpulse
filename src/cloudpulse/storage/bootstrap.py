"""Create the local DynamoDB table for development and Docker Compose."""

from __future__ import annotations

import time
from typing import Any

from botocore.exceptions import ClientError, EndpointConnectionError

from cloudpulse.config import Settings
from cloudpulse.storage.dynamodb import create_dynamodb_client


def create_table_if_not_exists(client: Any, table_name: str) -> None:
    """Create the check-results table and enable TTL if needed."""
    try:
        client.describe_table(TableName=table_name)
        exists = True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            raise
        exists = False

    if not exists:
        try:
            client.create_table(
                TableName=table_name,
                AttributeDefinitions=[
                    {"AttributeName": "service_id", "AttributeType": "S"},
                    {"AttributeName": "scheduled_at", "AttributeType": "S"},
                ],
                KeySchema=[
                    {"AttributeName": "service_id", "KeyType": "HASH"},
                    {"AttributeName": "scheduled_at", "KeyType": "RANGE"},
                ],
                BillingMode="PAY_PER_REQUEST",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ResourceInUseException":
                raise
        client.get_waiter("table_exists").wait(TableName=table_name)

    ttl = client.describe_time_to_live(TableName=table_name)["TimeToLiveDescription"]
    if ttl.get("TimeToLiveStatus") not in {"ENABLED", "ENABLING"}:
        client.update_time_to_live(
            TableName=table_name,
            TimeToLiveSpecification={"Enabled": True, "AttributeName": "expires_at"},
        )


def main() -> None:
    settings = Settings.from_env()
    client = create_dynamodb_client(
        region=settings.aws_region,
        endpoint_url=settings.dynamodb_endpoint_url,
    )

    deadline = time.monotonic() + 30
    while True:
        try:
            create_table_if_not_exists(client, settings.table_name)
            break
        except EndpointConnectionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)

    print(f"Table {settings.table_name!r} is ready.")


if __name__ == "__main__":
    main()
