#!/usr/bin/env python3
"""Run the P1 macOS bundle on the disposable runner and capture evidence.

The process is launched in a clean environment (or an explicit minimal environment for the
clean-env proof), with cwd outside the build tree. PS4_APP_DIR / PS4_GUEST_IMAGE /
PS4RECOMP_DATA_DIR are always passed explicitly. The runtime's PS4_SCREENSHOT_DIR hook
writes the PNGs; this script never renders or mocks frames.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import resource
except ImportError:  # Windows is only used for local stub tests, never for P1 runs.
    resource = None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def png_size(path: Path):
    with path.open("rb") as f:
        header = f.read(24)
    if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
        return struct.unpack(">II", header[16:24])
    return None, None


def screenshot_files(directory: Path):
    out = []
    for path in sorted(directory.glob("*.png")):
        try:
            st = path.stat()
            w, h = png_size(path)
        except OSError:
            continue
        out.append({
            "name": path.name,
            "bytes": st.st_size,
            "width": w,
            "height": h,
            "sha256": sha256_file(path),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", required=True)
    ap.add_argument("--cwd", required=True)
    ap.add_argument("--app-dir", required=True)
    ap.add_argument("--guest-image", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--seconds", type=int, default=240)
    ap.add_argument("--grace", type=int, default=20)
    ap.add_argument("--shot-every", type=int, default=5)
    ap.add_argument("--quit-after", type=int, default=0,
                    help="PS4_GNM_QUIT_AFTER_S value (0 leaves it unset)")
    ap.add_argument("--metal", choices=("3", "4"), default="3")
    ap.add_argument("--clean-env", action="store_true",
                    help="construct the child environment from PATH/HOME/TMPDIR/LANG plus PS4_* only")
    args = ap.parse_args()

    if args.seconds < 10 or args.seconds > 1800:
        ap.error("--seconds must be between 10 and 1800")
    if args.grace < 1:
        ap.error("--grace must be positive")
    if args.shot_every < 1:
        ap.error("--shot-every must be positive")
    if args.quit_after < 0 or args.quit_after > args.seconds:
        ap.error("--quit-after must be between 0 and --seconds")

    exe = Path(args.exe).resolve()
    cwd = Path(args.cwd).resolve()
    app_dir = Path(args.app_dir).resolve()
    guest_image = Path(args.guest_image).resolve()
    data_dir = Path(args.data_dir).resolve()
    evidence = Path(args.evidence).resolve()
    log_path = Path(args.log).resolve()
    shots = evidence / "screenshots"

    for required in (exe, cwd, app_dir / "PATCH" / "Patch0101.zpsarc", guest_image):
        if not required.exists():
            raise SystemExit(f"missing required path: {required}")
    shots.mkdir(parents=True, exist_ok=True)
    evidence.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Construct the exact child environment. The clean-env proof has no Homebrew, no
    # LD_LIBRARY_PATH/DYLD_* and no build-directory entries in PATH or cwd.
    if args.clean_env:
        env = {
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": os.environ.get("HOME", "/tmp"),
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
            "LANG": "C",
        }
    else:
        env = os.environ.copy()

    overrides = {
        "PS4_APP_DIR": str(app_dir),
        "PS4_GUEST_IMAGE": str(guest_image),
        "PS4RECOMP_DATA_DIR": str(data_dir),
        "PS4_LANG": "en",
        "PS4_PRO": "0",
        "PS4_NO_DIALOGS": "1",
        "PS4_UPSCALE": "off",
        "PS4_AUDIO_NULL": "1",
        "PS4_GNM_METAL": args.metal,
        "PS4_BACKGROUND_WINDOW": "visible",
        "PS4_SCREENSHOT_DIR": str(shots),
        "PS4_SCREENSHOT_EVERY_SEC": str(args.shot_every),
        "PS4_PAD_AUTOPRESS": "4000",
        "PS4_TITLE_FPS": "1",
    }
    if args.quit_after > 0:
        overrides["PS4_GNM_QUIT_AFTER_S"] = str(args.quit_after)
    else:
        env.pop("PS4_GNM_QUIT_AFTER_S", None)
    env.update(overrides)

    started_wall = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    start_epoch = time.time()
    start = time.monotonic()
    timed_out = False
    killed = False
    terminated_gracefully = None
    exit_code = None
    backend = None
    metal_init_seconds = None
    first_flip_log_seconds = None
    first_flip_marker_seconds = None
    quit_after_marker_seconds = None
    sigterm_marker_seconds = None
    saved_shots = []
    reader_error = None

    with log_path.open("wb") as log:
        log.write((
            f"[run_p1] start={started_wall} exe={exe} cwd={cwd} app_dir={app_dir} "
            f"guest_image={guest_image} data_dir={data_dir} seconds={args.seconds} "
            f"metal={args.metal} shot_every={args.shot_every} quit_after={args.quit_after} "
            f"clean_env={args.clean_env}\n"
        ).encode())
        log.flush()
        proc = subprocess.Popen(
            [str(exe)],
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        print(f"[run_p1] pid={proc.pid} started", flush=True)

        def reader():
            nonlocal backend, metal_init_seconds, first_flip_log_seconds
            nonlocal first_flip_marker_seconds, quit_after_marker_seconds, sigterm_marker_seconds
            nonlocal reader_error
            try:
                for raw in iter(proc.stdout.readline, b""):
                    elapsed = time.monotonic() - start
                    log.write(raw)
                    log.flush()
                    text = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if backend is None:
                        m = re.search(r"\[gnm-draw\] backend (metal[34])", text)
                        if m:
                            backend = m.group(1)
                            metal_init_seconds = round(elapsed, 3)
                    if first_flip_log_seconds is None:
                        m = re.search(r"\[metal-screen\] time cadence:.*?first flip at ([0-9.]+) s after start", text)
                        if m:
                            first_flip_log_seconds = float(m.group(1))
                            first_flip_marker_seconds = round(elapsed, 3)
                    if quit_after_marker_seconds is None and "PS4_GNM_QUIT_AFTER_S: quitting after" in text:
                        quit_after_marker_seconds = round(elapsed, 3)
                    if sigterm_marker_seconds is None and "[quit] told to end (SIGTERM)" in text:
                        sigterm_marker_seconds = round(elapsed, 3)
                    m = re.search(r"\[metal-screen\] saved (.+?) \([0-9.]+ s after the first flip\)", text)
                    if m:
                        saved_shots.append(Path(m.group(1)).name)
            except Exception as exc:  # keep the main loop alive; report the reader failure
                reader_error = repr(exc)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()

        while proc.poll() is None and (time.monotonic() - start) < args.seconds:
            time.sleep(0.25)

        if proc.poll() is None:
            timed_out = True
            print(f"[run_p1] timeout after {args.seconds}s; sending SIGTERM", flush=True)
            proc.send_signal(signal.SIGTERM)
            try:
                exit_code = proc.wait(timeout=args.grace)
                terminated_gracefully = True
            except subprocess.TimeoutExpired:
                print(f"[run_p1] still alive after {args.grace}s; sending SIGKILL to group", flush=True)
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
                exit_code = proc.wait(timeout=15)
                terminated_gracefully = False
                killed = True
        else:
            exit_code = proc.returncode
            print(f"[run_p1] exited: returncode={exit_code}", flush=True)

        elapsed = round(time.monotonic() - start, 3)
        thread.join(timeout=30)
        log.write((
            f"\n[run_p1] end timed_out={timed_out} killed={killed} exit_code={exit_code} "
            f"elapsed={elapsed} backend={backend} metal_init_s={metal_init_seconds}\n"
        ).encode())
        log.flush()

    # Let the runtime's background PNG writer finish (it is a host queue, not the guest).
    time.sleep(0.5)
    peak_rss_bytes = None
    if resource is not None:
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        peak_rss_bytes = int(usage.ru_maxrss) if sys.platform == "darwin" else int(usage.ru_maxrss) * 1024
    shots_after = screenshot_files(shots)
    if exit_code == 0 and not timed_out:
        termination = "normal_exit"
    elif timed_out and not killed:
        termination = "timed_out_sigterm"
    elif timed_out and killed:
        termination = "timed_out_sigkill"
    else:
        termination = "early_exit"

    report = {
        "schema": 2,
        "started_utc": started_wall,
        "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "start_epoch": start_epoch,
        "exe": str(exe),
        "exe_bytes": exe.stat().st_size,
        "exe_sha256": sha256_file(exe),
        "command": [str(exe)],
        "cwd": str(cwd),
        "app_dir": str(app_dir),
        "data_root": str(data_dir),
        "guest_image": str(guest_image),
        "guest_image_sha256": sha256_file(guest_image),
        "clean_env": args.clean_env,
        "env": {k: env[k] for k in sorted(env)},
        "env_overrides": overrides,
        "env_count": len(env),
        "requested_seconds": args.seconds,
        "elapsed_seconds": elapsed,
        "metal": args.metal,
        "backend": backend,
        "metal_init_seconds": metal_init_seconds,
        "first_flip_log_seconds": first_flip_log_seconds,
        "first_flip_marker_seconds": first_flip_marker_seconds,
        "quit_after_s": args.quit_after or None,
        "quit_after_marker_seconds": quit_after_marker_seconds,
        "sigterm_marker_seconds": sigterm_marker_seconds,
        "shot_every_seconds": args.shot_every,
        "timed_out": timed_out,
        "sent_sigterm": timed_out,
        "terminated_gracefully": terminated_gracefully,
        "killed": killed,
        "exit_code": exit_code,
        "termination": termination,
        "peak_rss_bytes": peak_rss_bytes,
        "peak_rss_mb": round(peak_rss_bytes / (1024 * 1024), 2) if peak_rss_bytes is not None else None,
        "screenshots": len(shots_after),
        "screenshot_files": shots_after,
        "saved_log_names": saved_shots,
        "reader_error": reader_error,
    }
    report_path = evidence / "run_report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in (
        "elapsed_seconds", "timed_out", "exit_code", "termination", "backend",
        "metal_init_seconds", "first_flip_log_seconds", "peak_rss_mb",
        "screenshots", "exe_bytes")}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
