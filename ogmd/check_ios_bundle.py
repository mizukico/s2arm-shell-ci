#!/usr/bin/env python3
"""Native bundle/Mach-O checks for the flat OGMD iOS .app produced by `-target ios`.

Pure-Python Mach-O parsing (no otool needed for the assertions); the workflow still captures
otool -L / lipo / file / plutil text as human-readable evidence.

usage: check_ios_bundle.py --app <X.app> --json <out.json> [--expected-min-os 26.0]
                           [--expect-executable eboot] [--expect-guest-image-bytes N]
                           [--expect-guest-image-sha256 HEX] [--require-exact-files]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import plistlib
import struct
import subprocess
import sys
import time
from pathlib import Path

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF
CPU_TYPE_ARM64 = 0x0100000C
MH_EXECUTE = 2
LC_BUILD_VERSION = 0x32
LC_VERSION_MIN_IPHONEOS = 0x25
LC_LOAD_DYLIB = 0x0C
LC_LOAD_WEAK_DYLIB = 0x80000018
LC_REEXPORT_DYLIB = 0x8000001F
LC_LOAD_UPWARD_DYLIB = 0x80000023
LC_LAZY_LOAD_DYLIB = 0x20
LC_RPATH = 0x8000001C
LC_MAIN = 0x80000028
DYLIB_CMDS = {LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LOAD_UPWARD_DYLIB, LC_LAZY_LOAD_DYLIB}
PLATFORM_IOS = 2
PLATFORM_IOSSIMULATOR = 7
FORBIDDEN_DYLIB_PARTS = ("/opt/homebrew", "/usr/local", "Cocoa.framework", "/Users/", "@rpath", "@executable_path",
                         "@loader_path", "/private/")
HYGIENE_PATTERNS = {
    "runner_users_path": b"/Users/runner",
    "old_uroot_fallback": b"ogmd-input/uroot",
    "windows_drive_path": b"F:\\DSH",
    "homebrew_absolute_path": b"/opt/homebrew",
}

# Final playable flat bundle: 13 loose app icons + 2 touch sprites at the .app root, plus the
# executable, Info.plist and the generated guest image -> 18 root files.
ICON_SIZES = (20, 29, 40, 58, 60, 76, 80, 87, 120, 152, 167, 180, 1024)
ICON_NAMES = tuple(f"AppIcon-{s}.png" for s in ICON_SIZES)
SPRITE_NAMES = ("mecha_edge_anchor.png", "mecha_radar_arc.png")
FINAL_EXTRA_FILES = ICON_NAMES + SPRITE_NAMES
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
DEFAULT_EXPECTED_MIN_OS = "26.0"


def decode_version(v: int) -> str:
    major = (v >> 16) & 0xFFFF
    minor = (v >> 8) & 0xFF
    patch = v & 0xFF
    return f"{major}.{minor}.{patch}" if patch else f"{major}.{minor}"


def version_tuple(s: str):
    return tuple(int(x) for x in str(s).strip().split("."))


def cstr(data: bytes, start: int) -> str:
    end = data.find(b"\x00", start)
    if end < 0:
        end = len(data)
    return data[start:end].decode("utf-8", "replace")


def parse_macho(data: bytes) -> dict:
    """Parse a thin 64-bit little-endian Mach-O image. Raises ValueError on malformed input."""
    if len(data) < 32:
        raise ValueError("file shorter than a mach_header_64")
    magic = data[:4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"):
        return {"fat": True, "magic": magic.hex()}
    magic_le = struct.unpack_from("<I", data, 0)[0]
    if magic_le != MH_MAGIC_64:
        raise ValueError(f"not a thin 64-bit little-endian Mach-O: magic=0x{magic_le:08x}")
    (_magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, _reserved) = struct.unpack_from(
        "<IIIIIIII", data, 0)
    out = {
        "fat": False, "magic": "0xfeedfacf", "cputype": cputype, "cpusubtype": cpusubtype,
        "filetype": filetype, "ncmds": ncmds, "sizeofcmds": sizeofcmds, "flags": flags,
        "build_versions": [], "version_min": [], "dylibs": [], "rpaths": [], "has_lc_main": False,
        "entry_offset": None, "stack_size": None, "load_commands": [],
    }
    off = 32
    end = 32 + sizeofcmds
    if end > len(data):
        raise ValueError("load commands extend past EOF")
    for _ in range(ncmds):
        if off + 8 > end:
            raise ValueError("truncated load command header")
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmdsize < 8 or off + cmdsize > end:
            raise ValueError(f"bad load command size {cmdsize} at {off}")
        out["load_commands"].append(cmd)
        if cmd == LC_BUILD_VERSION:
            platform, minos, sdk, ntools = struct.unpack_from("<IIII", data, off + 8)
            out["build_versions"].append({
                "platform": platform, "platform_name": {1: "macOS", 2: "iOS", 3: "tvOS", 4: "watchOS",
                                                         6: "MacCatalyst", 7: "iOSSimulator"}.get(platform, "?"),
                "minos": decode_version(minos), "sdk": decode_version(sdk), "ntools": ntools,
            })
        elif cmd == LC_VERSION_MIN_IPHONEOS:
            v, sdk = struct.unpack_from("<II", data, off + 8)
            out["version_min"].append({"kind": "iphoneos", "version": decode_version(v), "sdk": decode_version(sdk)})
        elif cmd in DYLIB_CMDS:
            nameoff = struct.unpack_from("<I", data, off + 8)[0]
            name = cstr(data, off + nameoff)
            out["dylibs"].append({"cmd": hex(cmd), "name": name})
        elif cmd == LC_RPATH:
            nameoff = struct.unpack_from("<I", data, off + 8)[0]
            out["rpaths"].append(cstr(data, off + nameoff))
        elif cmd == LC_MAIN:
            entryoff, stacksize = struct.unpack_from("<QQ", data, off + 8)
            out["has_lc_main"] = True
            out["entry_offset"] = entryoff
            out["stack_size"] = stacksize
        off += cmdsize
    return out


class Checks:
    def __init__(self):
        self.items = []

    def check(self, name, cond, detail=""):
        ok = bool(cond)
        self.items.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": str(detail)[:1500]})
        print(f"{'PASS' if ok else 'FAIL'} {name}" + (f" | {str(detail)[:600]}" if detail != "" else ""))
        return ok


def run(cmd):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as exc:  # not available / timed out
        return 127, f"(failed: {exc})"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", required=True)
    ap.add_argument("--json", required=True)
    ap.add_argument("--expected-min-os", default=DEFAULT_EXPECTED_MIN_OS)
    ap.add_argument("--expect-executable", default=None)
    ap.add_argument("--expect-guest-image-bytes", type=int, default=None)
    ap.add_argument("--expect-guest-image-sha256", default=None)
    ap.add_argument("--require-exact-files", action="store_true")
    args = ap.parse_args()

    app = Path(args.app).resolve()
    out_path = Path(args.json).resolve()
    c = Checks()
    details = {}

    if not c.check("app_dir_exists", app.is_dir(), str(app)):
        # keep the report shape even if the directory is missing
        out_path.write_text(json.dumps({"verdict": "FAIL", "checks_total": len(c.items),
                                        "checks_failed": len(c.items), "checks": c.items},
                                       indent=2) + "\n", encoding="utf-8")
        return 1

    files = sorted(str(p.relative_to(app)).replace("\\", "/") for p in app.rglob("*") if p.is_file())
    symlinks = [str(p.relative_to(app)) for p in app.rglob("*") if p.is_symlink()]
    details["files"] = [{"name": n, "bytes": (app / n).stat().st_size} for n in files]
    c.check("no_symlinks_in_bundle", not symlinks, symlinks)
    c.check("flat_bundle_no_Contents_dir", not (app / "Contents").exists(), "Contents/ absent")
    c.check("info_plist_present", (app / "Info.plist").is_file(), "Info.plist")

    info = {}
    try:
        info = plistlib.loads((app / "Info.plist").read_bytes())
    except Exception as exc:
        details["plist_error"] = repr(exc)
    c.check("info_plist_parses", isinstance(info, dict) and bool(info), sorted(info)[:5])
    exe_name = args.expect_executable or str(info.get("CFBundleExecutable", ""))
    details["bundle"] = {
        "executable": exe_name,
        "CFBundleIdentifier": info.get("CFBundleIdentifier"),
        "CFBundleName": info.get("CFBundleName"),
        "CFBundleDisplayName": info.get("CFBundleDisplayName"),
        "CFBundleShortVersionString": info.get("CFBundleShortVersionString"),
        "CFBundleVersion": info.get("CFBundleVersion"),
        "MinimumOSVersion": info.get("MinimumOSVersion"),
        "CFBundleSupportedPlatforms": info.get("CFBundleSupportedPlatforms"),
        "UIFileSharingEnabled": info.get("UIFileSharingEnabled"),
        "LSSupportsOpeningDocumentsInPlace": info.get("LSSupportsOpeningDocumentsInPlace"),
    }
    expected = {exe_name, "Info.plist", "guest_image.bin"} | set(FINAL_EXTRA_FILES)
    if args.require_exact_files:
        c.check("bundle_exact_files", set(files) == expected,
                f"expected {sorted(expected)} got {files}")
    missing_icons = [n for n in ICON_NAMES if n not in files]
    c.check("app_icon_files_present", not missing_icons, missing_icons)
    missing_sprites = [n for n in SPRITE_NAMES if n not in files]
    c.check("touch_sprite_files_present", not missing_sprites, missing_sprites)
    bad_png = [n for n in FINAL_EXTRA_FILES if n in files
               and (app / n).read_bytes()[:8] != PNG_MAGIC]
    c.check("icons_and_sprites_are_png", not bad_png, bad_png)

    exe = app / exe_name if exe_name else None
    c.check("executable_present", bool(exe and exe.is_file()), str(exe))
    macho = None
    if exe and exe.is_file():
        c.check("executable_bit_set", os.access(exe, os.X_OK), oct(exe.stat().st_mode & 0o777))
        data = exe.read_bytes()
        details["executable_bytes"] = len(data)
        details["executable_sha256"] = hashlib.sha256(data).hexdigest()
        (out_path.parent / "executable.sha256").write_text(
            f"{details['executable_sha256']}  {exe_name}\n", encoding="utf-8")
        try:
            macho = parse_macho(data)
        except Exception as exc:
            details["macho_error"] = repr(exc)
        if not c.check("macho_parsed", macho is not None, details.get("macho_error", "ok")):
            macho = None
        if macho is not None:
            details["macho"] = macho
            c.check("macho_thin_not_fat", not macho.get("fat"), macho.get("magic"))
            c.check("macho_arm64", macho.get("cputype") == CPU_TYPE_ARM64, hex(macho.get("cputype", 0)))
            c.check("macho_is_execute", macho.get("filetype") == MH_EXECUTE, macho.get("filetype"))
            c.check("macho_has_lc_main_entry", macho.get("has_lc_main"), macho.get("entry_offset"))
            bvs = macho.get("build_versions", [])
            bv = bvs[0] if bvs else None
            c.check("has_lc_build_version", bv is not None,
                    [b["platform_name"] for b in bvs] or macho.get("version_min"))
            if bv is not None:
                c.check("build_version_platform_is_ios_device", bv["platform"] == PLATFORM_IOS,
                        f"platform={bv['platform']} ({bv['platform_name']})")
                try:
                    min_ok = version_tuple(bv["minos"]) == version_tuple(args.expected_min_os)
                except Exception:
                    min_ok = False
                c.check("build_version_min_os_matches", min_ok, f"{bv['minos']} vs {args.expected_min_os}")
                details["build_version"] = bv
            dylibs = [d["name"] for d in macho.get("dylibs", [])]
            details["dylibs"] = dylibs
            c.check("links_only_system_dylibs",
                    bool(dylibs) and all(n.startswith("/usr/lib/") or n.startswith("/System/Library/Frameworks/") for n in dylibs),
                    dylibs)
            bad = [n for n in dylibs if any(p in n for p in FORBIDDEN_DYLIB_PARTS)]
            c.check("no_homebrew_cocoa_or_rpath_dylibs", not bad, bad or "none")
            c.check("no_lc_rpath", not macho.get("rpaths"), macho.get("rpaths") or "none")
            c.check("has_expected_frameworks",
                    any("Metal.framework" in n for n in dylibs) and any("UIKit.framework" in n for n in dylibs),
                    [n.rsplit("/", 1)[-1] for n in dylibs])
        # String hygiene (P1 acceptance point C).
        counts = {name: data.count(needle) for name, needle in HYGIENE_PATTERNS.items()}
        details["hygiene_counts"] = counts
        c.check("binary_hygiene_no_build_host_paths",
                counts["runner_users_path"] == 0 and counts["old_uroot_fallback"] == 0
                and counts["windows_drive_path"] == 0 and counts["homebrew_absolute_path"] == 0, counts)

    gimg = app / "guest_image.bin"
    c.check("guest_image_present", gimg.is_file(), "guest_image.bin")
    if gimg.is_file():
        gb = gimg.read_bytes()
        details["guest_image"] = {"bytes": len(gb), "sha256": hashlib.sha256(gb).hexdigest()}
        if args.expect_guest_image_bytes is not None:
            c.check("guest_image_bytes_match", len(gb) == args.expect_guest_image_bytes,
                    f"{len(gb)} vs {args.expect_guest_image_bytes}")
        if args.expect_guest_image_sha256 is not None:
            c.check("guest_image_sha256_match", details["guest_image"]["sha256"] == args.expect_guest_image_sha256.lower(),
                    details["guest_image"]["sha256"])

    # Human-readable tool evidence captured alongside this JSON (text only).
    tool_text = {}
    for label, cmd in [
        ("file", ["file", str(exe)] if exe else None),
        ("lipo_info", ["lipo", "-info", str(exe)] if exe else None),
        ("lipo_archs", ["lipo", "-archs", str(exe)] if exe else None),
        ("otool_L", ["otool", "-L", str(exe)] if exe else None),
        ("otool_l_build_version", ["otool", "-l", str(exe)] if exe else None),
        ("plutil_lint", ["plutil", "-lint", str(app / "Info.plist")]),
    ]:
        if cmd is None:
            continue
        code, text = run(cmd)
        tool_text[label] = text
        if label == "otool_l_build_version":
            # keep only the LC_BUILD_VERSION / LC_VERSION_MIN region to stay small
            lines = text.splitlines()
            keep, on = [], False
            for ln in lines:
                if "cmd LC_BUILD_VERSION" in ln:
                    on = True
                if on:
                    keep.append(ln)
                    if "ntools" in ln:
                        on = False
            text = "\n".join(keep)
        (out_path.parent / f"ios-{label}.txt").write_text(text, encoding="utf-8")
    if "lipo_archs" in tool_text:
        c.check("lipo_reports_arm64_only", tool_text["lipo_archs"].strip() == "arm64", tool_text["lipo_archs"].strip())
    if "plutil_lint" in tool_text:
        c.check("plutil_lint_ok", "OK" in tool_text["plutil_lint"], tool_text["plutil_lint"].strip()[:200])

    failed = [x for x in c.items if x["status"] != "PASS"]
    doc = {
        "schema": 1,
        "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "app": str(app),
        "verdict": "PASS" if c.items and not failed else "FAIL",
        "checks_total": len(c.items),
        "checks_failed": len(failed),
        "checks": c.items,
        "details": details,
    }
    out_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"IOS BUNDLE CHECK: {doc['verdict']} ({len(c.items) - len(failed)}/{len(c.items)} checks)")
    return 0 if doc["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
