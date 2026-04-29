#!/usr/bin/env python3
"""Run terraform validate + tflint in terraform/.

Usage:
    uv run scripts/tf_validate.py
"""
import subprocess
import sys
from pathlib import Path


def main() -> None:
    tf_dir = Path(__file__).parent.parent / "terraform"
    checks = [
        ["terraform", "validate"],
        ["tflint"],
    ]
    for cmd in checks:
        result = subprocess.run(cmd, cwd=tf_dir)
        if result.returncode != 0:
            sys.exit(result.returncode)


if __name__ == "__main__":
    main()
