#!/usr/bin/env python3
"""Unit tests for the rNNN public release -> internal build mapping (stdlib only)."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

import release_versioning as rv

HERE = Path(__file__).resolve().parent

# Real private release tags observed before r010 existed (2026-12-27).
ACTUAL_HISTORY_TAGS = [
    "ogmd-ios-final-b2026122702",
    "ogmd-ios-final-b2026122701",
    "ogmd-ios-final-b2026122607",
    "ogmd-ios-final-b2026122606",
    "ogmd-ios-final-b2026122605",
    "ogmd-ios-final-b2026122604",
    "ogmd-ios-final-b2026122603",
    "ogmd-ios-final-b2026122602",
    "ogmd-ios-i1-b2026122601-a4",
    "ogmd-p1-private-51846175363-1",
    "ogmd-p1-private-51842358950-1",
    "ogmd-input-20261226",
]


class ReleaseVersioningTests(unittest.TestCase):
    def test_r010_identity(self):
        ident = rv.parse_release("r010")
        self.assertEqual(ident.release, "r010")
        self.assertEqual(ident.number, 10)
        self.assertEqual(ident.build_number, 2100000010)
        self.assertEqual(ident.tag, "ogmd-ios-r010")
        self.assertEqual(ident.ipa_name, "OGMD-iOS-r010.ipa")
        self.assertEqual(ident.evidence_prefix, "ogmd-ios-r010-evidence")

    def test_sequence_is_monotonic_numeric_and_below_int32_max(self):
        values = [rv.parse_release(f"r{n:03d}").build_number for n in range(10, 1000)]
        self.assertEqual(values, sorted(set(values)))
        self.assertEqual(values[0], 2100000010)
        self.assertEqual(values[1], 2100000011)
        self.assertEqual(values[-1], 2100000999)
        self.assertTrue(all(v > 2026122702 for v in values))
        self.assertTrue(all(v <= rv.INT32_MAX for v in values))
        self.assertEqual(rv.parse_release("r011").tag, "ogmd-ios-r011")
        self.assertEqual(rv.parse_release("r011").ipa_name, "OGMD-iOS-r011.ipa")

    def test_invalid_release_labels_rejected(self):
        for bad in ("r009", "r000", "r10", "r0100", "R010", "r010x", "r010.0",
                    "2026122702", "r-010", "", None, 10):
            with self.subTest(label=bad):
                with self.assertRaises(ValueError):
                    rv.parse_release(bad)

    def test_previous_build_from_real_history_tags(self):
        self.assertEqual(rv.previous_build_from_tags(ACTUAL_HISTORY_TAGS), 2026122702)
        self.assertIsNone(rv.build_number_for_tag("ogmd-input-20261226"))
        self.assertIsNone(rv.build_number_for_tag("ogmd-p1-private-51846175363-1"))

    def test_previous_build_includes_new_rnnn_releases(self):
        self.assertEqual(rv.build_number_for_tag("ogmd-ios-r010"), 2100000010)
        self.assertEqual(rv.build_number_for_tag("ogmd-ios-r011"), 2100000011)
        tags = ACTUAL_HISTORY_TAGS + ["ogmd-ios-r010", "ogmd-ios-r011"]
        self.assertEqual(rv.previous_build_from_tags(tags), 2100000011)
        # With r010 already present, the next r011 passes the workflow's strict ">" rule,
        # while a retry of r010 (equal) is refused by that rule and by the tag-exists check.
        self.assertGreater(rv.parse_release("r011").build_number,
                           rv.previous_build_from_tags(ACTUAL_HISTORY_TAGS + ["ogmd-ios-r010"]))

    def test_unknown_and_draft_style_tags_yield_zero_when_no_releases(self):
        self.assertEqual(rv.previous_build_from_tags([]), 0)
        self.assertEqual(rv.previous_build_from_tags(
            ["ogmd-input-20261226", "ogmd-p1-private-1-1", "something-else"]), 0)

    def test_env_cli_emits_exact_workflow_variables(self):
        p = subprocess.run([sys.executable, str(HERE / "release_versioning.py"), "env",
                            "--release", "r010"], capture_output=True, text=True, check=True)
        self.assertEqual(p.stdout.splitlines(), [
            "OGMD_RELEASE=r010",
            "OGMD_INTERNAL_BUILD=2100000010",
            "OGMD_IOS_TAG=ogmd-ios-r010",
            "OGMD_IPA_NAME=OGMD-iOS-r010.ipa",
            "OGMD_EVIDENCE_PREFIX=ogmd-ios-r010-evidence",
        ])
        p2 = subprocess.run([sys.executable, str(HERE / "release_versioning.py"), "show",
                             "--release", "r011"], capture_output=True, text=True, check=True)
        d = json.loads(p2.stdout)
        self.assertEqual(d["tag"], "ogmd-ios-r011")
        self.assertEqual(d["build_number"], 2100000011)
        bad = subprocess.run([sys.executable, str(HERE / "release_versioning.py"), "env",
                              "--release", "r9"], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
