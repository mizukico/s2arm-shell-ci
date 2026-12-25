#!/usr/bin/env python3
"""Scan the delivered executable for embedded build-host / old fallback path strings."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: check_binary_hygiene.py <ps4_app> <evidence-dir>")
    exe = Path(sys.argv[1]).resolve()
    evidence = Path(sys.argv[2]).resolve()
    data = exe.read_bytes()
    patterns = {
        "runner_users_path": b"/Users/runner",
        "old_uroot_fallback": b"ogmd-input/uroot",
        "windows_drive_path": b"F:\\DSH",
        "homebrew_absolute_path": b"/opt/homebrew/",
    }
    counts = {name: data.count(needle) for name, needle in patterns.items()}
    result = {
        "schema": 1,
        "file": exe.name,
        "bytes": len(data),
        "counts": counts,
        "pass": counts["runner_users_path"] == 0 and counts["old_uroot_fallback"] == 0
                 and counts["windows_drive_path"] == 0,
    }
    (evidence / "binary-hygiene.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
