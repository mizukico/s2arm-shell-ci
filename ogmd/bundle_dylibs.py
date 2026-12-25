#!/usr/bin/env python3
"""Make a self-contained macOS bundle by copying and rewriting all non-system dylibs.

Every non-system dependency of ps4_app and of the copied dylibs gets:
  * copied into the bundle directory under its basename;
  * id and references rewritten to @rpath/<basename>;
  * an LC_RPATH of @loader_path (the executable gets @executable_path);
  * an ad-hoc codesignature.

The script fails if any non-system absolute dependency remains.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

SYSTEM_PREFIXES = (
    "/System/Library/",
    "/usr/lib/",
    "/Library/Apple/",
    "/System/iOSSupport/",
)


def run(cmd, check=True):
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {' '.join(cmd)}\n{p.stdout}\n{p.stderr}")
    return p


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_system(dep: str) -> bool:
    return dep.startswith(SYSTEM_PREFIXES)


def otool_deps(path: Path):
    out = run(["otool", "-L", str(path)]).stdout
    deps = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        dep = line.split(" (", 1)[0].strip()
        if dep:
            deps.append(dep)
    return deps


def rpaths(path: Path):
    out = run(["otool", "-l", str(path)]).stdout
    lines = out.splitlines()
    found = []
    for i, line in enumerate(lines):
        if line.strip() == "cmd LC_RPATH":
            for j in range(i + 1, min(i + 6, len(lines))):
                m = re.match(r"\s*path\s+(.+?)\s+\(offset \d+\)\s*$", lines[j])
                if m:
                    found.append(m.group(1))
                    break
    return found


def search_dirs_for_at_rpath(extra_dirs):
    dirs = ["/opt/homebrew/lib", "/usr/local/lib"]
    for base in ("/opt/homebrew/opt", "/usr/local/opt"):
        p = Path(base)
        if p.is_dir():
            dirs.extend(str(x / "lib") for x in sorted(p.glob("*")) if (x / "lib").is_dir())
    dirs.extend(extra_dirs)
    seen = set()
    out = []
    for d in dirs:
        if d not in seen and os.path.isdir(d):
            seen.add(d)
            out.append(d)
    return out


def resolve_at_rpath(dep: str, search_dirs):
    base = os.path.basename(dep.rstrip("/"))
    for d in search_dirs:
        p = Path(d) / base
        if p.is_file():
            return p
    return None


def collect_closure(exe: Path):
    bundle = {}
    unknown = []
    conflicts = []
    queue = [exe.resolve()]
    scanned = set()
    while queue:
        cur = queue.pop(0)
        if str(cur) in scanned:
            continue
        scanned.add(str(cur))
        search_dirs = search_dirs_for_at_rpath([str(cur.parent)])
        for dep in otool_deps(cur):
            if is_system(dep):
                continue
            if dep.startswith("@"):
                if dep.startswith("@rpath/") or dep.startswith("@loader_path/"):
                    base = os.path.basename(dep.rstrip("/"))
                    if base in bundle:
                        continue
                    found = resolve_at_rpath(dep, search_dirs)
                    if found is None:
                        unknown.append({"loader": str(cur), "dependency": dep})
                        continue
                    src = found
                else:
                    unknown.append({"loader": str(cur), "dependency": dep})
                    continue
            else:
                src = Path(dep)
                if not src.exists():
                    unknown.append({"loader": str(cur), "dependency": dep})
                    continue
            base = os.path.basename(dep.rstrip("/")) if dep.startswith("@") else src.name
            # A dependency path can be a symlink whose basename is the unversioned name while
            # its real file is another name. Keep the basename that otool reports, because
            # that is the string install_name_tool must replace.
            if base in bundle:
                if os.path.realpath(bundle[base]) != os.path.realpath(src):
                    conflicts.append({"basename": base, "a": bundle[base], "b": str(src)})
                continue
            bundle[base] = str(src.resolve())
            queue.append(src.resolve())
    return bundle, unknown, conflicts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--evidence", required=True)
    args = ap.parse_args()

    exe = Path(args.exe).resolve()
    out = Path(args.out).resolve()
    evidence = Path(args.evidence).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    bundle, unknown, conflicts = collect_closure(exe)
    if unknown or conflicts:
        raise SystemExit(json.dumps({"unknown": unknown, "conflicts": conflicts}, indent=2))

    out_exe = out / "ps4_app"
    shutil.copy2(exe, out_exe)
    for base, src in sorted(bundle.items()):
        shutil.copy2(src, out / base, follow_symlinks=True)

    targets = [out_exe] + [out / name for name in sorted(bundle)]
    # Capture original dependencies before modifying anything.
    original_deps = {path: otool_deps(path) for path in targets}

    for target in targets:
        is_exe = target == out_exe
        for dep in original_deps[target]:
            if is_system(dep):
                continue
            base = os.path.basename(dep.rstrip("/"))
            if base not in bundle:
                raise RuntimeError(f"dependency {dep} of {target} is not in the closure")
            new_dep = "@rpath/" + base
            if dep != new_dep:
                run(["install_name_tool", "-change", dep, new_dep, str(target)])
        if not is_exe:
            run(["install_name_tool", "-id", "@rpath/" + target.name, str(target)])
        wanted_rpath = "@executable_path" if is_exe else "@loader_path"
        if wanted_rpath not in rpaths(target):
            run(["install_name_tool", "-add_rpath", wanted_rpath, str(target)])

    # Sign dylibs first, then the executable. Ad-hoc signing is what install_name_tool's
    # changes invalidate; `--deep --strict` verification below proves all pages are covered.
    for target in targets[1:]:
        run(["codesign", "--force", "--sign", "-", "--timestamp=none", str(target)])
    run(["codesign", "--force", "--sign", "-", "--timestamp=none", str(out_exe)])

    # Verify the rewritten graph and signatures.
    bad = []
    all_deps = {}
    for target in targets:
        deps = otool_deps(target)
        all_deps[target.name] = deps
        for dep in deps:
            if is_system(dep):
                continue
            if not dep.startswith("@rpath/"):
                bad.append({"file": target.name, "dependency": dep})
                continue
            if not (out / os.path.basename(dep)).is_file():
                bad.append({"file": target.name, "missing_bundle_entry": dep})
    if bad:
        raise SystemExit(json.dumps({"bad_dependencies": bad}, indent=2))

    otool_verify = []
    for target in targets:
        otool_verify.append(
            f"verify {target.name} rpaths={rpaths(target)} deps={all_deps[target.name]}"
        )
    codesign_verify = []
    for target in targets:
        cmd = ["codesign", "--verify"]
        if target == out_exe:
            cmd.append("--deep")
        cmd += ["--strict", "--verbose=4", str(target)]
        p = run(cmd, check=False)
        codesign_verify.append({"file": target.name, "exit_code": p.returncode,
                                "stdout": p.stdout, "stderr": p.stderr})
    if any(x["exit_code"] != 0 for x in codesign_verify):
        raise SystemExit(json.dumps({"codesign_verify_failed": codesign_verify}, indent=2))

    # Avoid file names that differ only by case: the zip is also unpacked on Windows.
    (evidence / "otool-deps-ps4_app.txt").write_text(run(["otool", "-L", str(out_exe)]).stdout, encoding="utf-8")
    (evidence / "otool-load-commands-ps4_app.txt").write_text(run(["otool", "-l", str(out_exe)]).stdout, encoding="utf-8")
    lines = []
    for target in targets:
        lines.append(f"=== {target.name}")
        lines.extend(rpaths(target))
    (evidence / "otool-rpaths.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    lines = []
    for target in targets[1:]:
        lines.append(f"=== {target.name}")
        lines.extend(run(["otool", "-L", str(target)]).stdout.splitlines())
        lines.append("")
    (evidence / "otool-deps-bundled-dylibs.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (evidence / "codesign-dv-ps4_app.txt").write_text(
        run(["codesign", "-dv", "--verbose=4", str(out_exe)]).stderr, encoding="utf-8")
    verify_text = "\n".join(
        f"=== {x['file']} exit={x['exit_code']}\n{x['stderr']}" for x in codesign_verify)
    (evidence / "codesign-verify.txt").write_text(verify_text, encoding="utf-8")

    files = []
    for target in targets:
        files.append({
            "name": target.name,
            "role": "executable" if target == out_exe else "dylib",
            "bytes": target.stat().st_size,
            "sha256": sha256_file(target),
            "rpaths": rpaths(target),
            "dependencies": all_deps[target.name],
        })
    sha_lines = [f"{x['sha256']}  {x['name']}" for x in files]
    (evidence / "bundle-sha256.txt").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    manifest = {
        "schema": 1,
        "executable": "bundle/ps4_app",
        "bundle_dir": "bundle",
        "file_count": len(files),
        "total_bytes": sum(x["bytes"] for x in files),
        "dylib_count": len(files) - 1,
        "files": files,
        "original_dylib_sources": bundle,
        "otool_verify": otool_verify,
        "codesign_verify": codesign_verify,
    }
    (evidence / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "bundle_dir": str(out), "executable_bytes": out_exe.stat().st_size,
        "dylib_count": len(bundle), "total_files": len(files),
        "total_bytes": manifest["total_bytes"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
