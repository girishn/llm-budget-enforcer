# Populate bucket, dynamodb_table, and region from `terraform output` in bootstrap/.
terraform {
  backend "s3" {
    bucket         = "llm-budget-enforcer-tfstate"
    key            = "llm-budget-enforcer/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "llm-budget-enforcer-tfstate-lock"
    encrypt        = true
  }
}
