# Bucket, key and region are supplied at deployment time, for example:
#   terraform init \
#     -backend-config="bucket=<state_bucket_name>" \
#     -backend-config="key=app/terraform.tfstate" \
#     -backend-config="region=us-east-1"
# Offline CI uses `terraform init -backend=false`, so no backend lookup occurs.
terraform {
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}
