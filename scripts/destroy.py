#!/usr/bin/env python3
"""Tear down all llm-budget-enforcer resources in reverse order.

  1  Delete E2E test Kubernetes resources (test-pods/k8s/)
  2  Destroy test-pods Terraform (Pod Identity association)
  3  Delete llm-budget-enforcer Kubernetes resources (k8s/)
  4  Destroy main Terraform (DynamoDB, SNS, CloudWatch, IAM)
  5  Destroy EKS cluster (test-infra/)                           --all only
  6  Destroy bootstrap state bucket                              --all only

Usage:
    uv run scripts/destroy.py           # removes k8s + AWS infra, keeps EKS cluster
    uv run scripts/destroy.py --all     # full teardown including cluster + state bucket
"""
import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def header(msg: str) -> None:
    bar = "=" * (len(msg) + 4)
    print(f"\n{bar}")
    print(f"  {msg}")
    print(f"{bar}\n")


def run(*args: str, cwd: Path | None = None, check: bool = True) -> int:
    """Run a command, streaming output. Returns the exit code."""
    print(f"$ {' '.join(args)}")
    result = subprocess.run(list(args), cwd=cwd)
    if check and result.returncode != 0:
        print(f"\nERROR: command exited with code {result.returncode}.", file=sys.stderr)
        sys.exit(result.returncode)
    return result.returncode


def kubectl(*args: str) -> int:
    """Run kubectl, tolerating failures (resources may not exist)."""
    return run("kubectl", *args, check=False)


def tf_destroy(tf_dir: Path, extra_vars: list[str] | None = None) -> None:
    """Run terraform destroy in a directory, skipping gracefully if no state exists."""
    state_file = tf_dir / "terraform.tfstate"
    tfvars = tf_dir / "terraform.tfvars"

    # Init first so the providers are available
    run("terraform", "init", "-reconfigure", cwd=tf_dir)

    cmd = ["terraform", "destroy", "-auto-approve"]
    if extra_vars:
        cmd += extra_vars
    # If no tfvars, pass a placeholder for required vars that have no default
    if not tfvars.exists() and (tf_dir / "variables.tf").exists():
        # Pass empty-string placeholders so terraform doesn't prompt
        from pathlib import Path as _Path
        import re
        variables_text = (_Path(tf_dir) / "variables.tf").read_text()
        required = re.findall(r'variable\s+"(\w+)"[^}]*?(?!\s*default)', variables_text)
        # Actually just skip if we can detect there's no state to destroy
        result = subprocess.run(
            ["terraform", "show", "-json"], cwd=tf_dir,
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            import json
            state = json.loads(result.stdout)
            if not state.get("values", {}).get("root_module", {}).get("resources"):
                print(f"  No resources in state for {tf_dir.name} — skipping destroy.")
                return

    run(*cmd, cwd=tf_dir, check=False)  # non-fatal: partial state is acceptable


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

def step_delete_e2e_k8s() -> None:
    header("Step 1 — Delete E2E test Kubernetes resources")
    rc = kubectl("get", "namespace", "llm-budget-enforcer-test")
    if rc != 0:
        print("  Namespace llm-budget-enforcer-test not found — skipping.")
        return
    kubectl("delete", "-k", str(ROOT / "test-pods" / "k8s"), "--ignore-not-found")
    kubectl("delete", "job", "bedrock-proxy-e2e", "-n", "llm-budget-enforcer-test", "--ignore-not-found")
    kubectl("delete", "namespace", "llm-budget-enforcer-test", "--ignore-not-found")


def step_destroy_e2e_tf() -> None:
    header("Step 2 — Destroy test-pods Terraform")
    tf_dir = ROOT / "test-pods" / "terraform"
    # enforcer_role_arn is required but we may not have tfvars; pass a dummy if needed
    tfvars = tf_dir / "terraform.tfvars"
    extra: list[str] = []
    if not tfvars.exists():
        extra = ["-var=enforcer_role_arn=arn:aws:iam::000000000000:role/placeholder"]
    tf_destroy(tf_dir, extra)


def step_delete_k8s() -> None:
    header("Step 3 — Delete llm-budget-enforcer Kubernetes resources")
    rc = kubectl("get", "namespace", "llm-budget-enforcer")
    if rc != 0:
        print("  Namespace llm-budget-enforcer not found — skipping.")
        return
    kubectl("delete", "mutatingwebhookconfiguration", "llm-budget-enforcer", "--ignore-not-found")
    kubectl("delete", "-k", str(ROOT / "k8s"), "--ignore-not-found")
    kubectl("delete", "secret", "llm-budget-enforcer-webhook-tls", "-n", "llm-budget-enforcer", "--ignore-not-found")


def step_destroy_infra() -> None:
    header("Step 4 — Destroy main Terraform (DynamoDB, SNS, CloudWatch, IAM)")
    tf_destroy(ROOT / "terraform")


def step_destroy_cluster() -> None:
    header("Step 5 — Destroy EKS cluster (test-infra/)")
    tf_destroy(ROOT / "test-infra")


def step_destroy_bootstrap() -> None:
    header("Step 6 — Destroy bootstrap state bucket")
    print("  NOTE: destroying the bootstrap bucket removes all Terraform state.")
    print("  Skipping automatic destroy — run manually if intended:")
    print(f"    cd {ROOT / 'bootstrap'} && terraform destroy")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--all", action="store_true",
        help="Also destroy EKS cluster (test-infra/) — leaves bootstrap state bucket in place",
    )
    args = parser.parse_args()

    print("This will delete llm-budget-enforcer Kubernetes resources and AWS infrastructure.")
    if args.all:
        print("--all flag set: EKS cluster (test-infra/) will also be destroyed.")
    try:
        confirm = input("\nType 'yes' to continue: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        confirm = ""
    if confirm != "yes":
        print("Aborted.")
        sys.exit(0)

    step_delete_e2e_k8s()
    step_destroy_e2e_tf()
    step_delete_k8s()
    step_destroy_infra()

    if args.all:
        step_destroy_cluster()
        step_destroy_bootstrap()

    header("Teardown complete")


if __name__ == "__main__":
    main()
