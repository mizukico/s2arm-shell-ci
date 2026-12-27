#!/usr/bin/env python3
"""Public rNNN release identity and internal iOS build-number mapping.

Public release labels are r010, r011, ... . The same label is used everywhere the user
sees it: release tag, IPA filename, evidence filename, Info.plist
CFBundleShortVersionString, manifest and reports.

CFBundleVersion stays a separate, numeric, monotonic value required for upgrade installs:

    legacy date builds:  2026122702 / 2026122701 (already published/installed)
    rNNN internal build: 2100000000 + NNN   (r010 -> 2100000010, r011 -> 2100000011)

The 2,100,000,000 base is above every legacy date build used so far, keeps the value
below INT32_MAX (2,147,483,647), and is not date-shaped.  The rNNN range is 010..999.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass

RELEASE_PATTERN = r"r(?:0[1-9][0-9]|[1-9][0-9]{2})"
RELEASE_RE = re.compile(r"^" + RELEASE_PATTERN + r"$")
RELEASE_TAG_RE = re.compile(r"^ogmd-ios-(r(?:0[1-9][0-9]|[1-9][0-9]{2}))$")
LEGACY_TAG_RE = re.compile(r"^ogmd-(?:ios-i1|ios-final)-b([0-9]+)(?:-a[0-9]+)?$")

RELEASE_NUMBER_MIN = 10
RELEASE_NUMBER_MAX = 999
RELEASE_BUILD_BASE = 2100000000
INT32_MAX = 2147483647


@dataclass(frozen=True)
class ReleaseIdentity:
    release: str
    number: int
    build_number: int
    tag: str
    ipa_name: str
    evidence_prefix: str


def parse_release(label: str) -> ReleaseIdentity:
    """Validate rNNN and return all public/internal names derived from it."""
    if not isinstance(label, str) or not RELEASE_RE.fullmatch(label):
        raise ValueError(f"release must match {RELEASE_PATTERN}: {label!r}")
    number = int(label[1:])
    if not (RELEASE_NUMBER_MIN <= number <= RELEASE_NUMBER_MAX):
        raise ValueError(f"release number must be r010..r999: {label!r}")
    build = RELEASE_BUILD_BASE + number
    if build > INT32_MAX:
        raise ValueError(f"internal build exceeds INT32_MAX: {build}")
    return ReleaseIdentity(
        release=label,
        number=number,
        build_number=build,
        tag=f"ogmd-ios-{label}",
        ipa_name=f"OGMD-iOS-{label}.ipa",
        evidence_prefix=f"ogmd-ios-{label}-evidence",
    )


def build_number_for_tag(tag: str):
    """Map an OGMD iOS release tag to its internal CFBundleVersion.

    Handles both the new ogmd-ios-rNNN tags and legacy date build tags. Non-release
    tags (ogmd-input-*, p1 evidence, unrelated) return None.
    """
    m = RELEASE_TAG_RE.fullmatch(tag)
    if m:
        return parse_release(m.group(1)).build_number
    m = LEGACY_TAG_RE.fullmatch(tag)
    if m:
        return int(m.group(1))
    return None


def previous_build_from_tags(tags):
    """Highest internal build among existing private-release tags (0 if none)."""
    values = [build_number_for_tag(tag) for tag in tags]
    values = [v for v in values if v is not None]
    return max(values) if values else 0


def _env_lines(identity: ReleaseIdentity):
    return [
        f"OGMD_RELEASE={identity.release}",
        f"OGMD_INTERNAL_BUILD={identity.build_number}",
        f"OGMD_IOS_TAG={identity.tag}",
        f"OGMD_IPA_NAME={identity.ipa_name}",
        f"OGMD_EVIDENCE_PREFIX={identity.evidence_prefix}",
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=("env", "show"))
    ap.add_argument("--release", required=True)
    args = ap.parse_args()
    try:
        identity = parse_release(args.release)
    except ValueError as exc:
        ap.error(str(exc))
    if args.command == "env":
        print("\n".join(_env_lines(identity)))
    else:
        print(json.dumps(asdict(identity), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
