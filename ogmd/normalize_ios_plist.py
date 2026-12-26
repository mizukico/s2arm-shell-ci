#!/usr/bin/env python3
"""Set the CI build identity (CFBundleShortVersionString / CFBundleVersion) in the generated
Info.plist of the flat iOS .app.

The CLI derives both values from the game SFO (APP_VER "01.01"), which is neither the port's
release version nor the monotonic integer build number the release gate requires. The bundle
is unsigned at this point, so rewriting the plist needs no re-signature.

usage: normalize_ios_plist.py <Info.plist> [--version V] [--build N] [--bundle-id ID]
                              [--display-name NAME] [--log FILE]

--display-name sets CFBundleDisplayName and CFBundleName (the final build has no -app-dir app0,
so the CLI's SFO-derived title is not available; the caller passes the SFO TITLE captured in I1).
Icon keys (CFBundleIcons / CFBundleIcons~ipad / CFBundleIconFiles) survive the whole-dict rewrite.
"""

from __future__ import annotations

import argparse
import plistlib
import sys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("plist")
    ap.add_argument("--version", default=None)
    ap.add_argument("--build", default=None)
    ap.add_argument("--bundle-id", default=None)
    ap.add_argument("--display-name", default=None)
    ap.add_argument("--log", default=None)
    args = ap.parse_args()

    keys = ("CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion", "MinimumOSVersion",
            "CFBundleExecutable", "CFBundleName", "CFBundleDisplayName")
    with open(args.plist, "rb") as f:
        info = plistlib.load(f)
    before = {k: info.get(k) for k in keys}
    lines = ["before: " + " ".join(f"{k}={before[k]!r}" for k in keys)]
    changed = []
    if args.version is not None:
        if str(info.get("CFBundleShortVersionString")) != args.version:
            changed.append("CFBundleShortVersionString")
        info["CFBundleShortVersionString"] = args.version
    if args.build is not None:
        if not str(args.build).isdigit():
            raise SystemExit(f"build must be an integer, got {args.build!r}")
        if str(info.get("CFBundleVersion")) != args.build:
            changed.append("CFBundleVersion")
        info["CFBundleVersion"] = args.build
    if args.bundle_id is not None:
        if info.get("CFBundleIdentifier") != args.bundle_id:
            changed.append("CFBundleIdentifier")
        info["CFBundleIdentifier"] = args.bundle_id
    if args.display_name is not None:
        if info.get("CFBundleDisplayName") != args.display_name:
            changed.append("CFBundleDisplayName")
        if info.get("CFBundleName") != args.display_name:
            changed.append("CFBundleName")
        info["CFBundleDisplayName"] = args.display_name
        info["CFBundleName"] = args.display_name
    with open(args.plist, "wb") as f:
        plistlib.dump(info, f, fmt=plistlib.FMT_XML, sort_keys=True)
    after = {k: info.get(k) for k in keys}
    lines.append("after:  " + " ".join(f"{k}={after[k]!r}" for k in keys))
    lines.append("changed: " + (", ".join(changed) if changed else "(none)"))
    text = "\n".join(lines) + "\n"
    if args.log:
        with open(args.log, "w", encoding="utf-8") as f:
            f.write(text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
