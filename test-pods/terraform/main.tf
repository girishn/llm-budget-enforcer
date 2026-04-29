# Binds the test pod SA to the existing enforcer IAM role so that both the
# test container and the injected proxy sidecar share the same Pod Identity
# credentials (DynamoDB, SNS, CloudWatch, Bedrock).
resource "aws_eks_pod_identity_association" "bedrock_test_client" {
  cluster_name    = var.eks_cluster_name
  namespace       = var.k8s_namespace
  service_account = var.k8s_service_account
  role_arn        = var.enforcer_role_arn
}
