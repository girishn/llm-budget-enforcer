#!/usr/bin/env python3
"""Format code with ruff.

Usage:
    uv run scripts/fmt.py
"""
import subprocess
import sys


def main() -> None:
    result = subprocess.run(["uv", "run", "ruff", "format", "proxy/", "webhook/"])
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
