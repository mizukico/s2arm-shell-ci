#!/usr/bin/env python3
"""Read-only content gate for an unsigned OGMD iOS IPA (Python stdlib only).

The gate refuses to pass an IPA that has anything outside Payload/, a non-arm64
Mach-O, game data, a code signature/provisioning profile, JIT/get-task-allow
entitlements, missing Info.plist keys, or a non-monotonic build number.

CFBundleShortVersionString accepts the public rNNN release label (r010, r011, ...) in
addition to the legacy numeric dotted form. For rNNN the gate also requires the
internal CFBundleVersion to equal 2100000000 + NNN (r010 -> 2100000010).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import re
import stat
import struct
import sys
import time
import zipfile
from pathlib import Path

ARM64_CPU = 0x0100000C
FORBIDDEN_EXT = (".zpsarc", ".psarc", ".cpk", ".pkg", ".prx", ".sprx")
FORBIDDEN_PATH_WORDS = (
    "app0", "eboot.bin", "patch0101", "slim.cpk",
    "sce_module", "fpkg101", "gamedata.zip",
)
FORBIDDEN_ENTITLEMENT_TOKENS = (
    b"get-task-allow", b"dynamic-codesigning", b"allow-jit",
    b"allow-unsigned-executable-memory", b"disable-library-validation",
)

# Final (playable) bundle: loose PNG app icons at the bundle root, listed by CFBundleIcons /
# CFBundleIcons~ipad / CFBundlePrimaryIcon / CFBundleIconFiles (+ legacy top-level
# CFBundleIconFiles). There is no asset catalog, hence no CFBundleIconName.
ICON_SIZES = (20, 29, 40, 58, 60, 76, 80, 87, 120, 152, 167, 180, 1024)
ICON_NAMES = tuple(f"AppIcon-{s}.png" for s in ICON_SIZES)
SPRITE_NAMES = ("mecha_edge_anchor.png", "mecha_radar_arc.png")
FINAL_EXTRA_FILES = ICON_NAMES + SPRITE_NAMES           # 15 extra root files -> 18 total
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# Final playable build markers. The CI link uses -Wl,-x and -dead_strip: C symbol names are gone
# in the delivered executable (verified locally with an ld64.lld relink using the same flags), so
# the markers are stable string literals / ObjC runtime strings that survive stripping:
# earliest pre-main boot log, early signal/NSException handlers, fault injection hook, scene
# classifier log, save picker, frame sampler, touch overlay and gamepad bridge classes.
FINAL_BINARY_MARKERS = (
    b"[ios-probe] boot pre-main", b"stage=early_handlers_installed", b"OGMD_IOS_BOOT_FAULT",
    b"[ios-touch] scene %d -> %d", b"reloadSavePickerIfNeeded", b"FrameSampler",
    b"OGMDTouchOverlayView", b"OGMDGamepadBridge",
    b"gamedata_unpack_begin",   # W3082 first-launch GameData.zip self-unpack gate
    b"[ios-diag]",              # W3087/W3089 Documents/PS4Recomp/diag.env diagnostics
    b"gnm_capture_next.flag",   # W3089 file-triggered GNM target dump
)

# Public rNNN release label and its independent numeric CFBundleVersion mapping.
RELEASE_LABEL_RE = re.compile(r"r(?:0[1-9][0-9]|[1-9][0-9]{2})")
RELEASE_BUILD_BASE = 2100000000


def is_png(data: bytes) -> bool:
    return data[:8] == PNG_MAGIC


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def macho_info(head: bytes):
    """Return architectures of a Mach-O/fat header, or None for a non-Mach-O."""
    if len(head) < 8:
        return None
    magic = head[:4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
        big = magic == b"\xca\xfe\xba\xbe"
        endian = "big" if big else "little"
        nfat = int.from_bytes(head[4:8], endian)
        if nfat <= 0 or nfat > 32 or 8 + nfat * 20 > len(head):
            return {"fat": True, "error": "bad_fat_header"}
        archs = []
        off = 8
        for _ in range(nfat):
            cpu = int.from_bytes(head[off:off + 4], endian)
            archs.append(cpu)
            off += 20
        return {"fat": True, "archs": archs}
    if magic == b"\xcf\xfa\xed\xfe":
        return {"fat": False, "archs": [struct.unpack("<I", head[4:8])[0]]}
    if magic == b"\xce\xfa\xed\xfe":
        return {"fat": False, "archs": [struct.unpack("<I", head[4:8])[0]]}
    return None


def is_arm64_only(info) -> bool:
    return bool(info) and "archs" in info and bool(info["archs"]) and all(
        a == ARM64_CPU for a in info["archs"]
    )


def version_tuple(s: str):
    parts = str(s).strip().split(".")
    return tuple(int(x) for x in parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("ipa")
    ap.add_argument("--json", default="ipa-gate.json")
    ap.add_argument("--expect-bundle-id", default=None)
    ap.add_argument("--expect-version", default=None)
    ap.add_argument("--expect-build", default=None)
    ap.add_argument("--expect-min-os", default=None)
    ap.add_argument("--previous-build-number", type=int, default=0)
    ap.add_argument("--min-os-floor", default="15.0")
    ap.add_argument("--max-member-bytes", type=int, default=256 * 1024 * 1024)
    ap.add_argument("--guest-image-bytes", type=int, default=None,
                    help="require <app>/guest_image.bin (the generated guest memory image) to have this size")
    ap.add_argument("--guest-image-sha256", default=None,
                    help="require <app>/guest_image.bin to have this SHA-256")
    ap.add_argument("--require-exact-app-files", action="store_true",
                    help="require the .app to contain exactly {executable, Info.plist, guest_image.bin}")
    args = ap.parse_args()

    ipa = Path(args.ipa).resolve()
    results = []
    details = {}

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": str(detail)[:1000]})
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" | {str(detail)[:700]}" if detail != "" else ""))
        return ok

    print("== OGMD iOS IPA content gate ==")
    print("ipa:", ipa)
    if not check("ipa_exists", ipa.is_file(), str(ipa)):
        return finish(results, args, details, ipa)
    ipa_bytes = ipa.stat().st_size
    ipa_sha = hashlib.sha256(ipa.read_bytes()).hexdigest()
    details.update({"ipa": str(ipa), "ipa_bytes": ipa_bytes, "ipa_sha256": ipa_sha})
    if not check("ipa_is_zip", zipfile.is_zipfile(ipa), f"{ipa_bytes} bytes"):
        return finish(results, args, details, ipa)

    with zipfile.ZipFile(ipa) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        details["members"] = len(names)
        details["uncompressed_bytes"] = sum(i.file_size for i in infos)
        details["compressed_members_bytes"] = sum(i.compress_size for i in infos)
        details["top_level"] = sorted({n.split("/", 1)[0] for n in names})
        details["largest_members"] = sorted(
            [{"name": i.filename, "bytes": i.file_size} for i in infos],
            key=lambda x: x["bytes"], reverse=True)[:10]

        # Archive hygiene: exactly Payload/ at top level, no traversal, no symlink,
        # no case-insensitive duplicate member paths.
        regular = [i for i in infos if not i.is_dir()]
        check("only_payload_top_level", set(details["top_level"]) == {"Payload"}, details["top_level"])
        bad_names = [n for n in names if n.startswith("/") or "\\" in n or any(
            part == ".." for part in n.split("/"))]
        check("no_absolute_or_traversal_member", not bad_names, bad_names[:10])
        symlinks = []
        for i in infos:
            mode = (i.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                symlinks.append(i.filename)
        check("no_symlink_members", not symlinks, symlinks[:10])
        lowered = [i.filename.lower() for i in infos]
        dups = sorted({x for x in lowered if lowered.count(x) > 1})
        check("no_case_insensitive_duplicate_paths", not dups, dups[:10])
        check("no_macos_resource_junk", not any(("__MACOSX" in n or n.endswith(".DS_Store")) for n in names))

        app_roots = sorted({"/".join(n.split("/")[:2]) for n in names
                            if n.startswith("Payload/") and len(n.split("/")) >= 2
                            and n.split("/")[1].endswith(".app")})
        check("single_payload_app", len(app_roots) == 1, app_roots)
        app_root = app_roots[0] if len(app_roots) == 1 else None
        details["app_root"] = app_root
        # Directory entries (e.g. the "Payload/" member written by Info-ZIP `zip -r`) are not
        # files: only regular members must live inside the single .app.
        outside_app = [i.filename for i in infos if not i.is_dir() and (
            app_root is None or (i.filename != app_root and not i.filename.startswith(app_root + "/")))]
        check("all_files_inside_single_app", not outside_app, outside_app[:10])

        # Read Info.plist from the single app bundle.
        plist_name = (app_root + "/Info.plist") if app_root else None
        info = {}
        if plist_name and plist_name in names:
            try:
                info = plistlib.loads(zf.read(plist_name))
            except Exception as exc:
                details["plist_error"] = repr(exc)
        check("info_plist_present_and_parsable", isinstance(info, dict) and bool(info), plist_name or "")
        details["info_plist"] = {
            k: info.get(k) for k in (
                "CFBundleIdentifier", "CFBundleExecutable", "CFBundleName", "CFBundleDisplayName",
                "CFBundleShortVersionString", "CFBundleVersion", "MinimumOSVersion",
                "LSRequiresIPhoneOS", "UIRequiredDeviceCapabilities", "UIDeviceFamily",
                "UISupportedInterfaceOrientations", "UIFileSharingEnabled",
                "LSSupportsOpeningDocumentsInPlace", "CFBundlePackageType",
            ) if k in info
        } if isinstance(info, dict) else {}

        required_keys = [
            "CFBundleIdentifier", "CFBundleExecutable", "CFBundleName", "CFBundleDisplayName",
            "CFBundlePackageType", "CFBundleShortVersionString", "CFBundleVersion",
            "MinimumOSVersion", "LSRequiresIPhoneOS", "UIRequiredDeviceCapabilities",
            "UIDeviceFamily", "UISupportedInterfaceOrientations",
            "UIFileSharingEnabled", "LSSupportsOpeningDocumentsInPlace",
        ]
        missing = [k for k in required_keys if k not in info]
        check("info_plist_required_keys", not missing, missing or "all required keys present")
        bid = str(info.get("CFBundleIdentifier", ""))
        check("bundle_id_syntax", bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{2,}", bid)), bid)
        if args.expect_bundle_id:
            check("bundle_id_matches_expected", bid == args.expect_bundle_id, f"{bid} vs {args.expect_bundle_id}")
        exe = str(info.get("CFBundleExecutable", ""))
        check("bundle_package_type_APPL", info.get("CFBundlePackageType") == "APPL", info.get("CFBundlePackageType"))
        check("LSRequiresIPhoneOS_true", info.get("LSRequiresIPhoneOS") is True, info.get("LSRequiresIPhoneOS"))
        short_version = str(info.get("CFBundleShortVersionString", ""))
        short_version_ok = bool(
            re.fullmatch(r"\d+(\.\d+){0,3}", short_version)
            or RELEASE_LABEL_RE.fullmatch(short_version)
        )
        check("short_version_syntax", short_version_ok, short_version)
        if args.expect_version:
            check("short_version_matches_expected", short_version == args.expect_version,
                  f"{short_version} vs {args.expect_version}")
        build_raw = str(info.get("CFBundleVersion", ""))
        check("build_version_is_integer", bool(re.fullmatch(r"\d+", build_raw)), build_raw)
        build_int = int(build_raw) if build_raw.isdigit() else -1
        details["build_number"] = build_int
        if RELEASE_LABEL_RE.fullmatch(short_version):
            expected_release_build = RELEASE_BUILD_BASE + int(short_version[1:])
            details["release_label"] = short_version
            details["expected_release_build"] = expected_release_build
            check("release_build_number_mapping", build_int == expected_release_build,
                  f"{short_version} -> {expected_release_build}; plist CFBundleVersion={build_raw}")
        check("build_number_monotonic", build_int > args.previous_build_number,
              f"build={build_int} previous={args.previous_build_number}")
        if args.expect_build is not None:
            check("build_number_matches_expected", build_raw == str(args.expect_build),
                  f"{build_raw} vs {args.expect_build}")
        min_os = str(info.get("MinimumOSVersion", ""))
        min_ok = False
        try:
            min_ok = len(version_tuple(min_os)) >= 2 and bool(re.fullmatch(r"\d+(\.\d+){1,2}", min_os))
        except Exception:
            min_ok = False
        check("minimum_os_syntax", min_ok, min_os)
        if min_ok:
            try:
                check("minimum_os_not_below_floor", version_tuple(min_os) >= version_tuple(args.min_os_floor),
                      f"{min_os} vs {args.min_os_floor}")
            except Exception as exc:
                check("minimum_os_not_below_floor", False, repr(exc))
        if args.expect_min_os:
            check("minimum_os_matches_expected", min_os == args.expect_min_os,
                  f"{min_os} vs {args.expect_min_os}")
        caps = info.get("UIRequiredDeviceCapabilities", [])
        caps_set = set(caps.keys()) if isinstance(caps, dict) else set(caps)
        check("required_capability_arm64", "arm64" in caps_set, sorted(caps_set))
        families = info.get("UIDeviceFamily", [])
        families_set = set(families) if isinstance(families, list) else set()
        check("device_family_contains_iphone", 1 in families_set, families)
        ori = info.get("UISupportedInterfaceOrientations", [])
        ori_set = set(ori) if isinstance(ori, list) else set()
        check("landscape_orientations", {"UIInterfaceOrientationLandscapeLeft",
                                         "UIInterfaceOrientationLandscapeRight"}.issubset(ori_set),
              sorted(ori_set))
        check("file_sharing_enabled", info.get("UIFileSharingEnabled") is True, info.get("UIFileSharingEnabled"))
        check("open_in_place_enabled", info.get("LSSupportsOpeningDocumentsInPlace") is True,
              info.get("LSSupportsOpeningDocumentsInPlace"))

        # --- final playable bundle: 13 loose app icons + 2 touch sprites + icon plist keys ---
        app_prefix = (app_root + "/") if app_root else ""
        icon_present = [n for n in ICON_NAMES if (app_prefix + n) in names]
        check("app_icon_files_present", len(icon_present) == len(ICON_NAMES),
              f"{len(icon_present)}/{len(ICON_NAMES)} present; missing={sorted(set(ICON_NAMES) - set(icon_present))}")
        sprite_present = [n for n in SPRITE_NAMES if (app_prefix + n) in names]
        check("touch_sprite_files_present", len(sprite_present) == len(SPRITE_NAMES),
              sorted(SPRITE_NAMES))
        bad_png = []
        for n in ICON_NAMES + SPRITE_NAMES:
            member = app_prefix + n
            if member in names and not is_png(zf.read(member)[:8]):
                bad_png.append(n)
        check("icons_and_sprites_are_png", not bad_png, bad_png[:10])
        expected_icon_list = list(ICON_NAMES)

        def _primary_icon_files(block):
            if not isinstance(block, dict):
                return None
            primary = block.get("CFBundlePrimaryIcon")
            if not isinstance(primary, dict):
                return None
            files = primary.get("CFBundleIconFiles")
            return list(files) if isinstance(files, list) else None

        check("info_plist_cfbundleicons_primary_icon_files",
              _primary_icon_files(info.get("CFBundleIcons")) == expected_icon_list,
              _primary_icon_files(info.get("CFBundleIcons")))
        check("info_plist_cfbundleicons_ipad_primary_icon_files",
              _primary_icon_files(info.get("CFBundleIcons~ipad")) == expected_icon_list,
              _primary_icon_files(info.get("CFBundleIcons~ipad")))
        legacy_files = info.get("CFBundleIconFiles")
        check("info_plist_legacy_cfbundleiconfiles",
              isinstance(legacy_files, list) and list(legacy_files) == expected_icon_list, legacy_files)
        check("info_plist_no_cfbundleiconname", "CFBundleIconName" not in info,
              info.get("CFBundleIconName", "(absent)"))
        launch = info.get("UILaunchScreen")
        scene = info.get("UIApplicationSceneManifest")
        check("info_plist_launch_screen_and_scene_manifest",
              isinstance(launch, dict) and isinstance(scene, dict)
              and "PS4IOSSceneDelegate" in str(scene), {"UILaunchScreen": launch is not None, "scene": scene is not None})

        # Game-data ban on member paths: only names, not binary string tables. The one
        # non-code file the iOS runtime needs is the generated guest memory image; it is
        # accepted only at the top level of the single .app and, when the caller passes
        # --guest-image-bytes/--guest-image-sha256, only with the exact expected content.
        guest_member = (app_root + "/guest_image.bin") if app_root else None
        path_hits = []
        for n in names:
            low = n.lower()
            if low.startswith("payload/") and low.endswith(".app/info.plist"):
                continue
            if guest_member is not None and low == guest_member.lower():
                continue
            base = os.path.basename(low)
            if "guest_image" in low or any(w in low for w in FORBIDDEN_PATH_WORDS) \
                    or base.endswith(FORBIDDEN_EXT):
                path_hits.append(n)
        check("no_game_data_paths_or_names", not path_hits, path_hits[:20])
        if args.guest_image_bytes is not None or args.guest_image_sha256 is not None:
            present = guest_member is not None and guest_member in names
            check("guest_image_present", present, guest_member or "")
            if present:
                gdata = zf.read(guest_member)
                if args.guest_image_bytes is not None:
                    check("guest_image_bytes_match", len(gdata) == args.guest_image_bytes,
                          f"{len(gdata)} vs {args.guest_image_bytes}")
                if args.guest_image_sha256 is not None:
                    gsha = sha256_bytes(gdata)
                    check("guest_image_sha256_match", gsha == args.guest_image_sha256.lower(),
                          f"{gsha} vs {args.guest_image_sha256.lower()}")
        if args.require_exact_app_files:
            app_files = sorted(i.filename[len(app_root) + 1:] for i in infos
                               if app_root is not None and not i.is_dir()
                               and i.filename.startswith(app_root + "/"))
            allowed = sorted([exe, "Info.plist", "guest_image.bin"] + list(FINAL_EXTRA_FILES))
            check("app_bundle_exact_files", app_files == allowed,
                  f"got={app_files} allowed={allowed}")
        oversized = [i.filename for i in regular if i.file_size > args.max_member_bytes]
        check("no_oversized_member", not oversized, oversized[:10])

        # Unsigned IPA: no bundle signature, provisioning profile, or entitlement payload.
        sig_hits = [n for n in names if "_CodeSignature" in n]
        check("unsigned_no_CodeSignature", not sig_hits, sig_hits[:5])
        prov_hits = [n for n in names if n.endswith("embedded.mobileprovision")
                     or n.endswith("embedded.provisionprofile")]
        check("unsigned_no_provisioning_profile", not prov_hits, prov_hits[:5])
        entitlement_files = [n for n in names if n.lower().endswith((".entitlements", ".xcent"))]
        check("no_entitlement_files", not entitlement_files, entitlement_files[:5])

        # Scan all member bytes for JIT/get-task-allow entitlement tokens.
        token_hits = []
        for i in infos:
            if i.is_dir() or i.file_size > args.max_member_bytes:
                continue
            data = zf.read(i)
            for token in FORBIDDEN_ENTITLEMENT_TOKENS:
                if token in data.lower():
                    token_hits.append({"file": i.filename, "token": token.decode()})
        check("no_jit_or_get_task_allow_tokens", not token_hits, token_hits[:10])

        # Main executable and every Mach-O are arm64-only.
        main_name = (app_root + "/" + exe) if app_root and exe else None
        check("main_executable_present", bool(main_name) and main_name in names, main_name or "")
        if main_name and main_name in names:
            mi = macho_info(zf.read(main_name)[:4096])
            check("main_executable_arm64_only", is_arm64_only(mi), mi)
            main_data = zf.read(main_name)
            absent = [m.decode() for m in FINAL_BINARY_MARKERS if m not in main_data]
            details["final_feature_markers"] = {
                "present": len(FINAL_BINARY_MARKERS) - len(absent),
                "expected": len(FINAL_BINARY_MARKERS), "absent": absent,
            }
            check("final_feature_markers_in_executable", not absent, absent or
                  f"present={len(FINAL_BINARY_MARKERS)}/{len(FINAL_BINARY_MARKERS)}")
        machos = []
        bad_machos = []
        for i in infos:
            if i.is_dir() or i.file_size < 32:
                continue
            head = zf.read(i)[:4096]
            mi = macho_info(head)
            if mi is None:
                continue
            machos.append({"name": i.filename, "archs": mi.get("archs"),
                           "fat": mi.get("fat")})
            if not is_arm64_only(mi):
                bad_machos.append({"name": i.filename, "info": mi})
        details["macho_count"] = len(machos)
        details["macho_binaries"] = machos
        check("all_macho_arm64_only", bool(machos) and not bad_machos,
              bad_machos[:10] if bad_machos else f"scanned={len(machos)}")

    return finish(results, args, details, ipa, ipa_sha, ipa_bytes)


def finish(results, args, details, ipa, ipa_sha=None, ipa_bytes=None):
    failed = [r for r in results if r["status"] != "PASS"]
    out = {
        "schema": 1,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "ipa": str(ipa),
        "ipa_bytes": ipa_bytes if ipa_bytes is not None else (ipa.stat().st_size if ipa.exists() else None),
        "ipa_sha256": ipa_sha,
        "verdict": "PASS" if results and not failed else "FAIL",
        "checks_total": len(results),
        "checks_failed": len(failed),
        "checks": results,
        "expect": vars(args),
        "details": details,
    }
    out_path = Path(args.json).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"IPA GATE: {out['verdict']} ({len(results) - len(failed)}/{len(results)} checks)")
    print("json:", out_path)
    return 0 if out["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
