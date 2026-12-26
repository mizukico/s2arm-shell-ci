#!/usr/bin/env python3
"""Assert the shape of the `-target ios` build plan (build.ninja) and generated main.c.

usage: check_ios_build_plan.py --build-ninja build.ninja --main-c main.c --json out.json
       [--expect-total 703] [--expect-c 425] [--expect-s 250] [--expect-m 9] [--expect-mm 13]
       [--expect-cpp 6] [--expect-ios-platform-m 7] [--expect-ios-platform-edges 19]

Final integration build (source 3ccad04): 703 compile units = 425 .c + 250 .s + 9 .m + 13 .mm +
6 .cpp. 703 compile steps + 1 LINK = 704 ninja steps (the workflow's --expect-compile-total 704).
platform/ios has 19 compile edges (7 .m + 12 C/ObjC++ incl. ps4_ios_gamedata_unpack.c and touch).
The 12 AppKit/macOS-only .m files listed in EXCLUDED_IOS_M are not compiled for iOS; the Android
fork's event queue ps4_equeue_android.c stays excluded for every Mach-O target (the kqueue
ps4_equeue.c is used instead).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

EXCLUDED_IOS_M = [
    "modules/libSceErrorDialog/ps4_error_dialog_ui.m",
    "modules/libSceGameCustomDataDialog/ps4_game_custom_data_dialog_ui.m",
    "modules/libSceIme/ps4_ime_ui.m",
    "modules/libSceImeDialog/ps4_ime_dialog_ui.m",
    "modules/libSceInvitationDialog/ps4_invitation_dialog_ui.m",
    "modules/libSceMsgDialog/ps4_msg_dialog_ui.m",
    "modules/libSceNpCommerce/ps4_np_commerce_ui.m",
    "modules/libSceNpProfileDialog/ps4_np_profile_dialog_ui.m",
    "modules/libScePad/ps4_pad.m",
    "modules/libScePad/ps4_keyboard.m",
    "modules/libSceSaveDataDialog/ps4_savedata_dialog.m",
    "modules/libSceSystemService/ps4_settings.m",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-ninja", required=True)
    ap.add_argument("--main-c", required=True)
    ap.add_argument("--json", required=True)
    ap.add_argument("--expect-total", type=int, default=703)
    ap.add_argument("--expect-c", type=int, default=425)
    ap.add_argument("--expect-s", type=int, default=250)
    ap.add_argument("--expect-m", type=int, default=9)
    ap.add_argument("--expect-mm", type=int, default=13)
    ap.add_argument("--expect-cpp", type=int, default=6)
    ap.add_argument("--expect-ios-platform-m", type=int, default=7)
    ap.add_argument("--expect-ios-platform-edges", type=int, default=19)
    ap.add_argument("--expect-triple", default="arm64-apple-ios27.0")
    args = ap.parse_args()

    rules = {"compile_c": [], "compile_s": [], "compile_m": [], "compile_mm": [], "compile_cpp": [], "link_bin": []}
    raw = {}
    for line in Path(args.build_ninja).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("build "):
            m = re.match(r"^build (.+?): (\S+)(?: (.*))?$", line)
            if not m:
                continue
            out, rule, rest = m.group(1), m.group(2), (m.group(3) or "").strip()
            inputs = rest.split("|", 1)[0].split()
            raw.setdefault(rule, []).append({"out": out, "inputs": inputs})
            if rule in rules:
                rules[rule].append(inputs[0] if inputs else "")
        if line.startswith("cflags = "):
            raw["cflags"] = line[len("cflags = "):]
        if line.startswith("ldflags = "):
            raw["ldflags"] = line[len("ldflags = "):]

    cflags = raw.get("cflags", "")
    ldflags = raw.get("ldflags", "")
    items = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        items.append({"name": name, "status": "PASS" if ok else "FAIL", "detail": str(detail)[:800]})
        print(f"{'PASS' if ok else 'FAIL'} {name} | {str(detail)[:300]}")
        return ok

    total = sum(len(rules[k]) for k in ("compile_c", "compile_s", "compile_m", "compile_mm", "compile_cpp"))
    check("compile_edges_total", total == args.expect_total, total)
    for key, expect in (("compile_c", args.expect_c), ("compile_s", args.expect_s), ("compile_m", args.expect_m),
                        ("compile_mm", args.expect_mm), ("compile_cpp", args.expect_cpp)):
        check(f"compile_edges_{key}", len(rules[key]) == expect, len(rules[key]))
    check("single_link_edge", len(rules["link_bin"]) == 1, len(rules["link_bin"]))
    link_outs = [x["out"] for x in raw.get("link_bin", [])]
    check("link_target_is_ps4_app", link_outs == ["ps4_app"], link_outs)

    ios_platform = [p for p in rules["compile_m"] if "platform/ios/" in p.replace("\\", "/")]
    check("ios_platform_compile_m_edges", len(ios_platform) == args.expect_ios_platform_m,
          [p.rsplit("/", 1)[-1] for p in ios_platform])
    ios_platform_all = [p for k in ("compile_c", "compile_s", "compile_m", "compile_mm", "compile_cpp")
                        for p in rules[k] if "platform/ios/" in p.replace("\\", "/")]
    check("ios_platform_all_compile_edges", len(ios_platform_all) == args.expect_ios_platform_edges,
          len(ios_platform_all))
    excluded_present = []
    for p in rules["compile_m"]:
        p = p.replace("\\", "/")
        for ex in EXCLUDED_IOS_M:
            if p.endswith(ex):
                excluded_present.append(p)
    check("excluded_appkit_sources_absent", not excluded_present, excluded_present)

    equeue_paths = [p.replace("\\", "/") for p in rules["compile_c"]]
    kqueue_units = [p for p in equeue_paths if p.endswith("kernel/equeue/ps4_equeue.c")]
    android_units = [p for p in equeue_paths if p.endswith("kernel/equeue/ps4_equeue_android.c")]
    check("ios_uses_kqueue_equeue_not_android", len(kqueue_units) == 1 and not android_units,
          {"ps4_equeue.c": len(kqueue_units), "ps4_equeue_android.c": len(android_units)})

    check("cflags_target_triple_ios", f"-target {args.expect_triple}" in cflags,
          cflags[cflags.find("-target"):cflags.find("-target") + 80])
    check("ldflags_target_triple_ios", f"-target {args.expect_triple}" in ldflags,
          ldflags[:160])
    check("ldflags_has_iphoneos_sysroot", "-isysroot" in ldflags, "-isysroot" in ldflags)
    check("ldflags_has_uikit", "-framework UIKit" in ldflags, "-framework UIKit" in ldflags)
    check("ldflags_has_metal_and_avfoundation",
          "-framework Metal " in ldflags and "-framework AVFoundation" in ldflags, "")
    check("ldflags_no_cocoa", "Cocoa" not in ldflags, "Cocoa" in ldflags)
    check("ldflags_no_homebrew_include", "/opt/homebrew" not in ldflags and "/opt/homebrew" not in cflags, "")

    main_c = Path(args.main_c).read_text(encoding="utf-8", errors="replace")
    check("main_c_has_no_macos_main", "int main(" not in main_c, main_c.count("int main("))
    check("main_c_has_ios_boot_entry", "ps4_ios_boot_guest" in main_c, main_c.count("ps4_ios_boot_guest"))
    check("main_c_has_no_windows_path", "F:\\" not in main_c, main_c.count("F:\\"))
    check("main_c_has_no_ps4_host_run_main_loop_call", "ps4_host_run_main_loop()" not in main_c,
          main_c.count("ps4_host_run_main_loop()"))

    doc = {
        "schema": 1,
        "checks_total": len(items),
        "checks_failed": sum(1 for x in items if x["status"] != "PASS"),
        "verdict": "PASS" if all(x["status"] == "PASS" for x in items) else "FAIL",
        "totals": {"total": total, **{k: len(v) for k, v in rules.items()}},
        "ios_platform_sources": ios_platform,
        "checks": items,
    }
    Path(args.json).write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"BUILD PLAN CHECK: {doc['verdict']} ({len(items) - doc['checks_failed']}/{len(items)})")
    return 0 if doc["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
