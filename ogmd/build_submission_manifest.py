#!/usr/bin/env python3
"""Assemble the final submission-manifest.json after the private release asset exists."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence")
    ap.add_argument("output")
    ap.add_argument("--release-json", required=True)
    ap.add_argument("--zip", required=True)
    ap.add_argument("--run-json", required=True)
    ap.add_argument("--jobs-json", required=True)
    ap.add_argument("--private-repo", required=True)
    ap.add_argument("--release-tag", required=True)
    args = ap.parse_args()

    evidence = Path(args.evidence).resolve()
    output = Path(args.output).resolve()
    zip_path = Path(args.zip).resolve()
    release = json.loads(Path(args.release_json).read_text(encoding="utf-8"))
    run = json.loads(Path(args.run_json).read_text(encoding="utf-8"))
    jobs_doc = json.loads(Path(args.jobs_json).read_text(encoding="utf-8"))
    host = read_json(evidence / "host.json", {})
    metal_device = (evidence / "metal-device.txt").read_text(encoding="utf-8").strip() \
        if (evidence / "metal-device.txt").exists() else None
    index = read_json(evidence / "files-index.json", {"files": []})
    provenance = read_json(evidence / "input-provenance.json", {})
    primary = read_json(evidence / "run_report.json", {}) or {}
    quit_probe = read_json(evidence / "quit_probe" / "run_report.json", {}) or {}
    bundle = read_json(evidence / "bundle-manifest.json", {}) or {}
    hygiene = read_json(evidence / "binary-hygiene.json", {}) or {}
    ips = read_json(evidence / "ips-scan.json", {}) or {}
    snapshot = read_json(evidence / "source-snapshot.json", {}) or {}
    snapshot_archive = read_json(evidence / "generated-source.tar.zst.sha256", {}) or {}
    generator_sha = (evidence / "ps4-recomp.sha256").read_text(encoding="utf-8").split()[0] \
        if (evidence / "ps4-recomp.sha256").exists() else None
    generator_version = (evidence / "generator-version.txt").read_text(encoding="utf-8").strip() \
        if (evidence / "generator-version.txt").exists() else None

    assets = release.get("assets", [])
    asset = next((a for a in assets if a.get("name") == zip_path.name), None)
    if asset is None:
        raise SystemExit(f"release has no asset named {zip_path.name}")
    zip_sha = sha256_file(zip_path)
    zip_bytes = zip_path.stat().st_size
    asset_digest = asset.get("digest")
    if asset_digest != f"sha256:{zip_sha}":
        raise SystemExit(f"release digest {asset_digest} != local zip sha256:{zip_sha}")
    if asset.get("size") != zip_bytes:
        raise SystemExit(f"release asset size {asset.get('size')} != local {zip_bytes}")

    job = jobs_doc["jobs"][0]
    files_by_path = {x["path"]: x for x in index.get("files", [])}
    logs = []
    for rel in ("build.log", "generate.log", "generator-build.log", "run.log",
                "run_report.json", "quit_probe/run.log", "quit_probe/run_report.json",
                "otool-deps-ps4_app.txt", "otool-load-commands-ps4_app.txt", "otool-rpaths.txt",
                "otool-deps-bundled-dylibs.txt", "codesign-dv-ps4_app.txt",
                "codesign-verify.txt", "binary-hygiene.json", "ips-scan.json",
                "source-snapshot.json", "generated-source.tar.zst.sha256",
                "input-provenance.json", "metal-device.txt"):
        if rel in files_by_path:
            logs.append({"file": rel, "bytes": files_by_path[rel]["bytes"],
                         "sha256": files_by_path[rel]["sha256"]})

    screenshots = []
    for item in primary.get("screenshot_files", []):
        screenshots.append({
            "file": "screenshots/" + item["name"],
            "bytes": item["bytes"],
            "width": item["width"],
            "height": item["height"],
            "sha256": item["sha256"],
        })
    quit_screens = []
    for item in quit_probe.get("screenshot_files", []):
        quit_screens.append({
            "file": "quit_probe/screenshots/" + item["name"],
            "bytes": item["bytes"], "width": item["width"], "height": item["height"],
            "sha256": item["sha256"],
        })

    runtime = {
        "command": " ".join(primary.get("command", [])),
        "cwd": primary.get("cwd"),
        "env": primary.get("env"),
        "env_overrides": primary.get("env_overrides"),
        "data_root": primary.get("app_dir"),
        "data_root_writable": primary.get("data_root"),
        "guest_image": primary.get("guest_image"),
        "guest_image_sha256": primary.get("guest_image_sha256"),
        "clean_env": primary.get("clean_env"),
        "metal_backend": primary.get("backend"),
        "metal_init_seconds": primary.get("metal_init_seconds"),
        "first_flip_s": primary.get("first_flip_log_seconds"),
        "first_flip_marker_seconds": primary.get("first_flip_marker_seconds"),
        "exit_code": primary.get("exit_code"),
        "termination": primary.get("termination"),
        "timed_out": primary.get("timed_out"),
        "killed": primary.get("killed"),
        "started_at": primary.get("started_utc"),
        "elapsed_s": primary.get("elapsed_seconds"),
        "peak_rss_bytes": primary.get("peak_rss_bytes"),
        "peak_rss_mb": primary.get("peak_rss_mb"),
        "peak_rss_source": "resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss (bytes on macOS)",
        "screenshots": primary.get("screenshots"),
        "screenshot_interval_s": primary.get("shot_every_seconds"),
    }
    quit_summary = {
        "command": " ".join(quit_probe.get("command", [])),
        "cwd": quit_probe.get("cwd"),
        "env": quit_probe.get("env"),
        "quit_after_s": quit_probe.get("quit_after_s"),
        "quit_after_marker_seconds": quit_probe.get("quit_after_marker_seconds"),
        "metal_backend": quit_probe.get("backend"),
        "metal_init_seconds": quit_probe.get("metal_init_seconds"),
        "first_flip_s": quit_probe.get("first_flip_log_seconds"),
        "exit_code": quit_probe.get("exit_code"),
        "timed_out": quit_probe.get("timed_out"),
        "killed": quit_probe.get("killed"),
        "termination": quit_probe.get("termination"),
        "elapsed_s": quit_probe.get("elapsed_seconds"),
        "peak_rss_bytes": quit_probe.get("peak_rss_bytes"),
        "peak_rss_mb": quit_probe.get("peak_rss_mb"),
        "peak_rss_source": "resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss (bytes on macOS)",
        "screenshots": quit_probe.get("screenshots"),
        "screenshot_files": quit_screens,
    }
    runner = {
        "name": job.get("runner_name"),
        "group": job.get("runner_group_name"),
        "labels": job.get("labels"),
        "os": host.get("runner", {}).get("os"),
        "arch": host.get("runner", {}).get("arch"),
        "image_os": host.get("runner", {}).get("image_os"),
        "image_version": host.get("runner", {}).get("image_version"),
        "machine": host.get("architecture"),
        "cpu": host.get("cpu"),
        "ncpu": host.get("ncpu"),
        "mem_bytes": host.get("mem_bytes"),
    }
    toolchain = {
        "sw_vers": host.get("sw_vers"),
        "sw_vers_text": f"{host.get('sw_vers', {}).get('product')} "
                        f"{host.get('sw_vers', {}).get('version')} "
                        f"({host.get('sw_vers', {}).get('build')})",
        "macos_version": host.get("sw_vers", {}).get("version"),
        "macos_build": host.get("sw_vers", {}).get("build"),
        "xcodebuild": host.get("xcodebuild"),
        "xcode_version": host.get("xcode_version"),
        "xcode_build": host.get("xcode_build"),
        "xcode_select": host.get("xcode_select"),
        "clang": host.get("clang"),
        "clang_version": host.get("clang_version"),
        "sdk_version": host.get("sdk_version"),
        "sdk_path": host.get("sdk_path"),
        "sdk_build_version": host.get("sdk_build_version"),
        "go_version": host.get("go_version"),
        "cmake_version": host.get("cmake_version"),
        "ninja_version": host.get("ninja_version"),
        "python_version": host.get("python_version"),
        "displays_text": host.get("displays_text"),
        "metal_device": metal_device,
    }
    evidence_files = list(index.get("files", []))
    files_index_path = evidence / "files-index.json"
    if files_index_path.exists():
        evidence_files.append({
            "path": "files-index.json",
            "bytes": files_index_path.stat().st_size,
            "sha256": sha256_file(files_index_path),
        })
    manifest = {
        "p1_submission": 2,
        "submitted_by": "月之民构建",
        "submitted_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "supersedes": "51835458284",
        "run": {
            "repo": "mizukico/s2arm-shell-ci",
            "workflow": run.get("path"),
            "run_id": run.get("id"),
            "run_attempt": run.get("run_attempt"),
            "run_number": run.get("run_number"),
            "workflow_id": run.get("workflow_id"),
            "job_id": job.get("id"),
            "job_name": job.get("name"),
            "head_sha": run.get("head_sha"),
            "url": run.get("html_url"),
            "event": run.get("event"),
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "created_at": run.get("created_at"),
            "run_started_at": run.get("run_started_at"),
            "updated_at": run.get("updated_at"),
            "runner": runner,
            "steps": [{"number": s.get("number"), "name": s.get("name"),
                       "conclusion": s.get("conclusion"), "status": s.get("status")}
                      for s in job.get("steps", [])],
        },
        "toolchain": toolchain,
        "inputs": {
            "source_pkg": provenance.get("source_pkg"),
            "extractor": provenance.get("extractor"),
            "reextract_verification": provenance.get("reextract_verification"),
            "original_tree": provenance.get("original_tree"),
            "android_data": provenance.get("android_data"),
            "source_snapshot": {
                "file_count": snapshot.get("file_count"),
                "total_bytes": snapshot.get("total_bytes"),
                "manifest": "source-snapshot.sha256",
                "json": "source-snapshot.json",
                "archive": snapshot_archive,
            },
            "generator": {
                "binary": "src/bin/ps4-recomp",
                "binary_sha256": generator_sha,
                "version": generator_version,
                "source_repo": os.environ.get("OGMD_SOURCE_REPO"),
                "source_commit": os.environ.get("OGMD_SOURCE_REF"),
                "patch": "ogmd/patches/0001-darwin-equeue-zstd.patch",
                "command": (
                    "ps4-recomp -target darwin -compile=false -j 2 "
                    "-app-dir $RUNNER_TEMP/ogmd-input/game/app0 "
                    "-o $RUNNER_TEMP/ogmd-build $RUNNER_TEMP/ogmd-input/uroot/eboot.bin"
                ),
            },
        },
        "artifact": {
            "storage": "private_github_release_asset",
            "repo": args.private_repo,
            "release_tag": args.release_tag,
            "id": asset.get("id"),
            "asset_id": asset.get("id"),
            "name": asset.get("name"),
            "size_in_bytes": asset.get("size"),
            "digest": asset.get("digest"),
            "state": asset.get("state"),
            "api_url": asset.get("url"),
            "local_zip_sha256": zip_sha,
            "local_zip_bytes": zip_bytes,
            "expired": False,
            "workflow_run_id": run.get("id"),
        },
        "executable": bundle.get("executable"),
        "bundle": {
            "file_count": bundle.get("file_count"),
            "dylib_count": bundle.get("dylib_count"),
            "total_bytes": bundle.get("total_bytes"),
            "manifest": "bundle-manifest.json",
            "otool_deps": "otool-deps-ps4_app.txt",
            "otool_load_commands": "otool-load-commands-ps4_app.txt",
            "rpaths": "otool-rpaths.txt",
            "codesign_dv": "codesign-dv-ps4_app.txt",
            "codesign_verify": "codesign-verify.txt",
        },
        "binary_hygiene": hygiene,
        "runtime": runtime,
        "quit_probe": quit_summary,
        "screenshots": screenshots,
        "logs": logs,
        "ips_scan": {
            "new_ips_count": ips.get("new_ips_count"),
            "new_ps4_app_ips": ips.get("new_ps4_app_ips", []),
            "new_unrelated_ips": ips.get("new_unrelated_ips", []),
            "ps4_app_related_count": ips.get("ps4_app_related_count"),
            "verdict": ips.get("verdict"),
            "file": "ips-scan.json",
        },
        "evidence_files": evidence_files,
        "measurement_notes": {
            "fps": "not a display frame rate; only guest present submission cadence",
            "displayed": "Metal presentedTime is 0 on the virtual runner; displayed=0 means unmeasured, not dropped frames",
            "primary_exit": "SIGTERM at the 240 s harness deadline, exit 143; not a crash and not a normal exit",
            "normal_exit": "quit_probe uses PS4_GNM_QUIT_AFTER_S and exits 0",
            "display_and_device_fps": "not measured on this virtual runner; requires real Mac/iPhone instrumentation",
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "manifest": str(output), "run_id": run.get("id"),
        "asset": asset.get("name"), "asset_digest": asset.get("digest"),
        "screenshots": len(screenshots), "quit_exit": quit_probe.get("exit_code"),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
