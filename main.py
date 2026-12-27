#!/usr/bin/env python3
"""Sandbox shim for the Cakra Theta Desk entry.

The grading sandbox has no network and holds no secrets, and nothing the
live bot does happens in here. All this program owes the grader is the
bind receipt: it takes PREDICTED.json from the repository root the sandbox
mounted (MAKEFUN_BOT_DIR, default /bot) and places a byte-identical copy
in the output directory (MAKEFUN_OUTPUT_DIR, default /output), creating
that directory first when it does not exist yet.

Exit status is 0 only when the copy landed; a missing or unreadable
receipt prints the reason to stderr and exits 1 so the failure is loud
instead of grading an empty output.
"""

import os
import shutil
import sys
from pathlib import Path


def receipt_paths():
    """Where the bind receipt is read from and where it must end up."""
    source_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    return source_dir / "PREDICTED.json", output_dir


def main():
    receipt, output_dir = receipt_paths()
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(receipt, output_dir / "PREDICTED.json")
    except OSError as problem:
        print(f"could not copy {receipt} into {output_dir}: {problem}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
