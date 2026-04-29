#!/usr/bin/env python3
"""End-to-end provisioning for llm-budget-enforcer.

Runs every step in the correct order:

  1  Bootstrap Terraform remote state (S3 + DynamoDB lock)       --skip-bootstrap
  2  EKS test cluster (test-infra/)                              --skip-cluster
  3  AWS infrastructure (terraform/)
  4  ECR setup + Docker login
  5  Build and push proxy + webhook images                       --skip-build
  6  Deploy to Kubernetes + TLS cert generation
  7  E2E test setup (test-pods terraform, budget record,         --skip-e2e
     test-client image, test-pods k8s manifests)

Usage:
    uv run scripts/provision.py
    uv run scripts/provision.py --skip-bootstrap --skip-cluster
    uv run scripts/provision.py --skip-e2e
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import boto3

ROOT = Path(__file__).parent.parent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def header(msg: str) -> None:
    bar = "=" * (len(msg) + 4)
    print(f"\n{bar}")
    print(f"  {msg}")
    print(f"{bar}\n")


def run(*args: str, cwd: Path | None = None, env: dict | None = None) -> None:
    """Run a command, streaming output. Exit if it fails."""
    label = " ".join(args[:3]) + ("..." if len(args) > 3 else "")
    print(f"$ {' '.join(args)}")
    result = subprocess.run(list(args), cwd=cwd, env=env)
    if result.returncode != 0:
        print(f"\nERROR: '{label}' exited with code {result.returncode}.", file=sys.stderr)
        sys.exit(result.returncode)


def tf_output(tf_dir: Path, key: str) -> str:
    """Return a single terraform output value as a string."""
    result = subprocess.run(
        ["terraform", "output", "-json"],
        cwd=tf_dir, capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)[key]["value"]  # type: ignore[no-any-return]


def require_tfvars(tf_dir: Path) -> None:
    tfvars = tf_dir / "terraform.tfvars"
    example = tf_dir / "terraform.tfvars.example"
    if not tfvars.exists():
        print(
            f"\nERROR: {tfvars} not found.\n"
            f"Copy the example and fill in your values:\n"
            f"  cp {example} {tfvars}",
            file=sys.stderr,
        )
        sys.exit(1)


def get_registry() -> tuple[str, str]:
    """Return (registry_with_slash, region) derived from the caller's AWS identity."""
    session = boto3.session.Session()
    region = session.region_name or "us-east-1"
    account_id = boto3.client("sts", region_name=region).get_caller_identity()["Account"]
    return f"{account_id}.dkr.ecr.{region}.amazonaws.com/", region


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

def step_bootstrap() -> None:
    header("Step 1 — Bootstrap Terraform remote state")
    run("terraform", "init", cwd=ROOT / "bootstrap")
    run(
        "terraform", "apply", "-auto-approve",
        "-var=name_prefix=llm-budget-enforcer",
        '-var=tags={"project":"llm-budget-enforcer"}',
        cwd=ROOT / "bootstrap",
    )


def step_cluster() -> None:
    header("Step 2 — Provision EKS test cluster (test-infra/)")
    require_tfvars(ROOT / "test-infra")
    run("terraform", "init", cwd=ROOT / "test-infra")
    run("terraform", "apply", "-auto-approve", cwd=ROOT / "test-infra")
    configure_cmd = tf_output(ROOT / "test-infra", "configure_kubectl")
    print(f"\nConfiguring kubectl: {configure_cmd}")
    run(*configure_cmd.split(), cwd=ROOT)


def step_infra() -> None:
    header("Step 3 — Provision AWS infrastructure (terraform/)")
    require_tfvars(ROOT / "terraform")
    run("terraform", "init", cwd=ROOT / "terraform")
    run("terraform", "apply", "-auto-approve", cwd=ROOT / "terraform")


def step_ecr(registry: str) -> None:
    header("Step 4 — ECR setup + Docker login")
    run("uv", "run", "scripts/ecr_setup.py", cwd=ROOT)


def step_build(registry: str) -> None:
    header("Step 5 — Build and push proxy + webhook images")
    import os
    env = {**os.environ, "REGISTRY": registry}
    run("uv", "run", "scripts/docker_build.py", cwd=ROOT, env=env)
    run("docker", "push", f"{registry}llm-budget-enforcer-proxy:latest", cwd=ROOT)
    run("docker", "push", f"{registry}llm-budget-enforcer-webhook:latest", cwd=ROOT)


