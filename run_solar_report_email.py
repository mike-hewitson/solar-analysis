#!/usr/bin/env python3
"""Run the solar report silently and alert via ntfy if it fails."""

from pathlib import Path
import subprocess
import sys
import os
from urllib.parse import quote

import requests


ROOT = Path(__file__).resolve().parent
REPORT_FILES = (
    ROOT / "solar report" / "solar daily load profile.png",
    ROOT / "solar report" / "solar hourly energy profile.png",
    ROOT / "solar report" / "solar monthly load profile.png",
)
NTFY_ENV = Path.home() / ".config" / "solar-db-backup" / "ntfy.env"


def notify_ntfy(message):
    topic = os.environ.get("SOLAR_NTFY_TOPIC", "").strip()
    if not topic:
        try:
            for line in NTFY_ENV.read_text().splitlines():
                line = line.strip().removeprefix("export ")
                if line.startswith("NTFY_TOPIC="):
                    topic = line.split("=", 1)[1].strip().strip("\"'")
                    break
        except OSError:
            pass
    if not topic:
        print("ntfy failure alert not sent: NTFY_TOPIC is not configured.", file=sys.stderr)
        return
    url = topic if topic.startswith(("https://", "http://")) else f"https://ntfy.sh/{quote(topic, safe='')}"
    response = requests.post(url, data=message.encode(), headers={"Title": "Solar report failed", "Priority": "4"}, timeout=10)
    response.raise_for_status()


def main():
    run = subprocess.run(
        [str(ROOT / ".venv" / "bin" / "python"), str(ROOT / "solar_report.py")],
        cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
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
