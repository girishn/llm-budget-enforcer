variable "region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "eks_cluster_name" {
  description = "EKS cluster name"
  type        = string
  default     = "llm-budget-enforcer-test"
}

variable "enforcer_role_arn" {
  description = "ARN of the existing llm-budget-enforcer-enforcer IAM role — get from: cd terraform && terraform output -raw enforcer_role_arn"
  type        = string
}

variable "k8s_namespace" {
  description = "Namespace the test Job runs in"
  type        = string
  default     = "llm-budget-enforcer-test"
}

variable "k8s_service_account" {
  description = "Service account name for the test Job"
  type        = string
  default     = "bedrock-test-client"
}

variable "tags" {
  description = "Tags applied to every resource"
  type        = map(string)
  default     = { purpose = "llm-budget-enforcer-e2e-test" }
}
