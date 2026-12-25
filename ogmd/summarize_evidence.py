#!/usr/bin/env python3
"""Write evidence/manifest.json and a short GitHub step summary."""

import hashlib
import json
import os
import sys
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: summarize_evidence.py <evidence-dir>")
    evidence = Path(sys.argv[1]).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    manifest_path = evidence / "manifest.json"
    if manifest_path.exists():
        manifest_path.unlink()

    run_report = None
    report_path = evidence / "run_report.json"
    if report_path.exists():
        try:
            run_report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            run_report = {"parse_error": str(exc)}

    files = []
    for path in sorted(evidence.rglob("*")):
        if not path.is_file() or path == manifest_path:
            continue
        files.append({
            "path": path.relative_to(evidence).as_posix(),
            "bytes": path.stat().st_size,
            "sha256": sha256(path),
        })

    manifest = {
        "schema": 1,
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
        "workflow_sha": os.environ.get("GITHUB_SHA"),
        "job": os.environ.get("GITHUB_JOB"),
        "run_report": run_report,
        "files": files,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    lines = [
        "## OGMD P1 macOS arm64",
        "",
        f"- run: `{os.environ.get('GITHUB_RUN_ID', '?')}` attempt "
        f"`{os.environ.get('GITHUB_RUN_ATTEMPT', '?')}`",
        f"- workflow SHA: `{os.environ.get('GITHUB_SHA', '?')}`",
        f"- evidence files: {len(files) + 1}",
    ]
    if run_report is not None:
        lines.extend([
            f"- launched: `{run_report.get('exe', '?')}` ({run_report.get('exe_bytes', '?')} bytes)",
            f"- elapsed: `{run_report.get('elapsed_seconds', '?')}` s; exit code "
            f"`{run_report.get('exit_code', '?')}`; timed out: `{run_report.get('timed_out', '?')}`",
            f"- screenshots: `{run_report.get('screenshots', '?')}`",
        ])
        files_on_disk = ", ".join(x.get("name", "?") for x in run_report.get("screenshot_files", [])[:8])
        if files_on_disk:
            lines.append(f"- first screenshots: {files_on_disk}")
    else:
        lines.append("- run_report.json is absent (the run step did not finish)")

    text = "\n".join(lines) + "\n"
    print(text)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as f:
            f.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
