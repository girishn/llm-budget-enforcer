# Populate bucket, dynamodb_table, and region from `terraform output` in bootstrap/.
terraform {
  backend "s3" {
    bucket         = "cost-enforcer-tfstate"
    key            = "cost-enforcer/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "cost-enforcer-tfstate-lock"
    encrypt        = true
  }
}
