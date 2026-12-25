#!/usr/bin/env python3
"""Parse the `-target ios` CLI build log into ios-build-summary.json and assert the expected
689-unit compile + link completed.

usage: summarize_ios_build.py <build.log> <out.json> [--expect-emitted 688] [--expect-asm 250]
                              [--expect-c 438] [--expect-compile-total 689]

The 688 emitted units are the engineering 689-unit plan minus the Android event queue
ps4_equeue_android.c (see build_ios_deps.sh / the workflow header). The ninja progress total
is 689 = 688 compile steps + 1 LINK step.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("out")
    ap.add_argument("--expect-emitted", type=int, default=688)
    ap.add_argument("--expect-asm", type=int, default=250)
    ap.add_argument("--expect-c", type=int, default=438)
    ap.add_argument("--expect-compile-total", type=int, default=689)
    args = ap.parse_args()

    text = Path(args.log).read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    emitted = None
    m = re.search(r"Emitted (\d+) source files \((\d+) assembly, (\d+) C\)", text)
    if m:
        emitted = {"total": int(m.group(1)), "assembly": int(m.group(2)), "c_like": int(m.group(3))}

    prog_total = None
    prog_done = 0
    last_progress = ""
    link_step = None
    for ln in lines:
        mp = re.match(r"^\[(\d+)/(\d+)\] (.*)$", ln.strip())
        if mp:
            done, total, what = int(mp.group(1)), int(mp.group(2)), mp.group(3)
            prog_done = max(prog_done, done)
            prog_total = total
            last_progress = what
            if "LINK" in what:
                link_step = done
    warnings = [ln for ln in lines if "warning:" in ln.lower()]
    errors = [ln for ln in lines if re.search(r"(^|\s)error:", ln)]
    success_line = next((ln.strip() for ln in reversed(lines) if "All tasks completed successfully" in ln), None)
    compiled_line = next((ln.strip() for ln in lines if "Compiled binary:" in ln), None)

    checks = [
        ("emitted_count", emitted is not None and emitted["total"] == args.expect_emitted, emitted),
        ("emitted_assembly_count", emitted is not None and emitted["assembly"] == args.expect_asm, emitted),
        ("emitted_c_count", emitted is not None and emitted["c_like"] == args.expect_c, emitted),
        ("compile_total_matches", prog_total == args.expect_compile_total, prog_total),
        ("compile_progress_reached_end", prog_done == prog_total and prog_total is not None, prog_done),
        ("link_step_present", link_step is not None, link_step),
        ("success_line_present", success_line is not None, success_line),
    ]
    items = []
    for name, ok, detail in checks:
        items.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": str(detail)[:500]})
        print(f"{'PASS' if ok else 'FAIL'} {name} | {str(detail)[:200]}")

    doc = {
        "schema": 1,
        "target": "ios",
        "emitted": emitted,
        "ninja": {"total": prog_total, "last_done": prog_done, "last_step": last_progress,
                  "link_step": link_step},
        "compiled_binary_line": compiled_line,
        "success_line": success_line,
        "warning_count": len(warnings),
        "warning_samples": warnings[:10],
        "error_count": len(errors),
        "error_samples": errors[:10],
        "checks_total": len(items),
        "checks_failed": sum(1 for x in items if x["status"] != "PASS"),
        "checks": items,
    }
    doc["verdict"] = "PASS" if doc["checks_failed"] == 0 else "FAIL"
    Path(args.out).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"BUILD SUMMARY: {doc['verdict']} ({len(items) - doc['checks_failed']}/{len(items)}) warnings={len(warnings)}")
    for w in warnings[:10]:
        print("  warning:", w[:300])
    return 0 if doc["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
