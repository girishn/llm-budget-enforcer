#!/usr/bin/env python3
"""Create ECR repositories and authenticate Docker.

Creates repos for all images in this project and runs `docker login`
so subsequent docker push commands work without credential errors.

Usage:
    uv run scripts/ecr_setup.py
    AWS_DEFAULT_REGION=us-east-1 uv run scripts/ecr_setup.py

Environment variables:
    AWS_DEFAULT_REGION  AWS region (default: us-east-1)
    AWS_PROFILE         AWS profile to use (optional)

Prints the REGISTRY prefix to set for docker_build.py and docker push.
"""
import subprocess
import sys

import boto3
from botocore.exceptions import ClientError

REGION = boto3.session.Session().region_name or "us-east-1"

REPOSITORIES = [
    "llm-budget-enforcer-proxy",
    "llm-budget-enforcer-webhook",
    "llm-budget-enforcer-test-client",
]


def ensure_repo(ecr: "boto3.client", name: str) -> str:
    try:
        response = ecr.describe_repositories(repositoryNames=[name])
        uri = response["repositories"][0]["repositoryUri"]
        print(f"  exists: {uri}")
        return uri
    except ClientError as e:
        if e.response["Error"]["Code"] != "RepositoryNotFoundException":
            raise
    response = ecr.create_repository(
        repositoryName=name,
        imageTagMutability="MUTABLE",
        imageScanningConfiguration={"scanOnPush": True},
    )
    uri = response["repository"]["repositoryUri"]
    print(f"  created: {uri}")
    return uri


def docker_login(ecr: "boto3.client", registry: str) -> None:
    print(f"\nAuthenticating Docker to {registry} ...")
    token = ecr.get_authorization_token()
    import base64
    auth = token["authorizationData"][0]["authorizationToken"]
    password = base64.b64decode(auth).decode().split(":", 1)[1]
    result = subprocess.run(
        ["docker", "login", "--username", "AWS", "--password-stdin", registry],
        input=password,
        text=True,
    )
    if result.returncode != 0:
        print("Docker login failed.")
        sys.exit(result.returncode)
    print("Docker login succeeded.")


def main() -> None:
    print(f"Region: {REGION}\n")
    ecr = boto3.client("ecr", region_name=REGION)

    account_id = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
    registry   = f"{account_id}.dkr.ecr.{REGION}.amazonaws.com"

    print("Ensuring ECR repositories exist:")
    for repo in REPOSITORIES:
        ensure_repo(ecr, repo)

    docker_login(ecr, registry)

    print(f"\nREGISTRY={registry}/")
    print("\nRun builds with:")
    print(f"  REGISTRY={registry}/ uv run scripts/docker_build.py")
    print(f"  REGISTRY={registry}/ docker build -t {registry}/llm-budget-enforcer-test-client:latest test-pods/client/")


if __name__ == "__main__":
    main()
