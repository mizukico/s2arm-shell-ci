#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standalone IPA audit for the MonsterTrain2 iOS unsigned-IPA CI (stdlib only).

Usage:
  python3 ios/scripts/audit_ipa.py <path-to-ipa> [--json out.json]
      [--expect-bundle-id ID] [--expect-version VER] [--expect-build N]
      [--expect-min-os VER]

Checks (PASS/FAIL; exit 0 only if every check passes):
  * IPA is a zip and contains Payload/<name>.app
  * main Mach-O binary and UnityFramework are arm64 (parsed from Mach-O headers,
    no Xcode/lipo needed); no non-arm64 Mach-O binaries
  * Info.plist: bundle id, short version, build, MinimumOSVersion, file-sharing
    keys, arm64+metal device capabilities, landscape orientations
  * unsigned: no _CodeSignature/ and no embedded.mobileprovision
  * Data/level0..51 (52 files), globalgamemanagers, IL2CPP global-metadata.dat
    (contains IOSPlatformServices and MT2BootLog strings)
  * no Windows-only PE DLLs / Steam/GDK/XInput/AWS files (Unity IL2CPP
    "*.dll-resources.dat" managed embedded-resource data is NOT a Windows dep),
    no x86_64 plugins
  * Data/Raw/aa: iOS Addressables catalog — 95 bundle ids all on iOS platform,
    no StandaloneWindows64, 13 DLC addresses (DLC_1 6 + DLC_2 7, expected names),
    95 bundle files, DLC address tail matches the bundle directory,
    settings.json m_buildTarget=iOS, no StandaloneWindows64 dir
