output "enforcer_role_arn" {
  description = "IAM role ARN for the enforcer sidecar — pass to test-pods/terraform as enforcer_role_arn"
  value       = aws_iam_role.enforcer.arn
}

output "dynamodb_table_name" {
  description = "DynamoDB table name for budget records"
  value       = aws_dynamodb_table.budgets.name
}

output "sns_topic_arn" {
  description = "SNS topic ARN for budget alerts"
  value       = aws_sns_topic.budget_alerts.arn
}
