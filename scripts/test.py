#!/usr/bin/env python3
"""Run the test suite.

Usage:
    uv run scripts/test.py                          # full suite
    uv run scripts/test.py proxy/tests/test_foo.py  # single file
    uv run scripts/test.py proxy/tests/test_foo.py::test_bar  # single test
"""
import subprocess
import sys


def main() -> None:
    paths = sys.argv[1:] or ["proxy/", "webhook/"]
    result = subprocess.run(["uv", "run", "pytest", *paths, "-v"])
    sys.exit(result.returncode)


if __name__ == "__main__":
    main()