"""
import argparse
import json
import os
import plistlib
import re
import struct
import sys
import zipfile

EXPECT_DLC1 = [
    "cardprefabs-railforged-00_assets_all.bundle",
    "cardprefabs-railforged-01_assets_all.bundle",
    "cardprefabs-railforged-02_assets_all.bundle",
    "cardprefabs-railforged-03_assets_all.bundle",
    "characterprefabs-railforged_assets_all.bundle",
    "dlc_1_assets_all.bundle",
]
EXPECT_DLC2 = [
    "cardprefabs-punished-00_assets_all.bundle",
    "cardprefabs-punished-01_assets_all.bundle",
    "cardprefabs-punished-02_assets_all.bundle",
    "cardprefabs-punished-03_assets_all.bundle",
    "cardprefabs-punished-04_assets_all.bundle",
    "characterprefabs-punished_assets_all.bundle",
    "dlc_2_assets_all.bundle",
]
WIN_DEPS = re.compile(
    r"(steam_api|facepunch\.steamworks|xinput|libhttpclient\.gdk|microsoft\.xbox|"
    r"xgameruntime|xblpcsandbox|awssdk|lib_burst_generated\.dll|steam_emu)", re.I)
ARM64_CPU = 0x0100000C
X86_64_CPU = 0x01000007


def macho_info(head):
    """Return {'arm64': bool, 'archs': [...]} for a Mach-O header (thin/fat), else None."""
    if len(head) < 32:
        return None
    magic = head[:4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
        be = magic == b"\xca\xfe\xba\xbe"
        nfat = int.from_bytes(head[4:8], "big" if be else "little")
        if nfat > 16:
            return None
        archs = []
        off = 8
        for _ in range(nfat):
            if off + 4 > len(head):
                break
            cpu = int.from_bytes(head[off:off + 4], "big" if be else "little")
            archs.append(cpu)
            off += 20
        return {"fat": True, "archs": archs, "arm64": ARM64_CPU in archs,
                "non_arm64": [a for a in archs if a != ARM64_CPU]}
    if magic == b"\xcf\xfa\xed\xfe":  # MH_MAGIC_64 (little endian)
        cpu = struct.unpack("<I", head[4:8])[0]
        return {"fat": False, "archs": [cpu], "arm64": cpu == ARM64_CPU,
                "non_arm64": [cpu] if cpu != ARM64_CPU else []}
    if magic == b"\xce\xfa\xed\xfe":  # MH_MAGIC (32-bit)
        cpu = struct.unpack("<I", head[4:8])[0]
        return {"fat": False, "archs": [cpu], "arm64": False, "non_arm64": [cpu]}
    return None


def main():
    ap = argparse.ArgumentParser(description="Audit a MonsterTrain2 iOS IPA (stdlib only).")
    ap.add_argument("ipa")
    ap.add_argument("--json", default="ipa-audit.json", help="output JSON path (default: ipa-audit.json)")
    ap.add_argument("--expect-bundle-id", default="com.Shiny-Shoe.MonsterTrain2")
    ap.add_argument("--expect-version", default="2.3.1")
    ap.add_argument("--expect-build", default="11")
    ap.add_argument("--expect-min-os", default="17.0")
    a = ap.parse_args()

    results = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": str(detail)[:600]})
        print("%s %s%s" % ("PASS" if ok else "FAIL", name, (" | " + str(detail)[:500]) if detail != "" else ""))
        return ok

    print("== IPA audit ==")
    print("ipa:", a.ipa)
    print("expect: bundle_id=%s version=%s build=%s minimum_os=%s" % (
        a.expect_bundle_id, a.expect_version, a.expect_build, a.expect_min_os))
    if not check("ipa_exists", os.path.isfile(a.ipa), a.ipa):
        return finish(results, a, {})
    check("ipa_is_zip", zipfile.is_zipfile(a.ipa), os.path.getsize(a.ipa))
    if not zipfile.is_zipfile(a.ipa):
        return finish(results, a, {})
    zf = zipfile.ZipFile(a.ipa)
    names = zf.namelist()
    print("members:", len(names))

    app_root = None
    for n in names:
        m = re.match(r"Payload/([^/]+\.app)/", n)
        if m:
            app_root = "Payload/" + m.group(1)
            break
    check("payload_app_root", app_root is not None, app_root or "")

    def read_member(name, limit=None):
        with zf.open(name) as f:
            return f.read(limit) if limit else f.read()

    # ---- Info.plist ----
    plist_path = (app_root + "/Info.plist") if app_root else None
    info = {}
    if plist_path and plist_path in names:
        try:
            info = plistlib.loads(read_member(plist_path))
        except Exception as e:  # noqa
            print("INFO plist parse error:", e)
    check("info_plist", bool(info), plist_path or "")
    if info:
        check("bundle_id_expected", info.get("CFBundleIdentifier") == a.expect_bundle_id, info.get("CFBundleIdentifier"))
        check("short_version_expected", str(info.get("CFBundleShortVersionString")) == a.expect_version,
              info.get("CFBundleShortVersionString"))
        check("build_version_expected", str(info.get("CFBundleVersion")) == str(a.expect_build),
              info.get("CFBundleVersion"))
        check("minimum_os_expected", str(info.get("MinimumOSVersion")) == a.expect_min_os, info.get("MinimumOSVersion"))
        check("UIFileSharingEnabled_true", info.get("UIFileSharingEnabled") is True, info.get("UIFileSharingEnabled"))
        check("LSSupportsOpeningDocumentsInPlace_true", info.get("LSSupportsOpeningDocumentsInPlace") is True,
              info.get("LSSupportsOpeningDocumentsInPlace"))
        caps = info.get("UIRequiredDeviceCapabilities") or []
        check("required_caps_arm64_metal", ("arm64" in caps) and ("metal" in caps), caps)
        ori = info.get("UISupportedInterfaceOrientations") or []
        check("landscape_orientations",
              "UIInterfaceOrientationLandscapeLeft" in ori and "UIInterfaceOrientationLandscapeRight" in ori, ori)

    # ---- unsigned ----
    check("unsigned_no_CodeSignature", not any("_CodeSignature/" in n for n in names))
    check("unsigned_no_mobileprovision", not any(n.endswith("embedded.mobileprovision") for n in names))

    # ---- Mach-O ----
    exe = info.get("CFBundleExecutable", "") if info else ""
    main_bin = None
    if app_root:
        if exe and "$" not in exe and (app_root + "/" + exe) in names:
            main_bin = app_root + "/" + exe
        else:
            # unresolved ${EXECUTABLE_NAME}: locate first Mach-O directly inside the .app
            prefix = app_root + "/"
            for n in names:
                if not n.startswith(prefix):
                    continue
                rest = n[len(prefix):]
                if "/" in rest or not rest:
                    continue
                try:
                    head = read_member(n, 4096)
                except Exception:  # noqa
                    continue
                if len(head) >= 4 and head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
                    main_bin = n
                    break
    if check("main_binary_present", main_bin is not None, main_bin or ""):
        mi = macho_info(read_member(main_bin, 4096))
        check("main_binary_arm64", bool(mi) and mi.get("arm64"), mi)
    uf = (app_root + "/Frameworks/UnityFramework.framework/UnityFramework") if app_root else ""
    if check("unityframework_present", bool(uf) and uf in names, uf):
        ui = macho_info(read_member(uf, 4096))
        check("unityframework_arm64", bool(ui) and ui.get("arm64"), ui)

    # Any other Mach-O binaries with non-arm64 slices?
    bad_arch = []
    machos = 0
    for n in names:
        if n.endswith("/"):
            continue
        if not re.search(r"(\.dylib|/Frameworks/[^/]+\.framework/[^/]+|\.app/[^/]+)$", n):
            continue
        try:
            head = read_member(n, 4096)
        except Exception:  # noqa
            continue
        if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
            machos += 1
            mi = macho_info(head)
            if mi and not mi.get("arm64"):
                bad_arch.append((n, mi.get("archs")))
    check("no_non_arm64_macho", not bad_arch, bad_arch if bad_arch else "macho_scanned=%d" % machos)

    # ---- no Windows-only deps ----
    # Unity IL2CPP emits managed embedded resources as "<Assembly>.dll-resources.dat"
    # (e.g. Data/Managed/Resources/AWSSDK.Core.dll-resources.dat = Core.endpoints.json
    # data, header 1F 00 00 00). That is platform-neutral managed resource data, not a
    # Windows-only native DLL/PE dependency; only real dependency files count here.
    win_hits = [n for n in names
                if WIN_DEPS.search(n) and not n.lower().endswith(".dll-resources.dat")]
    check("no_windows_steam_gdk_xinput_aws_files", not win_hits, win_hits[:10])
    pe_dlls = []
    for n in names:
        if n.lower().endswith(".dll"):
            try:
                if read_member(n, 2) == b"MZ":
                    pe_dlls.append(n)
            except Exception:  # noqa
                pass
    check("no_windows_PE_dlls", not pe_dlls, pe_dlls[:10])
    check("no_Data_Managed_Assembly_CSharp_dll",
          not any(n.lower().endswith("data/managed/assembly-csharp.dll") for n in names))
    check("no_MonoBleedingEdge", not any("monobleedingedge" in n.lower() for n in names))
    check("no_x86_64_plugins", not any("/x86_64/" in n for n in names))

    # ---- content structure ----
    levels = set()
    for n in names:
        m = re.search(r"/Data/level(\d+)$", n)
        if m:
            levels.add(int(m.group(1)))
    check("level0_to_51_present", levels >= set(range(52)),
          "found=%d missing=%s" % (len(levels), sorted(set(range(52)) - levels)[:10]))
    check("globalgamemanagers_present", any(n.endswith("/Data/globalgamemanagers") for n in names))
    meta = None
    for n in names:
        if n.endswith("/Data/Managed/Metadata/global-metadata.dat"):
            meta = n
            break
    check("il2cpp_global_metadata", meta is not None, meta or "")
    if meta:
        found = {b"IOSPlatformServices": 0, b"MT2BootLog": 0}
        overlap = b""
        with zf.open(meta) as f:
            while True:
                b = f.read(1 << 24)
                if not b:
                    break
                buf = overlap + b
                for k in found:
                    found[k] += buf.count(k)
                overlap = buf[-64:]
        check("metadata_has_IOSPlatformServices", found[b"IOSPlatformServices"] > 0, "count=%d" % found[b"IOSPlatformServices"])
        check("metadata_has_MT2BootLog", found[b"MT2BootLog"] > 0, "count=%d" % found[b"MT2BootLog"])

    # ---- Addressables iOS ----
    aamembers = [n for n in names if "/Data/Raw/aa/" in n or "/Data/StreamingAssets/aa/" in n]
    check("addressables_aa_present", bool(aamembers), "aa members=%d" % len(aamembers))
    check("no_standalonewindows64_in_aa",
          not any("/Data/Raw/aa/StandaloneWindows64/" in n or "/Data/StreamingAssets/aa/StandaloneWindows64/" in n
                  for n in names))
    check("aa_ios_platform_dir_present", any("/aa/iOS/" in n for n in aamembers),
          "aa/iOS members=%d" % sum(1 for n in aamembers if "/aa/iOS/" in n))
    cat_members = [n for n in names
                   if ("/Data/Raw/aa/" in n or "/Data/StreamingAssets/aa/" in n)
                   and re.search(r"/(catalog[^/]*\.(json|bin)|catalog\.hash)$", n)]
    settings_members = [n for n in names
                        if ("/Data/Raw/aa/" in n or "/Data/StreamingAssets/aa/" in n) and n.endswith("/settings.json")]
    build_target = None
    if settings_members:
        try:
            build_target = json.loads(read_member(settings_members[0]).decode("utf-8", "replace")).get("m_buildTarget")
        except Exception:  # noqa
            build_target = None
    check("aa_settings_build_target_ios", build_target == "iOS", build_target)

    ids = []
    for n in cat_members:
        try:
            data = read_member(n)
        except Exception:  # noqa
            continue
        if n.endswith(".json") or n.endswith(".bin"):
            try:
                obj = json.loads(data.decode("utf-8"))
                ids += obj.get("m_InternalIds") or []
            except Exception:  # noqa
                ids += [m.group(0).decode("utf-8", "replace") for m in re.finditer(rb"[A-Za-z0-9_.{}/\\-]+\.bundle", data)]
    check("catalog_parsed", bool(ids), "catalog candidates=%s ids=%d" % ([os.path.basename(n) for n in cat_members][:4], len(ids)))
    dlc_ids = [x for x in ids if x.startswith("DlcLoadPath/")]
    dlc1 = sorted({os.path.basename(x.replace("\\", "/")) for x in dlc_ids if "/DLC_1/" in x})
    dlc2 = sorted({os.path.basename(x.replace("\\", "/")) for x in dlc_ids if "/DLC_2/" in x})
    check("catalog_13_dlc_addresses", len(dlc_ids) == 13, len(dlc_ids))
    check("catalog_dlc1_6_addresses", dlc1 == sorted(EXPECT_DLC1), dlc1)
    check("catalog_dlc2_7_addresses", dlc2 == sorted(EXPECT_DLC2), dlc2)
    bundle_ids = [x for x in ids if x.endswith(".bundle")]
    bundle_basenames = {os.path.basename(x.replace("\\", "/")) for x in bundle_ids}
    check("catalog_95_bundle_ids", len(bundle_basenames) == 95, "bundle_ids=%d unique=%d" % (len(bundle_ids), len(bundle_basenames)))
    check("catalog_bundle_ids_platform_ios",
          bool(bundle_ids) and all(("iOS" in x and "StandaloneWindows" not in x) for x in bundle_ids),
          "ios=%d win=%d total=%d" % (sum(1 for x in bundle_ids if "iOS" in x),
                                      sum(1 for x in bundle_ids if "StandaloneWindows" in x), len(bundle_ids)))

    # bundle files actually present
    ipa_bundle_members = [n for n in names if n.endswith(".bundle") and ("/Data/Raw/aa/" in n or "/Data/StreamingAssets/aa/" in n)]
    ipa_bundle_names = {os.path.basename(n) for n in ipa_bundle_members}
    check("bundle_files_95", len(ipa_bundle_names) == 95, len(ipa_bundle_names))
    check("ipa_has_all_DLC_1_bundles", all(b in ipa_bundle_names for b in EXPECT_DLC1),
          [b for b in EXPECT_DLC1 if b not in ipa_bundle_names])
    check("ipa_has_all_DLC_2_bundles", all(b in ipa_bundle_names for b in EXPECT_DLC2),
          [b for b in EXPECT_DLC2 if b not in ipa_bundle_names])
    missing_basenames = [b for b in bundle_basenames if b not in ipa_bundle_names]
    check("catalog_bundles_all_found_by_basename", not missing_basenames,
          "missing=%d %s" % (len(missing_basenames), missing_basenames[:15]))
    # DLC address tail matches real directory under aa
    tail_bad = []
    for x in dlc_ids:
        parts = [p for p in x.replace("\\", "/").split("/") if p]
        try:
            k = next(idx for idx, s in enumerate(parts) if s.startswith("DLC_"))
        except StopIteration:
            tail_bad.append(x)
            continue
        tail = "/".join(parts[k:])
        if not any(n.replace("\\", "/").endswith("/aa/" + tail) or n.replace("\\", "/").endswith("/" + tail)
                   for n in ipa_bundle_members):
            tail_bad.append(x)
    check("dlc_address_tail_matches_ipa_dir", not tail_bad, "bad=%d %s" % (len(tail_bad), tail_bad[:5]))

    return finish(results, a, {"info": {k: (v if isinstance(v, (str, int, float, bool, list, dict)) or v is None else str(v))
                                        for k, v in info.items()}})


def finish(results, args, extra):
    fails = [r for r in results if r["status"] == "FAIL"]
    summary = {"total": len(results), "pass": len(results) - len(fails), "fail": len(fails), "result": "PASS" if not fails else "FAIL"}
    print("== SUMMARY ==")
    print("total=%d pass=%d fail=%d result=%s" % (summary["total"], summary["pass"], summary["fail"], summary["result"]))
    if fails:
        print("FAILED:", ", ".join(r["name"] for r in fails))
    out = {"ipa": args.ipa, "expect": {"bundle_id": args.expect_bundle_id, "version": args.expect_version,
                                        "build": args.expect_build, "minimum_os": args.expect_min_os},
           "summary": summary, "results": results}
    out.update(extra or {})
    try:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
        print("JSON:", args.json)
    except Exception as e:  # noqa
        print("WARN: cannot write JSON:", e)
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
