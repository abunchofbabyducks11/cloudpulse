resource "aws_dynamodb_table" "checks" {
  name         = var.table_name
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "service_id"
  range_key    = "scheduled_at"

  attribute {
    name = "service_id"
    type = "S"
  }

  attribute {
    name = "scheduled_at"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  # Omit server_side_encryption to use DynamoDB's default AWS-owned key.
  # No GSIs, PITR or deletion protection in the initial baseline.

  tags = {
    Name = var.table_name
  }
}
