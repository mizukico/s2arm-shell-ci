#!/usr/bin/env python3
"""Synthetic Mach-O fixture tests for check_ios_bundle.parse_macho (stdlib only)."""

from __future__ import annotations

import importlib.util
import struct
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_ios_bundle", HERE / "check_ios_bundle.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def enc(major, minor, patch=0):
    return (major << 16) | (minor << 8) | patch


def build_macho(platform=2, minos=(26, 0, 0), sdk=(27, 1, 0), cpu=mod.CPU_TYPE_ARM64,
                filetype=mod.MH_EXECUTE, dylibs=("/usr/lib/libz.1.dylib",), rpaths=(), with_version=True):
    cmds = b""
    n = 0
    if with_version:
        cmds += struct.pack("<IIIIII", mod.LC_BUILD_VERSION, 24, platform, enc(*minos), enc(*sdk), 0)
        n += 1
    for name in dylibs:
        raw = name.encode() + b"\x00"
        size = 24 + len(raw)
        size = (size + 7) & ~7
        cmds += struct.pack("<IIIIII", mod.LC_LOAD_DYLIB, size, 24, 0, 0, 0)
        cmds += raw + b"\x00" * (size - 24 - len(raw))
        n += 1
    for rp in rpaths:
        raw = rp.encode() + b"\x00"
        size = (12 + len(raw) + 7) & ~7
        cmds += struct.pack("<III", mod.LC_RPATH, size, 12) + raw + b"\x00" * (size - 12 - len(raw))
        n += 1
    cmds += struct.pack("<IIQQ", mod.LC_MAIN, 24, 0x1000, 0)
    n += 1
    header = struct.pack("<IIIIIIII", mod.MH_MAGIC_64, cpu, 0, filetype, n, len(cmds), 0, 0)
    return header + cmds + b"\x00" * 64


class ParseMachoTests(unittest.TestCase):
    def test_gate_default_min_os_is_26(self):
        self.assertEqual(mod.DEFAULT_EXPECTED_MIN_OS, "26.0")

    def test_good_ios_arm64_executable(self):
        m = mod.parse_macho(build_macho())
        self.assertFalse(m["fat"])
        self.assertEqual(m["cputype"], mod.CPU_TYPE_ARM64)
        self.assertEqual(m["filetype"], mod.MH_EXECUTE)
        self.assertTrue(m["has_lc_main"])
        self.assertEqual(len(m["build_versions"]), 1)
        bv = m["build_versions"][0]
        self.assertEqual(bv["platform"], mod.PLATFORM_IOS)
        self.assertEqual(bv["minos"], "26.0")
        self.assertEqual(bv["sdk"], "27.1")
        self.assertEqual([d["name"] for d in m["dylibs"]], ["/usr/lib/libz.1.dylib"])
        self.assertEqual(m["rpaths"], [])

    def test_version_decoding(self):
        self.assertEqual(mod.decode_version(enc(27, 0)), "27.0")
        self.assertEqual(mod.decode_version(enc(27, 2, 1)), "27.2.1")
        self.assertEqual(mod.version_tuple("27.0"), (27, 0))

    def test_macos_platform_detected(self):
        m = mod.parse_macho(build_macho(platform=1))
        self.assertEqual(m["build_versions"][0]["platform"], 1)
        self.assertEqual(m["build_versions"][0]["platform_name"], "macOS")

    def test_fat_is_reported_not_parsed(self):
        fat = b"\xca\xfe\xba\xbe" + b"\x00" * 64
        m = mod.parse_macho(fat)
        self.assertTrue(m["fat"])

    def test_x86_64_cputype_detected(self):
        m = mod.parse_macho(build_macho(cpu=0x01000007))
        self.assertEqual(m["cputype"], 0x01000007)
        self.assertNotEqual(m["cputype"], mod.CPU_TYPE_ARM64)

    def test_dylib_cmds_and_rpaths(self):
        m = mod.parse_macho(build_macho(
            dylibs=("/usr/lib/libc++.1.dylib", "/System/Library/Frameworks/Metal.framework/Metal"),
            rpaths=("@loader_path/Frameworks",)))
        self.assertEqual(len(m["dylibs"]), 2)
        self.assertEqual(m["rpaths"], ["@loader_path/Frameworks"])

    def test_bad_magic_raises(self):
        with self.assertRaises(ValueError):
            mod.parse_macho(b"not a mach-o file at all, just bytes......")

    def test_truncated_commands_raise(self):
        data = build_macho()[:40]
        with self.assertRaises(ValueError):
            mod.parse_macho(data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
