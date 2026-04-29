#!/usr/bin/env python3
"""Build Docker images.

Usage:
    uv run scripts/docker_build.py
    REGISTRY=123456789.dkr.ecr.ap-southeast-2.amazonaws.com/ uv run scripts/docker_build.py
    TAG=v0.1.0 uv run scripts/docker_build.py

Environment variables:
    REGISTRY  Container registry prefix (optional, include trailing slash)
    TAG       Image tag (default: latest)
"""
import os
import subprocess
import sys


def main() -> None:
    registry = os.environ.get("REGISTRY", "")
    tag = os.environ.get("TAG", "latest")

    images = [
        ("llm-budget-enforcer-proxy", "Dockerfile"),
        ("llm-budget-enforcer-webhook", "webhook/Dockerfile"),
    ]

    for name, dockerfile in images:
        full_tag = f"{registry}{name}:{tag}"
        print(f"Building {full_tag} ...")
        result = subprocess.run(["docker", "build", "-t", full_tag, "-f", dockerfile, "."])
        if result.returncode != 0:
            sys.exit(result.returncode)


if __name__ == "__main__":
    main()
