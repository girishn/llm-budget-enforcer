output "state_bucket" {
  description = "S3 bucket name for Terraform remote state — paste into terraform/backend.tf"
  value       = aws_s3_bucket.tf_state.id
}

output "lock_table" {
  description = "DynamoDB table name for state locking — paste into terraform/backend.tf"
  value       = aws_dynamodb_table.tf_lock.name
}

output "region" {
  description = "AWS region — paste into terraform/backend.tf"
  value       = var.region
}
