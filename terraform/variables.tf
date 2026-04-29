variable "name_prefix" { type = string }

variable "region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}
variable "alert_emails" { type = list(string) }
variable "tags" {
  type    = map(string)
  default = {}
}

variable "team_budgets" {
  type = map(object({
    token_budget = number
    alert_at_pct = number
  }))
  default = {}
}