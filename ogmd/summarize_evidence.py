#!/usr/bin/env python3
"""Write files-index.json for the evidence tree and print a short run summary."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_report(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"parse_error": str(exc)}


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: summarize_evidence.py <evidence-dir>")
    evidence = Path(sys.argv[1]).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    files = []
    for path in sorted(evidence.rglob("*")):
        if not path.is_file() or path.name in ("files-index.json", "submission-manifest.json"):
            continue
        files.append({
            "path": path.relative_to(evidence).as_posix(),
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
        })
    index = {
        "schema": 1,
        "file_count": len(files),
        "total_bytes": sum(x["bytes"] for x in files),
        "files": files,
    }
    (evidence / "files-index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    primary = load_report(evidence / "run_report.json")
    quit_probe = load_report(evidence / "quit_probe" / "run_report.json")
    lines = ["## OGMD P1 macOS arm64 evidence", "",
             f"- files: {len(files)}; bytes: {index['total_bytes']}"]
    if primary:
        lines += [
            f"- primary: exit={primary.get('exit_code')} timed_out={primary.get('timed_out')} "
            f"termination={primary.get('termination')} elapsed={primary.get('elapsed_seconds')}s "
            f"screenshots={primary.get('screenshots')}",
            f"- primary backend={primary.get('backend')} metal_init_s={primary.get('metal_init_seconds')} "
            f"first_flip_s={primary.get('first_flip_log_seconds')} peak_rss_mb={primary.get('peak_rss_mb')}",
        ]
    else:
        lines.append("- primary run_report.json missing")
    if quit_probe:
        lines.append(
            f"- quit_probe: exit={quit_probe.get('exit_code')} timed_out={quit_probe.get('timed_out')} "
            f"termination={quit_probe.get('termination')} quit_after={quit_probe.get('quit_after_s')} "
            f"quit_marker={quit_probe.get('quit_after_marker_seconds')}")
    else:
        lines.append("- quit_probe/run_report.json missing")
    text = "\n".join(lines) + "\n"
    print(text)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
