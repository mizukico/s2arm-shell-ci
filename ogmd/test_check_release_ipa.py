#!/usr/bin/env python3
"""Synthetic-fixture self-test for check_release_ipa.py (stdlib only)."""

from __future__ import annotations

import hashlib
import json
import plistlib
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE = HERE / "check_release_ipa.py"
APP = "Payload/OGMD.app"
ARM64 = 0x0100000C
X86_64 = 0x01000007
ICON_SIZES = (20, 29, 40, 58, 60, 76, 80, 87, 120, 152, 167, 180, 1024)
ICON_NAMES = [f"AppIcon-{s}.png" for s in ICON_SIZES]
SPRITE_NAMES = ["mecha_edge_anchor.png", "mecha_radar_arc.png"]
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


FINAL_MARKERS = (b"[ios-probe] boot pre-main", b"stage=early_handlers_installed", b"OGMD_IOS_BOOT_FAULT",
                 b"[ios-touch] scene %d -> %d", b"reloadSavePickerIfNeeded", b"FrameSampler",
                 b"OGMDTouchOverlayView", b"OGMDGamepadBridge", b"gamedata_unpack_begin",
                 b"[ios-diag]", b"gnm_capture_next.flag")


def thin(cpu: int) -> bytes:
    head = b"\xcf\xfa\xed\xfe" + struct.pack("<I", cpu)
    blob = b"".join(FINAL_MARKERS)
    return head + blob + b"\x00" * (4096 - len(head) - len(blob))


def fat(cpus) -> bytes:
    out = bytearray(b"\xca\xfe\xba\xbe" + struct.pack(">I", len(cpus)))
    off = 4096
    for cpu in cpus:
        out += struct.pack(">IIIII", cpu, 0, off, 4096, 0)
        off += 4096
    out += b"\x00" * (4096 - len(out))
    return bytes(out)


def base_info(**overrides):
    info = {
        "CFBundleIdentifier": "dev.example.ogmd",
        "CFBundleExecutable": "Ogmd",
        "CFBundleName": "OGMD",
        "CFBundleDisplayName": "OGMD",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "101",
        "MinimumOSVersion": "15.0",
        "LSRequiresIPhoneOS": True,
        "UIRequiredDeviceCapabilities": ["arm64"],
        "UIDeviceFamily": [1],
        "UISupportedInterfaceOrientations": [
            "UIInterfaceOrientationLandscapeLeft",
            "UIInterfaceOrientationLandscapeRight",
        ],
        "UIFileSharingEnabled": True,
        "LSSupportsOpeningDocumentsInPlace": True,
        # final: loose PNG icons (no asset catalog -> no CFBundleIconName)
        "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": list(ICON_NAMES)}},
        "CFBundleIcons~ipad": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": list(ICON_NAMES)}},
        "CFBundleIconFiles": list(ICON_NAMES),
        "UILaunchScreen": {},
        "UIApplicationSceneManifest": {"UISceneConfigurations": {
            "UIWindowSceneSessionRoleApplication": [{"UISceneDelegateClassName": "PS4IOSSceneDelegate"}]}},
    }
    info.update(overrides)
    return info


class GateTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ogmd-ipa-gate-")
        self.root = Path(self.tmp.name)
        self.counter = 0

    def tearDown(self):
        self.tmp.cleanup()

    def make_ipa(self, info=None, files=None, main=None, executable=None):
        self.counter += 1
        ipa = self.root / f"case-{self.counter}.ipa"
        if info is None:
            info = base_info()
        exe = executable or info.get("CFBundleExecutable", "Ogmd")
        members = {
            f"{APP}/Info.plist": plistlib.dumps(info),
            f"{APP}/{exe}": main if main is not None else thin(ARM64),
        }
        for name in ICON_NAMES + SPRITE_NAMES:
            members[f"{APP}/{name}"] = FAKE_PNG
        for name, data in (files or {}).items():
            members[name] = data
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in members.items():
                zi = zipfile.ZipInfo(name)
                zi.external_attr = 0o100644 << 16
                z.writestr(zi, data)
        return ipa

    @staticmethod
    def add_default_files(z):
        for name in ICON_NAMES + SPRITE_NAMES:
            z.writestr(f"{APP}/{name}", FAKE_PNG)

    def run_gate(self, ipa, *extra):
        out = self.root / f"gate-{self.counter}.json"
        cmd = [sys.executable, str(GATE), str(ipa), "--json", str(out),
               "--expect-bundle-id", "dev.example.ogmd", "--expect-version", "1.0",
               "--previous-build-number", "100", *extra]
        p = subprocess.run(cmd, capture_output=True, text=True)
        result = json.loads(out.read_text(encoding="utf-8")) if out.exists() else None
        return p, result

    def assert_pass(self, ipa, *extra):
        p, result = self.run_gate(ipa, *extra)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(result["verdict"], "PASS")
        return result

    def assert_fail(self, ipa, check_name=None, *extra):
        p, result = self.run_gate(ipa, *extra)
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(result["verdict"], "FAIL")
        failed = {c["name"] for c in result["checks"] if c["status"] == "FAIL"}
        if check_name:
            self.assertIn(check_name, failed, failed)
        return result

    # 1
    def test_good_unsigned_arm64_ipa_passes(self):
        self.assert_pass(self.make_ipa(files={
            f"{APP}/Frameworks/libswiftCore.dylib": thin(ARM64),
        }))

    # 2
    def test_extra_top_level_fails(self):
        self.assert_fail(self.make_ipa(files={"SwiftSupport/libswiftCore.dylib": thin(ARM64)}),
                         "only_payload_top_level")

    # 3
    def test_second_app_bundle_fails(self):
        self.assert_fail(self.make_ipa(files={
            "Payload/Other.app/Info.plist": plistlib.dumps(base_info()),
            "Payload/Other.app/Other": thin(ARM64),
        }), "single_payload_app")

    # 4
    def test_x86_64_main_fails(self):
        self.assert_fail(self.make_ipa(main=thin(X86_64)), "main_executable_arm64_only")

    # 5
    def test_fat_binary_with_extra_arch_fails(self):
        self.assert_fail(self.make_ipa(main=fat([ARM64, X86_64])), "main_executable_arm64_only")

    # 6
    def test_non_arm64_dylib_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/Frameworks/libx86.dylib": thin(X86_64)}),
                         "all_macho_arm64_only")

    # 7
    def test_wrong_bundle_id_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(CFBundleIdentifier="dev.example.other")),
                         "bundle_id_matches_expected")

    # 8
    def test_wrong_short_version_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(CFBundleShortVersionString="2.0")),
                         "short_version_matches_expected")

    # 9
    def test_nonmonotonic_build_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(CFBundleVersion="100")),
                         "build_number_monotonic")

    # 10
    def test_non_integer_build_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(CFBundleVersion="abc")),
                         "build_version_is_integer")

    # 11
    def test_missing_required_plist_key_fails(self):
        info = base_info()
        del info["UIFileSharingEnabled"]
        self.assert_fail(self.make_ipa(info=info), "info_plist_required_keys")

    # 12
    def test_min_os_below_floor_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(MinimumOSVersion="14.0")),
                         "minimum_os_not_below_floor")

    # 13
    def test_app0_game_data_path_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/app0/archive/lang.zpsarc": b"x"}),
                         "no_game_data_paths_or_names")

    # 14
    def test_eboot_game_data_path_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/eboot.bin": b"x"}),
                         "no_game_data_paths_or_names")

    # 15
    def test_get_task_allow_token_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/notes.txt": b"get-task-allow"}),
                         "no_jit_or_get_task_allow_tokens")

    # 16
    def test_jit_dynamic_codesigning_token_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/notes.txt": b"dynamic-codesigning"}),
                         "no_jit_or_get_task_allow_tokens")

    # 17
    def test_embedded_provisioning_profile_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/embedded.mobileprovision": b"x"}),
                         "unsigned_no_provisioning_profile")

    # 18
    def test_code_signature_directory_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/_CodeSignature/CodeResources": b"x"}),
                         "unsigned_no_CodeSignature")

    # 19
    def test_entitlements_file_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/archived-expanded-entitlements.xcent": b"x"}),
                         "no_entitlement_files")

    # 20
    def test_portrait_only_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(
            UISupportedInterfaceOrientations=["UIInterfaceOrientationPortrait"])),
            "landscape_orientations")

    # 21
    def test_wrong_device_family_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(UIDeviceFamily=[2, 3])),
                         "device_family_contains_iphone")

    # 22
    def test_oversized_member_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/big.bin": b"x" * 1024}),
                         "no_oversized_member", "--max-member-bytes", "512")

    # 23
    def test_symlink_member_fails(self):
        ipa = self.root / "symlink.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info()))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            zi = zipfile.ZipInfo(f"{APP}/link")
            zi.external_attr = 0o120777 << 16
            z.writestr(zi, b"Ogmd")
        self.assert_fail(ipa, "no_symlink_members")

    # 24
    def test_case_insensitive_duplicate_path_fails(self):
        ipa = self.root / "dup.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info()))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            z.writestr(f"{APP}/README", b"a")
            z.writestr(f"{APP}/readme", b"b")
        self.assert_fail(ipa, "no_case_insensitive_duplicate_paths")

    # 25
    def test_path_traversal_member_fails(self):
        ipa = self.root / "trav.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info()))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            z.writestr("Payload/../escape", b"x")
        self.assert_fail(ipa, "no_absolute_or_traversal_member")

    # 26
    def test_optional_expect_build_and_min_os(self):
        self.assert_fail(self.make_ipa(info=base_info(CFBundleVersion="102")), None,
                         "--expect-build", "101")
        ipa = self.root / "min-os.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info(
                CFBundleVersion="102", MinimumOSVersion="15.0")))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            self.add_default_files(z)
        self.assert_pass(ipa, "--expect-min-os", "15.0", "--expect-build", "102")

    # 27
    def test_generated_guest_image_allowed_at_app_root_with_expected_content(self):
        data = b"generated-guest-memory-image-fixture" * 64
        self.assert_pass(self.make_ipa(files={f"{APP}/guest_image.bin": data}),
                         "--guest-image-bytes", str(len(data)),
                         "--guest-image-sha256", hashlib.sha256(data).hexdigest(),
                         "--require-exact-app-files")

    # 28
    def test_guest_image_wrong_digest_fails(self):
        data = b"generated-guest-memory-image-fixture" * 64
        self.assert_fail(self.make_ipa(files={f"{APP}/guest_image.bin": data}),
                         "guest_image_sha256_match",
                         "--guest-image-bytes", str(len(data)),
                         "--guest-image-sha256", "0" * 64)

    # 29
    def test_guest_image_wrong_size_fails(self):
        data = b"generated-guest-memory-image-fixture" * 64
        self.assert_fail(self.make_ipa(files={f"{APP}/guest_image.bin": data}),
                         "guest_image_bytes_match",
                         "--guest-image-bytes", str(len(data) + 1),
                         "--guest-image-sha256", hashlib.sha256(data).hexdigest())

    # 30
    def test_guest_image_missing_when_expected_fails(self):
        self.assert_fail(self.make_ipa(), "guest_image_present",
                         "--guest-image-bytes", "16", "--guest-image-sha256", "0" * 64)

    # 31
    def test_guest_image_outside_app_root_still_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/Frameworks/guest_image.bin": b"x"}),
                         "no_game_data_paths_or_names")

    # 32
    def test_exact_app_files_rejects_extra_member(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/guest_image.bin": b"x", f"{APP}/extra.txt": b"y"}),
                         "app_bundle_exact_files", "--require-exact-app-files")

    # 33
    def test_exact_app_files_rejects_nested_member(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/guest_image.bin": b"x",
                                               f"{APP}/Frameworks/libx.dylib": thin(ARM64)}),
                         "app_bundle_exact_files", "--require-exact-app-files")

    # 34
    def test_zip_directory_entries_are_not_files(self):
        # Info-ZIP `zip -r Payload` writes Payload/ and Payload/OGMD.app/ directory entries.
        # They are not files and must not trip all_files_inside_single_app.
        ipa = self.root / "dirs.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("Payload/", b"")
            z.writestr(f"{APP}/", b"")
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info()))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            self.add_default_files(z)
        with zipfile.ZipFile(ipa) as z:
            self.assertTrue(z.getinfo("Payload/").is_dir())
        self.assert_pass(ipa)

    # 35
    def test_regular_file_at_payload_root_still_fails(self):
        self.assert_fail(self.make_ipa(files={"Payload/stray.txt": b"x"}),
                         "all_files_inside_single_app")

    # --- final bundle: icons / plist icon keys / sprites ---
    # 36
    def test_full_final_18_file_bundle_passes_exact_gate(self):
        data = b"guest-image-final-fixture" * 64
        self.assert_pass(self.make_ipa(files={f"{APP}/guest_image.bin": data}),
                         "--guest-image-bytes", str(len(data)),
                         "--guest-image-sha256", hashlib.sha256(data).hexdigest(),
                         "--require-exact-app-files")

    # 37
    def test_missing_app_icon_file_fails(self):
        ipa = self.root / "missing-icon.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info()))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            for name in ICON_NAMES + SPRITE_NAMES:
                if name != "AppIcon-1024.png":
                    z.writestr(f"{APP}/{name}", FAKE_PNG)
        self.assert_fail(ipa, "app_icon_files_present")

    # 38
    def test_icon_that_is_not_png_fails(self):
        self.assert_fail(self.make_ipa(files={f"{APP}/AppIcon-1024.png": b"not a png"}),
                         "icons_and_sprites_are_png")

    # 39
    def test_missing_touch_sprite_fails(self):
        ipa = self.root / "missing-sprite.ipa"
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{APP}/Info.plist", plistlib.dumps(base_info()))
            z.writestr(f"{APP}/Ogmd", thin(ARM64))
            for name in ICON_NAMES:
                z.writestr(f"{APP}/{name}", FAKE_PNG)
            z.writestr(f"{APP}/mecha_edge_anchor.png", FAKE_PNG)  # mecha_radar_arc.png missing
        self.assert_fail(ipa, "touch_sprite_files_present")

    # 40
    def test_missing_cfbundleicons_fails(self):
        info = base_info(); del info["CFBundleIcons"]
        self.assert_fail(self.make_ipa(info=info), "info_plist_cfbundleicons_primary_icon_files")

    # 41
    def test_missing_cfbundleicons_ipad_fails(self):
        info = base_info(); del info["CFBundleIcons~ipad"]
        self.assert_fail(self.make_ipa(info=info), "info_plist_cfbundleicons_ipad_primary_icon_files")

    # 42
    def test_missing_legacy_cfbundleiconfiles_fails(self):
        info = base_info(); del info["CFBundleIconFiles"]
        self.assert_fail(self.make_ipa(info=info), "info_plist_legacy_cfbundleiconfiles")

    # 43
    def test_cfbundleiconname_present_fails(self):
        self.assert_fail(self.make_ipa(info=base_info(CFBundleIconName="AppIcon")),
                         "info_plist_no_cfbundleiconname")

    # 44
    def test_icon_list_with_wrong_names_fails(self):
        bad = list(ICON_NAMES); bad[0] = "AppIcon-999.png"
        info = base_info(CFBundleIcons={"CFBundlePrimaryIcon": {"CFBundleIconFiles": bad}})
        self.assert_fail(self.make_ipa(info=info), "info_plist_cfbundleicons_primary_icon_files")

    # 45
    def test_missing_launch_or_scene_manifest_fails(self):
        info = base_info(); del info["UILaunchScreen"]
        self.assert_fail(self.make_ipa(info=info), "info_plist_launch_screen_and_scene_manifest")

    # 46
    def test_extra_unknown_file_still_fails_exact_gate_with_full_bundle(self):
        data = b"guest-image-final-fixture" * 64
        self.assert_fail(self.make_ipa(files={f"{APP}/guest_image.bin": data, f"{APP}/unexpected.bin": b"x"}),
                         "app_bundle_exact_files", "--require-exact-app-files")

    # 47
    def test_missing_final_feature_markers_fails(self):
        bare = b"\xcf\xfa\xed\xfe" + struct.pack("<I", ARM64) + b"\x00" * (4096 - 8)
        self.assert_fail(self.make_ipa(main=bare), "final_feature_markers_in_executable")

    # 48 -- rNNN public release label + independent monotonic internal build
    def test_r010_release_label_and_internal_build_pass(self):
        result = self.assert_pass(
            self.make_ipa(info=base_info(CFBundleShortVersionString="r010",
                                         CFBundleVersion="2100000010")),
            "--expect-version", "r010", "--expect-build", "2100000010",
            "--previous-build-number", "2026122702")
        checks = {c["name"]: c["status"] for c in result["checks"]}
        self.assertEqual(result["checks_total"], 46)  # 45 legacy baseline checks + rNNN mapping
        self.assertEqual(result["details"]["build_number"], 2100000010)
        self.assertEqual(result["details"]["release_label"], "r010")
        self.assertEqual(result["details"]["expected_release_build"], 2100000010)
        for name in ("short_version_syntax", "short_version_matches_expected",
                     "build_version_is_integer", "release_build_number_mapping",
                     "build_number_monotonic", "build_number_matches_expected"):
            self.assertEqual(checks[name], "PASS", name)

    # 49
    def test_r010_build_must_match_release_mapping(self):
        self.assert_fail(
            self.make_ipa(info=base_info(CFBundleShortVersionString="r010",
                                         CFBundleVersion="2100000011")),
            "release_build_number_mapping", "--expect-version", "r010",
            "--previous-build-number", "2026122702")

    # 50
    def test_r010_cannot_be_below_legacy_installed_build(self):
        # A wrong build (equal to the legacy last build) must fail monotonic even though it
        # also fails the rNNN mapping; previous is the real installed CFBundleVersion.
        self.assert_fail(
            self.make_ipa(info=base_info(CFBundleShortVersionString="r010",
                                         CFBundleVersion="2026122702")),
            "build_number_monotonic", "--expect-version", "r010",
            "--previous-build-number", "2026122702")

    # 51
    def test_invalid_release_labels_fail_short_version_syntax(self):
        for bad in ("r10", "R010", "r0100", "r009", "r000", "r010-rc", "r010.0", "r01a"):
            with self.subTest(short_version=bad):
                self.assert_fail(
                    self.make_ipa(info=base_info(CFBundleShortVersionString=bad)),
                    "short_version_syntax")


if __name__ == "__main__":
    unittest.main(verbosity=2)
