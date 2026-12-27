#!/usr/bin/env python3
"""W3239: the iOS build-plan gate defaults to the 17.0 deployment target."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_ios_build_plan", HERE / "check_ios_build_plan.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def make_ninja(target: str) -> str:
    return "\n".join([
        f"cflags = -target {target} -isysroot /SDKs/iPhoneOS27.1.sdk",
        f"ldflags = -target {target} -isysroot /SDKs/iPhoneOS27.1.sdk -framework UIKit -framework Metal -framework AVFoundation",
        "build runtime/kernel/equeue/ps4_equeue.c.o: compile_c runtime/kernel/equeue/ps4_equeue.c",
        "build ps4_app: link_bin runtime/kernel/equeue/ps4_equeue.c.o",
        "",
    ])


def run_gate(tmp: str, target: str, extra: list[str] | None = None) -> int:
    td = Path(tmp)
    (td / "build.ninja").write_text(make_ninja(target), encoding="utf-8")
    (td / "main.c").write_text("void boot(void) { ps4_ios_boot_guest(); }\n", encoding="utf-8")
    argv = [
        "check_ios_build_plan.py",
        "--build-ninja", str(td / "build.ninja"),
        "--main-c", str(td / "main.c"),
        "--json", str(td / "plan.json"),
        "--expect-total", "1", "--expect-c", "1", "--expect-s", "0", "--expect-m", "0",
        "--expect-mm", "0", "--expect-cpp", "0", "--expect-ios-platform-m", "0",
        "--expect-ios-platform-edges", "0",
    ]
    if extra:
        argv.extend(extra)
    with mock.patch.object(mod.sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()):
        return mod.main()


class BuildPlanFloorTests(unittest.TestCase):
    def test_default_accepts_ios_17(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(run_gate(td, "arm64-apple-ios17.0"), 0)

    def test_default_rejects_ios_26_triple(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(run_gate(td, "arm64-apple-ios26.0"), 1)

    def test_explicit_expected_triple_can_be_checked(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(run_gate(td, "arm64-apple-ios26.0", ["--expect-triple", "arm64-apple-ios26.0"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
