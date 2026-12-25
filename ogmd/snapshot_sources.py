#!/usr/bin/env python3
"""Create a per-file SHA-256 snapshot and an archive of the generated source tree."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: snapshot_sources.py <build-dir> <evidence-dir>")
    build = Path(sys.argv[1]).resolve()
    evidence = Path(sys.argv[2]).resolve()
    evidence.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in build.rglob("*") if p.is_file())
    entries = []
    lines = []
    for p in files:
        rel = p.relative_to(build).as_posix()
        digest = sha256_file(p)
        entries.append({"path": rel, "bytes": p.stat().st_size, "sha256": digest})
        lines.append(f"{digest}  {rel}")
    (evidence / "source-snapshot.json").write_text(json.dumps({
        "schema": 1,
        "root": str(build),
        "file_count": len(entries),
        "total_bytes": sum(x["bytes"] for x in entries),
        "files": entries,
    }, indent=2) + "\n", encoding="utf-8")
    (evidence / "source-snapshot.sha256").write_text("\n".join(lines) + "\n", encoding="utf-8")

    tar_path = evidence / "generated-source.tar"
    zst_path = evidence / "generated-source.tar.zst"
    env = os.environ.copy()
    env["COPYFILE_DISABLE"] = "1"
    subprocess.run(["/usr/bin/tar", "-cf", str(tar_path), "-C", str(build), "."], check=True, env=env)
    subprocess.run(["zstd", "-q", "-f", "-T0", "-12", str(tar_path), "-o", str(zst_path)], check=True)
    tar_path.unlink()
    digest = sha256_file(zst_path)
    (evidence / "generated-source.tar.zst.sha256").write_text(
        json.dumps({"file": zst_path.name, "bytes": zst_path.stat().st_size, "sha256": digest}, indent=2) + "\n",
        encoding="utf-8")
    print(json.dumps({
        "source_files": len(entries), "source_bytes": sum(x["bytes"] for x in entries),
        "archive_bytes": zst_path.stat().st_size, "archive_sha256": digest,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
