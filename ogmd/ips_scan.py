#!/usr/bin/env python3
"""Scan macOS DiagnosticReports for new .ips crash reports and copy any into evidence."""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: ips_scan.py <evidence-dir> <job-start-epoch-file>")
    evidence = Path(sys.argv[1]).resolve()
    since = float(Path(sys.argv[2]).read_text().strip())
    dirs = [
        Path.home() / "Library/Logs/DiagnosticReports",
        Path("/Library/Logs/DiagnosticReports"),
    ]
    found = []
    scanned = []
    for d in dirs:
        if not d.is_dir():
            scanned.append({"dir": str(d), "exists": False})
            continue
        entries = []
        for p in sorted(d.glob("*.ips")):
            st = p.stat()
            entries.append({"name": p.name, "mtime": st.st_mtime, "bytes": st.st_size})
            if st.st_mtime >= since - 60 or "ps4_app" in p.name.lower() or "ogmd" in p.name.lower():
                found.append(p)
        scanned.append({"dir": str(d), "exists": True, "ips_total": len(entries),
                        "ips": entries[-50:]})
    dest = evidence / "ips"
    dest.mkdir(exist_ok=True)
    copied = []
    for p in found:
        target = dest / p.name
        shutil.copy2(p, target)
        copied.append({"name": p.name, "bytes": p.stat().st_size, "source": str(p)})
    result = {
        "schema": 1,
        "since_epoch": since,
        "since_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since)),
        "scanned": scanned,
        "new_or_ps4_app_ips": copied,
        "new_ips_count": len(copied),
        "verdict": "clean" if not copied else "ips_present",
    }
    (evidence / "ips-scan.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (evidence / "ips-scan.txt").write_text(
        "\n".join([f"since={result['since_utc']}",
                   *[f"dir={x['dir']} exists={x['exists']} ips_total={x.get('ips_total', 0)}" for x in scanned],
                   f"new_or_ps4_app_ips={result['new_ips_count']}"]) + "\n", encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("new_ips_count", "verdict")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
