#!/usr/bin/env python3
"""Email the daily Solar database integrity and coverage report."""

import subprocess
import sys
from datetime import datetime
from email.message import EmailMessage
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RECIPIENTS = ("mike@hewitson.co.za", "hewitson.is.me@gmail.com")
SENDER = "hewitson.is.me@gmail.com"


def main() -> int:
    run = subprocess.run(
        [sys.executable, str(ROOT / "solar_analysis.py"), "--check-only"],
        cwd=ROOT,
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    status = "success" if run.returncode == 0 else f"FAILED (exit {run.returncode})"
    now = datetime.now().astimezone()
    body = (
        f"Solar database health check: {status}\n"
        f"Run time: {now:%Y-%m-%d %H:%M:%S %Z}\n\n"
        f"{run.stdout or '(No output)'}"
    )

    message = EmailMessage()
    message["From"] = SENDER
    message["To"] = RECIPIENTS[0]
    message["Cc"] = RECIPIENTS[1]
    message["Subject"] = f"Solar database health check — {status}"
    message.set_content(body)
    message.add_alternative(
        "<!doctype html><html><body><pre style='font-family:monospace;"
        f"white-space:pre-wrap'>{escape(body)}</pre></body></html>",
        subtype="html",
    )

    sent = subprocess.run(
        ["/usr/bin/msmtp", "-a", "gmail", "-t"],
        input=message.as_bytes(),
        capture_output=True,
        check=False,
    )
    if sent.returncode:
        detail = sent.stderr.decode(errors="replace").strip()
        print(detail or "msmtp failed to send the health-check email.", file=sys.stderr)
        return sent.returncode
    print(f"Health-check email sent to {', '.join(RECIPIENTS)}.")
    return run.returncode


if __name__ == "__main__":
    raise SystemExit(main())
