#!/usr/bin/env python3
"""Run terraform plan in terraform/.

Usage:
    uv run scripts/tf_plan.py
"""
import subprocess
import sys
from pathlib import Path


def main() -> None:
    tf_dir = Path(__file__).parent.parent / "terraform"
    result = subprocess.run(["terraform", "plan"], cwd=tf_dir)
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
