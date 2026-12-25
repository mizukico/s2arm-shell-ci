#!/usr/bin/env python3
"""Run the P1 macOS binary in the runner's GUI session, save screenshots and a JSON report.

The runner is a disposable GitHub-hosted macOS arm64 machine. PS4_BACKGROUND_WINDOW=visible
uses the runtime's automated-run mode: the window is shown without activating the app and
without taking pointer input. This script is only used on GitHub-hosted runners, never on
the user's desktop.
"""

import argparse
import json
import os
import signal
import subprocess
import time
from pathlib import Path


def screenshot_files(directory: Path):
    out = []
    for path in sorted(directory.glob("*.png")):
        try:
            st = path.stat()
        except OSError:
            continue
        out.append({"name": path.name, "bytes": st.st_size})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", required=True)
    ap.add_argument("--cwd", required=True)
    ap.add_argument("--app-dir", required=True)
    ap.add_argument("--evidence", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--seconds", type=int, default=240)
    ap.add_argument("--grace", type=int, default=20)
    ap.add_argument("--shot-every", type=int, default=5)
    ap.add_argument("--metal", choices=("3", "4"), default="3")
    args = ap.parse_args()

    if args.seconds < 10 or args.seconds > 1800:
        ap.error("--seconds must be between 10 and 1800")
    if args.grace < 1:
        ap.error("--grace must be positive")
    if args.shot_every < 1:
        ap.error("--shot-every must be positive")

    exe = Path(args.exe).resolve()
    cwd = Path(args.cwd).resolve()
    app_dir = Path(args.app_dir).resolve()
    evidence = Path(args.evidence).resolve()
    log_path = Path(args.log).resolve()
    shots = evidence / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    evidence.mkdir(parents=True, exist_ok=True)

    for required in (exe, cwd, app_dir / "PATCH" / "Patch0101.zpsarc",
                     cwd / "guest_image.bin"):
        if not required.exists():
            raise SystemExit(f"missing required path: {required}")

    env = os.environ.copy()
    env.update({
        "PS4_APP_DIR": str(app_dir),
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
    })

    started_wall = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    start = time.monotonic()
    timed_out = False
    killed = False
    exit_code = None
    terminated_gracefully = None

    with log_path.open("wb") as log:
        log.write((
            f"[run_p1] start={started_wall} exe={exe} cwd={cwd} app_dir={app_dir} "
            f"seconds={args.seconds} metal={args.metal} shot_every={args.shot_every}\n"
        ).encode())
        log.flush()
        proc = subprocess.Popen(
            [str(exe)],
            cwd=str(cwd),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        print(f"[run_p1] pid={proc.pid} started", flush=True)

        while proc.poll() is None and (time.monotonic() - start) < args.seconds:
            time.sleep(0.5)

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
            print(f"[run_p1] exited early: returncode={exit_code}", flush=True)

        elapsed = round(time.monotonic() - start, 3)
        log.write((
            f"\n[run_p1] end timed_out={timed_out} killed={killed} exit_code={exit_code} "
            f"elapsed={elapsed}\n"
        ).encode())
        log.flush()

    shots_after = screenshot_files(shots)
    report = {
        "schema": 1,
        "started_utc": started_wall,
        "exe": str(exe),
        "exe_bytes": exe.stat().st_size,
        "cwd": str(cwd),
        "app_dir": str(app_dir),
        "requested_seconds": args.seconds,
        "elapsed_seconds": elapsed,
        "metal": args.metal,
        "shot_every_seconds": args.shot_every,
        "timed_out": timed_out,
        "sent_sigterm": timed_out,
        "terminated_gracefully": terminated_gracefully,
        "killed": killed,
        "exit_code": exit_code,
        "screenshots": len(shots_after),
        "screenshot_files": shots_after,
        "env": {
            "PS4_LANG": env["PS4_LANG"],
            "PS4_PRO": env["PS4_PRO"],
            "PS4_UPSCALE": env["PS4_UPSCALE"],
            "PS4_GNM_METAL": env["PS4_GNM_METAL"],
            "PS4_BACKGROUND_WINDOW": env["PS4_BACKGROUND_WINDOW"],
            "PS4_PAD_AUTOPRESS": env["PS4_PAD_AUTOPRESS"],
            "PS4_AUDIO_NULL": env["PS4_AUDIO_NULL"],
        },
    }
    report_path = evidence / "run_report.json"
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in (
        "elapsed_seconds", "timed_out", "exit_code", "terminated_gracefully",
        "screenshots", "exe_bytes")}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