def step_deploy(registry: str) -> None:
    header("Step 6 — Deploy to Kubernetes + generate TLS cert")
    import os
    # registry without trailing slash for deploy.py
    env = {**os.environ, "REGISTRY": registry.rstrip("/")}
    run("uv", "run", "scripts/deploy.py", cwd=ROOT, env=env)


def step_e2e(registry: str, region: str) -> None:
    header("Step 7 — E2E test setup")

    # 7a: test-pods terraform (needs enforcer_role_arn from main terraform)
    print("--- 7a: Provisioning test-pod IAM (test-pods/terraform/) ---")
    enforcer_role_arn = tf_output(ROOT / "terraform", "enforcer_role_arn")
    print(f"  enforcer_role_arn = {enforcer_role_arn}")
    run("terraform", "init", cwd=ROOT / "test-pods" / "terraform")
    run(
        "terraform", "apply", "-auto-approve",
        f"-var=enforcer_role_arn={enforcer_role_arn}",
        f"-var=region={region}",
        cwd=ROOT / "test-pods" / "terraform",
    )

    # 7b: write the e2e-test DynamoDB budget record (200 tokens — exhausted in ~25 calls at ~8 tokens each)
    print("\n--- 7b: Writing e2e-test budget record to DynamoDB ---")
    table_name = tf_output(ROOT / "terraform", "dynamodb_table_name")
    dynamo = boto3.client("dynamodb", region_name=region)
    dynamo.put_item(
        TableName=table_name,
        Item={
            "team_id":      {"S": "e2e-test"},
            "token_budget": {"N": "200"},
            "alert_at_pct": {"N": "80"},
        },
    )
    print(f"  Written team_id=e2e-test token_budget=200 to {table_name}")

    # 7c: build and push the test-client image
    print("\n--- 7c: Building and pushing test-client image ---")
    import os
    run(
        "docker", "build",
        "-t", f"{registry}llm-budget-enforcer-test-client:latest",
        "test-pods/client/",
        cwd=ROOT,
    )
    run("docker", "push", f"{registry}llm-budget-enforcer-test-client:latest", cwd=ROOT)

    # 7d: apply test-pods k8s manifests
    print("\n--- 7d: Applying test-pods Kubernetes manifests ---")
    env = {**os.environ, "REGISTRY": registry.rstrip("/")}
    run("uv", "run", "scripts/deploy.py", "--test-pods", cwd=ROOT, env=env)

    print("\n--- E2E setup complete ---")
    print("To run the test job:")
    print("  kubectl delete job bedrock-proxy-e2e -n llm-budget-enforcer-test --ignore-not-found")
    print(f"  REGISTRY={registry.rstrip('/')} uv run scripts/deploy.py --test-pods")
    print("  kubectl wait --for=condition=complete job/bedrock-proxy-e2e -n llm-budget-enforcer-test --timeout=300s")
    print("  kubectl logs job/bedrock-proxy-e2e -n llm-budget-enforcer-test -c test-client")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--skip-bootstrap", action="store_true", help="Skip Step 1 (remote state already exists)")
    parser.add_argument("--skip-cluster",   action="store_true", help="Skip Step 2 (EKS cluster already running)")
    parser.add_argument("--skip-build",     action="store_true", help="Skip Steps 4-5 (images already in ECR)")
    parser.add_argument("--skip-e2e",       action="store_true", help="Skip Step 7 (no E2E test setup)")
    args = parser.parse_args()

    registry, region = get_registry()
    print(f"AWS region : {region}")
    print(f"ECR registry: {registry}")

    if not args.skip_bootstrap:
        step_bootstrap()

    if not args.skip_cluster:
        step_cluster()

    step_infra()

    if not args.skip_build:
        step_ecr(registry)
        step_build(registry)

    step_deploy(registry)

    if not args.skip_e2e:
        step_e2e(registry, region)

    header("Provisioning complete")
    print("LLM Budget Enforcer is running. Label any namespace to enable injection:")
    print("  kubectl label namespace <ns> llm-budget-enforcer/inject=enabled")


if __name__ == "__main__":
    main()
