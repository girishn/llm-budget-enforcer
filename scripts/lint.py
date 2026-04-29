#!/usr/bin/env python3
"""Run ruff check and mypy.

Usage:
    uv run scripts/lint.py
"""
import subprocess
import sys


def main() -> None:
    checks = [
        ["uv", "run", "ruff", "check", "proxy/", "webhook/"],
        ["uv", "run", "mypy", "proxy/", "webhook/"],
    ]
    for cmd in checks:
        result = subprocess.run(cmd)
        if result.returncode != 0:
            sys.exit(result.returncode)


if __name__ == "__main__":
    main()
