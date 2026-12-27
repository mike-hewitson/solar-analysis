#!/usr/bin/env python3
"""Generate yesterday's stacked load chart silently; alert through ntfy on failure."""

import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from run_solar_report_email import notify_ntfy

ROOT = Path(__file__).resolve().parent
REPORT_DIR = ROOT / "solar report"
TZ = ZoneInfo("Africa/Johannesburg")


def main():
    run_day = datetime.now(TZ).date() - timedelta(days=1)
    image = REPORT_DIR / f"geyser_non_geyser_and_total_power_{run_day.isoformat()}.png"
    started = time.time()
    run = subprocess.run(
        [str(ROOT / ".venv" / "bin" / "python"), str(ROOT / "plot_non_geyser_power.py"),
         "--chart", "both", "--date", run_day.isoformat()],
        cwd=ROOT, check=False, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    print(run.stdout, end="")
    if run.returncode or not image.is_file() or image.stat().st_mtime < started:
        detail = run.stdout or f"Expected graph was not created: {image}"
        notify_ntfy(f"Solar stacked plot failed for {run_day.isoformat()} (exit {run.returncode}).\n{detail[-2500:]}")
        return run.returncode or 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
