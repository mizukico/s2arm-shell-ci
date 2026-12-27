#!/usr/bin/env python3
"""Assemble the I1 submission-manifest.json after the private release assets exist.

usage: build_ios_manifest.py <evidence-dir> <output.json> \
  --ipa <path> --ipa-asset-name <name> \
  --evidence-zip <path> --evidence-asset-name <name> \
  --release-json <gh api release json> --run-json <run json> --jobs-json <jobs json> \
  --private-repo <owner/repo> --public-repo <owner/repo> --release-tag <tag> \
  --bundle-id <id> --version <v> --build <n> --min-ios <x>
"""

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


def asset_entry(release: dict, name: str, local_path: Path):
    assets = release.get("assets", [])
    a = next((x for x in assets if x.get("name") == name), None)
    if a is None:
        raise SystemExit(f"release has no asset named {name}")
    local_sha = sha256_file(local_path)
    local_bytes = local_path.stat().st_size
    digest = a.get("digest")
    if digest != f"sha256:{local_sha}":
        raise SystemExit(f"asset digest mismatch for {name}: release={digest} local=sha256:{local_sha}")
    if a.get("size") != local_bytes:
        raise SystemExit(f"asset size mismatch for {name}: release={a.get('size')} local={local_bytes}")
    return {
        "name": name,
        "asset_id": a.get("id"),
        "bytes": local_bytes,
        "sha256": local_sha,
        "digest": digest,
        "state": a.get("state"),
        "content_type": a.get("content_type"),
        "download_url": a.get("browser_download_url"),
        "api_url": a.get("url"),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("evidence")
    ap.add_argument("output")
    ap.add_argument("--ipa", required=True)
    ap.add_argument("--ipa-asset-name", required=True)
    ap.add_argument("--evidence-zip", required=True)
    ap.add_argument("--evidence-asset-name", required=True)
    ap.add_argument("--release-json", required=True)
    ap.add_argument("--run-json", required=True)
    ap.add_argument("--jobs-json", required=True)
    ap.add_argument("--private-repo", required=True)
    ap.add_argument("--public-repo", required=True)
    ap.add_argument("--release-tag", required=True)
    ap.add_argument("--bundle-id", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--build", required=True)
    ap.add_argument("--min-ios", required=True)
    args = ap.parse_args()

    evidence = Path(args.evidence).resolve()
    output = Path(args.output).resolve()
    ipa = Path(args.ipa).resolve()
    evidence_zip = Path(args.evidence_zip).resolve()

    release = json.loads(Path(args.release_json).read_text(encoding="utf-8"))
    run = json.loads(Path(args.run_json).read_text(encoding="utf-8"))
    jobs_doc = json.loads(Path(args.jobs_json).read_text(encoding="utf-8"))
    host = read_json(evidence / "host.json", {}) or {}
    gate = read_json(evidence / "ipa-gate.json", {}) or {}
    bundle = read_json(evidence / "ios-bundle-check.json", {}) or {}
    bundle_extracted = read_json(evidence / "ios-bundle-check-extracted.json", {}) or {}
    deps = read_json(evidence / "ios-deps-manifest.json", {}) or {}
    build = read_json(evidence / "ios-build-summary.json", {}) or {}

    ipa_asset = asset_entry(release, args.ipa_asset_name, ipa)
    evidence_asset = asset_entry(release, args.evidence_asset_name, evidence_zip)
    manifest_asset = next((a for a in release.get("assets", []) if a.get("name") == "submission-manifest.json"), None)
    # The manifest asset is uploaded after this file is generated; record the asset fields only
    # when the release JSON already knows it (otherwise null; re-read after upload).
    manifest_asset_entry = None
    if manifest_asset is not None:
        manifest_asset_entry = {
            "name": "submission-manifest.json", "asset_id": manifest_asset.get("id"),
            "bytes": manifest_asset.get("size"), "digest": manifest_asset.get("digest"),
            "download_url": manifest_asset.get("browser_download_url"),
        }

    jobs = []
    for j in jobs_doc.get("jobs", []):
        jobs.append({
            "id": j.get("id"), "name": j.get("name"), "status": j.get("status"),
            "conclusion": j.get("conclusion"), "started_at": j.get("started_at"),
            "completed_at": j.get("completed_at"), "runner_name": j.get("runner_name"),
            "html_url": j.get("html_url"),
        })

    doc = {
        "schema": 1,
        "stage": "final-ios-unsigned-ipa",
        "release": args.version,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "verdict": "PASS" if (gate.get("verdict") == "PASS" and bundle.get("verdict") == "PASS"
                               and bundle_extracted.get("verdict") == "PASS") else "FAIL",
        "run": {
            "id": run.get("id"), "run_attempt": run.get("run_attempt"), "event": run.get("event"),
            "html_url": run.get("html_url"), "head_sha": run.get("head_sha"),
            "workflow_name": run.get("name"), "path": run.get("path"),
            "status": run.get("status"), "conclusion": run.get("conclusion"),
            "created_at": run.get("created_at"), "updated_at": run.get("updated_at"),
            "jobs": jobs,
        },
        "source": {
            "repo": "mizukico/srwog-md-android",
            "commit": host.get("source_commit"),
            "branch": "ios-i1-integration-20261226",
            "workflow_sha": host.get("workflow_sha"),
        },
        "identity": {
            "release": args.version,
            "public_version": args.version,
            "bundle_id": args.bundle_id,
            "short_version": args.version,
            "build_number": args.build,
            "internal_build_number": args.build,
            "min_ios": args.min_ios,
            "version_scheme": "CFBundleShortVersionString is the public rNNN release label; "
                              "CFBundleVersion is the independent numeric internal build "
                              "2100000000 + int(NNN) (r010 -> 2100000010), monotonic across releases.",
            "plist_normalization": "CI derives the release identity from the release input via "
                                   "release_versioning.py and writes CFBundleShortVersionString=rNNN "
                                   "and CFBundleVersion=2100000000+NNN over the CLI's SFO defaults.",
        },
        "artifacts": {
            "ipa": ipa_asset,
            "evidence_zip": evidence_asset,
            "submission_manifest": manifest_asset_entry,
            "private_repo": args.private_repo,
            "release_tag": args.release_tag,
            "release_url": release.get("html_url"),
            "release_target_commitish": release.get("target_commitish"),
            "download_hint": f"gh release download {args.release_tag} -R {args.private_repo} --pattern "
                             f"'{args.ipa_asset_name}'",
        },
        "gate": {
            "verdict": gate.get("verdict"),
            "checks_total": gate.get("checks_total"),
            "checks_failed": gate.get("checks_failed"),
            "failed_checks": [c for c in gate.get("checks", []) if c.get("status") != "PASS"],
            "build_number": (gate.get("details") or {}).get("build_number"),
            "members": (gate.get("details") or {}).get("members"),
            "uncompressed_bytes": (gate.get("details") or {}).get("uncompressed_bytes"),
            "macho_count": (gate.get("details") or {}).get("macho_count"),
        },
        "bundle_check": {
            "app_dir": bundle.get("app"),
            "verdict": bundle.get("verdict"),
            "checks_total": bundle.get("checks_total"),
            "checks_failed": bundle.get("checks_failed"),
            "failed_checks": [c for c in bundle.get("checks", []) if c.get("status") != "PASS"],
            "executable": (bundle.get("details") or {}).get("bundle", {}).get("executable"),
            "executable_bytes": (bundle.get("details") or {}).get("executable_bytes"),
            "executable_sha256": (bundle.get("details") or {}).get("executable_sha256"),
            "build_version": (bundle.get("details") or {}).get("build_version"),
            "dylibs": (bundle.get("details") or {}).get("dylibs"),
            "files": (bundle.get("details") or {}).get("files"),
            "guest_image": (bundle.get("details") or {}).get("guest_image"),
            "hygiene_counts": (bundle.get("details") or {}).get("hygiene_counts"),
            "extracted_ipa_verdict": bundle_extracted.get("verdict"),
            "extracted_ipa_checks_total": bundle_extracted.get("checks_total"),
        },
        "plist": (bundle.get("details") or {}).get("bundle"),
        "build": build,
        "host": {
            "runner": host.get("runner"),
            "uname": host.get("uname"),
            "cpu": host.get("cpu"), "ncpu": host.get("ncpu"), "mem_bytes": host.get("mem_bytes"),
            "sw_vers": host.get("sw_vers"),
            "xcode_version": host.get("xcode_version"), "xcode_build": host.get("xcode_build"),
            "clang_version": host.get("clang_version"),
            "ios_sdk_version": host.get("ios_sdk_version"),
            "ios_sdk_path": host.get("ios_sdk_path"),
            "ios_sdk_build_version": host.get("ios_sdk_build_version"),
            "ios_clang_version": host.get("ios_clang_version"),
            "go_version": host.get("go_version"),
            "cmake_version": host.get("cmake_version"), "ninja_version": host.get("ninja_version"),
        },
        "dependencies": {
            "target_triple": deps.get("target_triple"),
            "iphoneos_sdk_version": deps.get("iphoneos_sdk_version"),
            "tarballs": deps.get("tarballs"),
            "libraries": deps.get("libraries"),
            "build_options": deps.get("build_options"),
            "known_limitations": deps.get("known_limitations"),
        },
        "not_verified": [
            "No device install, launch or runtime observation: the IPA is unsigned and was never run.",
            "No codesign / provisioning / entitlements: signing is the user's later step on a device.",
            "Metal/UIKit runtime behaviour on device, touch input and audio were not exercised.",
            "curl is HTTP-only (built without TLS); HTTPS is not available in this build.",
            "No iPhone performance or memory measurement.",
            "CFBundleShortVersionString uses the public rNNN label, which is non-numeric and does not "
            "match Apple's documented numeric-only format; App Store Connect validation is not targeted. "
            "Device/sideload acceptance of the non-numeric short version is not verified here.",
        ],
        "notes": [
            "Final playable IPA: Payload/eboot.app has exactly 18 root files: eboot, Info.plist, guest_image.bin, "
            "13 loose AppIcon-{20,29,40,58,60,76,80,87,120,152,167,180,1024}.png icons (CFBundleIcons / "
            "CFBundleIcons~ipad / CFBundleIconFiles, no CFBundleIconName) and two touch sprites "
            "(mecha_edge_anchor.png, mecha_radar_arc.png); no app0 game data.",
            "Final integration (source bb039c2): early boot.log/crash.log and crash handler chain, launch/device/"
            "data/stage probes, touch overlay + ScePad gamepad backend, icon set, frame sampler, scene classifier, "
            "display scaling, save picker; no engine screenshot env is set by the workflow (system screenshots only).",
            "guest_image.bin is the generated 21,729,280-byte guest memory image (same sha256 as the private input); "
            "the gate accepts it only at the app root with that exact size and sha256.",
            "All third-party libraries are static iPhoneOS arm64 archives built on the runner from pinned sources; "
            "otool -L lists only system dylibs/frameworks.",
            "CFBundleShortVersionString is the public release label rNNN (r010, r011, ...). "
            "CFBundleVersion is the internal numeric build 2100000000+NNN (monotonic across private iOS releases; "
            "r010=2100000010 is above legacy date builds such as 2026122702). CFBundleIdentifier is passed "
            "through PS4RECOMP_IOS_BUNDLE_ID.",
            "No Actions artifact or public release was used; all artifacts are assets of this private release.",
        ],
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote", output)
    print("verdict:", doc["verdict"])
    print("ipa:", ipa_asset["name"], ipa_asset["bytes"], ipa_asset["sha256"])
    print("evidence:", evidence_asset["name"], evidence_asset["bytes"], evidence_asset["sha256"])
    return 0 if doc["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
