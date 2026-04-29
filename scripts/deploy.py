#!/usr/bin/env python3
"""Set ECR image URIs in kustomization files and apply to the cluster.

Usage:
    REGISTRY=123456789.dkr.ecr.us-east-1.amazonaws.com uv run scripts/deploy.py
    REGISTRY=... TAG=v1.2.0 uv run scripts/deploy.py
    REGISTRY=... uv run scripts/deploy.py --test-pods   # deploy test-pods/k8s/ only

Environment variables:
    REGISTRY  ECR registry URI without trailing slash (required)
    TAG       Image tag to deploy (default: latest)
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def patch_kustomization(kustomize_dir: Path, registry: str, tag: str, images: list[str]) -> None:
    """Rewrite newName/newTag lines in kustomization.yaml without external tooling."""
    kustomization = kustomize_dir / "kustomization.yaml"
    lines = kustomization.read_text().splitlines(keepends=True)

    current_image: str | None = None
    patched: list[str] = []

    for line in lines:
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        prefix = " " * indent

        if stripped.startswith("- name:"):
            name = stripped.split(":", 1)[1].split("#")[0].strip()
            current_image = name if name in images else None

        if current_image and stripped.startswith("newName:"):
            line = f"{prefix}newName: {registry}/{current_image}\n"
        elif current_image and stripped.startswith("newTag:"):
            line = f"{prefix}newTag: {tag}\n"

        patched.append(line)

    kustomization.write_text("".join(patched))
    for name in images:
        print(f"  {name} -> {registry}/{name}:{tag}")


def _tf_output(tf_dir: Path, key: str) -> str:
    """Read a single terraform output value; returns empty string if unavailable."""
    result = subprocess.run(
        ["terraform", "output", "-json"],
        cwd=tf_dir, capture_output=True, text=True,
    )
    if result.returncode != 0:
        return ""
    try:
        return json.loads(result.stdout)[key]["value"]
    except (KeyError, json.JSONDecodeError):
        return ""


def patch_webhook_aws_env(deployment_yaml: Path, tf_dir: Path) -> None:
    """Patch ENFORCER_SNS_TOPIC_ARN and ENFORCER_DYNAMODB_TABLE from terraform outputs.

    This keeps real AWS resource identifiers out of the committed YAML while
    ensuring the webhook always points at the correct live resources.
    """
    sns_arn    = _tf_output(tf_dir, "sns_topic_arn")
    table_name = _tf_output(tf_dir, "dynamodb_table_name")
    if not sns_arn and not table_name:
        print("  (no terraform outputs found — skipping AWS env patch)")
        return

    lines = deployment_yaml.read_text().splitlines(keepends=True)
    patched: list[str] = []
    in_env_name: str | None = None
    for line in lines:
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        prefix = " " * indent
        if stripped.startswith("- name: ENFORCER_SNS_TOPIC_ARN"):
            in_env_name = "SNS"
        elif stripped.startswith("- name: ENFORCER_DYNAMODB_TABLE"):
            in_env_name = "DYNAMO"
        elif stripped.startswith("- name:"):
            in_env_name = None

        if in_env_name == "SNS" and stripped.startswith("value:") and sns_arn:
            line = f'{prefix}value: "{sns_arn}"\n'
            in_env_name = None
        elif in_env_name == "DYNAMO" and stripped.startswith("value:") and table_name:
            line = f'{prefix}value: "{table_name}"\n'
            in_env_name = None

        patched.append(line)

    deployment_yaml.write_text("".join(patched))
    if sns_arn:
        print(f"  ENFORCER_SNS_TOPIC_ARN -> {sns_arn}")
    if table_name:
        print(f"  ENFORCER_DYNAMODB_TABLE -> {table_name}")


def patch_sidecar_image_env(deployment_yaml: Path, registry: str, tag: str) -> None:
    """Update the SIDECAR_IMAGE env var value in the webhook deployment manifest.

    Kustomize image substitution only rewrites container image: fields, not env var
    values. The webhook reads SIDECAR_IMAGE to know which image to inject, so it must
    also carry the full ECR URI.
    """
    lines = deployment_yaml.read_text().splitlines(keepends=True)
    patched: list[str] = []
    in_sidecar_name = False
    for line in lines:
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        prefix = " " * indent
        if stripped.startswith("- name: SIDECAR_IMAGE"):
            in_sidecar_name = True
        elif in_sidecar_name and stripped.startswith("value:"):
            line = f"{prefix}value: \"{registry}/llm-budget-enforcer-proxy:{tag}\"\n"
            in_sidecar_name = False
        elif stripped.startswith("- name:"):
            in_sidecar_name = False
        patched.append(line)
    deployment_yaml.write_text("".join(patched))
    print(f"  SIDECAR_IMAGE -> {registry}/llm-budget-enforcer-proxy:{tag}")


def kubectl_apply(kustomize_dir: Path) -> None:
    result = subprocess.run(["kubectl", "apply", "-k", str(kustomize_dir)])
    if result.returncode != 0:
        sys.exit(result.returncode)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-pods", action="store_true", help="Deploy test-pods/k8s/ only")
    args = parser.parse_args()

    registry = os.environ.get("REGISTRY", "").rstrip("/")
    if not registry:
        print("Error: REGISTRY environment variable is required.")
        print("  export REGISTRY=<account>.dkr.ecr.<region>.amazonaws.com")
        sys.exit(1)

    tag = os.environ.get("TAG", "latest")

    if args.test_pods:
        kdir = ROOT / "test-pods" / "k8s"
        print(f"Patching {kdir / 'kustomization.yaml'} ...")
        patch_kustomization(kdir, registry, tag, ["llm-budget-enforcer-test-client"])
        print(f"Applying {kdir} ...")
        kubectl_apply(kdir)
    else:
        kdir = ROOT / "k8s"
        print(f"Patching {kdir / 'kustomization.yaml'} ...")
        patch_kustomization(kdir, registry, tag, ["llm-budget-enforcer-proxy", "llm-budget-enforcer-webhook"])
        print(f"Patching SIDECAR_IMAGE in webhook-deployment.yaml ...")
        patch_sidecar_image_env(kdir / "webhook-deployment.yaml", registry, tag)
        print(f"Patching AWS resource env vars from terraform outputs ...")
        patch_webhook_aws_env(kdir / "webhook-deployment.yaml", ROOT / "terraform")
        print(f"Applying {kdir} ...")
        kubectl_apply(kdir)
        print()
        print("Regenerating webhook TLS cert (pod IP may have changed after rollout) ...")
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "gen_webhook_cert.py")],
        )
        if result.returncode != 0:
            sys.exit(result.returncode)


if __name__ == "__main__":
    main()
