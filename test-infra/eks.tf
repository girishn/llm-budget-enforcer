module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.0"

  cluster_name    = var.cluster_name
  cluster_version = var.cluster_version

  vpc_id     = module.vpc.vpc_id
  subnet_ids = module.vpc.private_subnets

  # Public endpoint for kubectl access during testing
  cluster_endpoint_public_access = true

  # Grants the caller IAM identity cluster-admin on creation
  enable_cluster_creator_admin_permissions = true

  cluster_upgrade_policy = {
    support_type = "EXTENDED"
  }

  # EKS Pod Identity agent — required for the llm-budget-enforcer sidecar
  cluster_addons = {
    coredns = {
      most_recent = true
    }
    kube-proxy = {
      most_recent = true
    }
    vpc-cni = {
      most_recent = true
    }
    eks-pod-identity-agent = {
      most_recent = true
    }
  }

  eks_managed_node_groups = {
    default = {
      instance_types = [var.instance_type]

      min_size     = var.node_min
      max_size     = var.node_max
      desired_size = var.node_desired

      # Nodes in private subnets
      subnet_ids = module.vpc.private_subnets
    }
  }

  tags = var.tags
}
