resource "aws_dynamodb_table" "budgets" {
  name         = "${var.name_prefix}-ai-cost-budgets"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "team_id"

  attribute {
    name = "team_id"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  tags = var.tags
}

resource "aws_dynamodb_table_item" "team_budgets" {
  for_each   = var.team_budgets
  table_name = aws_dynamodb_table.budgets.name
  hash_key   = "team_id"

  item = jsonencode({
    team_id      = { S = each.key }
    token_budget = { N = tostring(each.value.token_budget) }
    alert_at_pct = { N = tostring(each.value.alert_at_pct) }
  })
}

resource "aws_sns_topic" "budget_alerts" {
  name = "${var.name_prefix}-budget-alerts"
  tags = var.tags
}

resource "aws_sns_topic_subscription" "email_alerts" {
  for_each  = toset(var.alert_emails)
  topic_arn = aws_sns_topic.budget_alerts.arn
  protocol  = "email"
  endpoint  = each.value
}

resource "aws_cloudwatch_log_group" "enforcer" {
  name              = "/llm-budget-enforcer/${var.name_prefix}"
  retention_in_days = 30
  tags              = var.tags
}

resource "aws_cloudwatch_metric_alarm" "breach_rate" {
  alarm_name          = "${var.name_prefix}-budget-breach-rate"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "BudgetBreach"
  namespace           = "LlmBudgetEnforcer"
  period              = 300
  statistic           = "Sum"
  threshold           = 3
  alarm_actions       = [aws_sns_topic.budget_alerts.arn]
  tags                = var.tags
}