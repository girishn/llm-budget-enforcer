variable "region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "cluster_name" {
  description = "EKS cluster name"
  type        = string
  default     = "llm-budget-enforcer-test"
}

variable "cluster_version" {
  description = "Kubernetes version"
  type        = string
  default     = "1.33"
}

variable "vpc_cidr" {
  description = "CIDR block for the test VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "instance_type" {
  description = "Node group EC2 instance type"
  type        = string
  default     = "t3.medium"
}

variable "node_min" {
  description = "Minimum nodes in the managed node group"
  type        = number
  default     = 1
}

variable "node_max" {
  description = "Maximum nodes in the managed node group"
  type        = number
  default     = 3
}

variable "node_desired" {
  description = "Desired nodes in the managed node group"
  type        = number
  default     = 2
}

variable "tags" {
  description = "Tags applied to every resource"
  type        = map(string)
  default     = { purpose = "llm-budget-enforcer-test" }
}
