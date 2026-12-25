#!/usr/bin/env python3
"""Write host.txt + host.json with the runner toolchain facts used by the P1 evidence."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path


def out(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return p.stdout.strip() if p.returncode == 0 else f"(exit {p.returncode}) {p.stderr.strip()}"
    except Exception as exc:
        return f"(unavailable: {exc})"


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: host_facts.py <evidence-dir>")
    evidence = Path(sys.argv[1]).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    job_start_epoch = time.time()
    (evidence / "job-start.epoch").write_text(f"{job_start_epoch:.6f}\n", encoding="utf-8")
    src = Path(os.environ.get("GITHUB_WORKSPACE", ".")) / "src"
    source_commit = out(["git", "-C", str(src), "rev-parse", "HEAD"])
    xcodebuild = out(["xcodebuild", "-version"])
    xcode_lines = xcodebuild.splitlines()
    clang = out(["clang", "--version"])
    disk = shutil.disk_usage(os.environ.get("RUNNER_TEMP", "/"))
    facts = {
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "job_start_epoch": job_start_epoch,
        "workflow_sha": os.environ.get("GITHUB_SHA"),
        "source_commit": source_commit,
        "runner": {
            "name": os.environ.get("RUNNER_NAME"),
            "os": os.environ.get("RUNNER_OS"),
            "arch": os.environ.get("RUNNER_ARCH"),
            "image_os": os.environ.get("ImageOS"),
            "image_version": os.environ.get("ImageVersion"),
            "labels": ["xcode-27"],
        },
        "uname": out(["uname", "-a"]),
        "architecture": platform.machine(),
        "cpu": out(["sysctl", "-n", "machdep.cpu.brand_string"]),
        "ncpu": out(["sysctl", "-n", "hw.ncpu"]),
        "mem_bytes": out(["sysctl", "-n", "hw.memsize"]),
        "disk_runner_temp": {"total": disk.total, "used": disk.used, "free": disk.free},
        "sw_vers": {
            "product": out(["sw_vers", "-productName"]),
            "version": out(["sw_vers", "-productVersion"]),
            "build": out(["sw_vers", "-buildVersion"]),
        },
        "xcode_select": out(["xcode-select", "-p"]),
        "xcodebuild": xcodebuild,
        "xcode_version": xcode_lines[0] if xcode_lines else "",
        "xcode_build": xcode_lines[1] if len(xcode_lines) > 1 else "",
        "clang": clang,
        "clang_version": clang.splitlines()[0] if clang else "",
        "sdk_version": out(["xcrun", "--sdk", "macosx", "--show-sdk-version"]),
        "sdk_path": out(["xcrun", "--sdk", "macosx", "--show-sdk-path"]),
        "sdk_build_version": out(["xcrun", "--sdk", "macosx", "--show-sdk-build-version"]),
        "ios_sdk_version": out(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"]),
        "ios_sdk_path": out(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"]),
        "ios_sdk_build_version": out(["xcrun", "--sdk", "iphoneos", "--show-sdk-build-version"]),
        "ios_clang_version": (out(["xcrun", "--sdk", "iphoneos", "clang", "--version"]).splitlines() or [""])[0],
        "go_version": out(["go", "version"]),
        "cmake_version": out(["cmake", "--version"]).splitlines()[0] if out(["cmake", "--version"]) else "",
        "ninja_version": out(["ninja", "--version"]),
        "python_version": sys.version.split()[0],
        "displays_text": out(["system_profiler", "SPDisplaysDataType"], timeout=60),
    }
    (evidence / "host.json").write_text(json.dumps(facts, indent=2) + "\n", encoding="utf-8")
    text = [
        f"workflow_sha={facts['workflow_sha']}",
        f"source_commit={facts['source_commit']}",
        f"started_utc={facts['started_utc']}",
        f"runner_name={facts['runner']['name']} image_os={facts['runner']['image_os']} image_version={facts['runner']['image_version']}",
        f"uname={facts['uname']}",
        f"architecture={facts['architecture']} cpu={facts['cpu']} ncpu={facts['ncpu']} mem_bytes={facts['mem_bytes']}",
        f"disk_runner_temp={facts['disk_runner_temp']}",
        f"sw_vers={facts['sw_vers']}",
        f"xcode_select={facts['xcode_select']}",
        f"xcodebuild={facts['xcodebuild'].replace(chr(10), ' | ')}",
        f"clang={facts['clang_version']}",
        f"sdk_version={facts['sdk_version']} sdk_build={facts['sdk_build_version']} sdk_path={facts['sdk_path']}",
        f"ios_sdk_version={facts['ios_sdk_version']} ios_sdk_build={facts['ios_sdk_build_version']} ios_sdk_path={facts['ios_sdk_path']}",
        f"ios_clang={facts['ios_clang_version']}",
        f"go_version={facts['go_version']}",
        f"cmake={facts['cmake_version']} ninja={facts['ninja_version']} python={facts['python_version']}",
        "--- system_profiler SPDisplaysDataType ---",
        facts["displays_text"],
    ]
    (evidence / "host.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    print("\n".join(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
