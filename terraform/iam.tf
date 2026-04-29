data "aws_region" "current" {}
data "aws_caller_identity" "current" {}

variable "eks_cluster_name" {
  description = "EKS cluster name — used for the Pod Identity Association"
  type        = string
}

variable "k8s_namespace" {
  description = "Kubernetes namespace the enforcer sidecar runs in"
  type        = string
  default     = "llm-budget-enforcer"
}

variable "k8s_service_account" {
  description = "Kubernetes service account name for the enforcer sidecar"
  type        = string
  default     = "llm-budget-enforcer"
}

# ── Trust policy ─────────────────────────────────────────────────────────────

data "aws_iam_policy_document" "pod_identity_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }
  }
}

# ── IAM role ─────────────────────────────────────────────────────────────────

resource "aws_iam_role" "enforcer" {
  name               = "${var.name_prefix}-enforcer"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_trust.json
  tags               = var.tags
}

# ── Permissions policy ───────────────────────────────────────────────────────

data "aws_iam_policy_document" "enforcer" {
  statement {
    sid    = "DynamoDB"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
    ]
    resources = [aws_dynamodb_table.budgets.arn]
  }

  statement {
    sid       = "SNSPublish"
    effect    = "Allow"
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.budget_alerts.arn]
  }

  statement {
    sid     = "CloudWatchMetrics"
    effect  = "Allow"
    actions = ["cloudwatch:PutMetricData"]
    # Scoped to the enforcer namespace so the role can't spoof other services
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["LlmBudgetEnforcer"]
    }
  }

  statement {
    sid    = "CloudWatchLogs"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["${aws_cloudwatch_log_group.enforcer.arn}:*"]
  }

  statement {
    sid    = "BedrockInvoke"
    effect = "Allow"
    actions = [
      # InvokeModel API — native per-provider request format
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
      # Converse API — unified cross-provider format for custom models + future providers
      "bedrock:Converse",
      "bedrock:ConverseStream",
    ]
    resources = [
      # Cross-region inference profile — account ID required in ARN
      "arn:aws:bedrock:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:inference-profile/us.amazon.nova-micro-v1:0",
      # Underlying foundation model across all US regions (cross-region routing touches multiple)
      "arn:aws:bedrock:*::foundation-model/amazon.nova-micro-v1:0",
    ]
  }
}

resource "aws_iam_role_policy" "enforcer" {
  name   = "enforcer-access"
  role   = aws_iam_role.enforcer.id
  policy = data.aws_iam_policy_document.enforcer.json
}

# ── Pod Identity Association ─────────────────────────────────────────────────

resource "aws_eks_pod_identity_association" "enforcer" {
  cluster_name    = var.eks_cluster_name
  namespace       = var.k8s_namespace
  service_account = var.k8s_service_account
  role_arn        = aws_iam_role.enforcer.arn
}
