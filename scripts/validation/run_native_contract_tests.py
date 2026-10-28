#!/usr/bin/env python3
"""Run native contract tests, including pytest's function-based architecture guards."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST_DIRECTORIES = (
    "src/iag/stellaris/execution/tests",
    "services/stellaris_native_runtime/tools",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--wire-fixture",
        type=Path,
        help="Explicit command-producer C++ test executable for real codec tests.",
    )
    options = parser.parse_args(argv)
    if options.wire_fixture is not None:
        fixture = options.wire_fixture.resolve()
        if not fixture.is_file():
            parser.error(f"Wire fixture does not exist: {fixture}")
        os.environ["IAG_CONSTRAINT_CODEC_TEST_EXE"] = str(fixture)
    for relative in ("src", "services/stellaris_native_runtime/tools"):
        sys.path.insert(0, str(ROOT / relative))

    import pytest

    arguments = ["--import-mode=importlib"]
    if options.quiet:
        arguments.append("-q")
    arguments.extend(str(ROOT / relative) for relative in TEST_DIRECTORIES)
    return int(pytest.main(arguments))


if __name__ == "__main__":
    raise SystemExit(main())
