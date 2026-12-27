#!/usr/bin/env python3
"""Run the solar report silently and alert via ntfy if it fails."""

import subprocess
import sys
from pathlib import Path

from solar_notifications import configured_topic, post_ntfy

ROOT = Path(__file__).resolve().parent
REPORT_FILES = (
    ROOT / "solar report" / "solar daily load profile.png",
    ROOT / "solar report" / "solar hourly energy profile.png",
    ROOT / "solar report" / "solar monthly load profile.png",
)
NTFY_ENV = Path.home() / ".config" / "solar-db-backup" / "ntfy.env"


def notify_ntfy(message):
    topic = configured_topic(NTFY_ENV)
    if not topic:
        print("ntfy failure alert not sent: NTFY_TOPIC is not configured.", file=sys.stderr)
        return
    post_ntfy("Solar report failed", message, topic=topic)


def main():
    run = subprocess.run(
        [str(ROOT / ".venv" / "bin" / "python"), str(ROOT / "solar_report.py")],
        cwd=ROOT, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    print(run.stdout, end="")
    if run.returncode:
        notify_ntfy(f"Solar report failed (exit {run.returncode}). Output: {run.stdout[-2500:]}")
        return run.returncode
    missing = [str(path) for path in REPORT_FILES if not path.is_file()]
    if missing:
        notify_ntfy(f"Solar report is missing chart files: {', '.join(missing)}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
