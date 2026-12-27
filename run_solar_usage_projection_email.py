#!/usr/bin/env python3
"""Run monthly projection, PVGIS, outage and battery sensitivity simulations."""

import subprocess
import sys
from datetime import datetime
from email.message import EmailMessage
from html import escape
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
RECIPIENT = "mike@hewitson.co.za"
CC = "hewitson.is.me@gmail.com"


def main() -> int:
    commands = [
        (
            "Monthly usage projection",
            [sys.executable, str(SCRIPT_DIR / "solar_usage_projection.py")],
        ),
        (
            "PVGIS 2023 simulation (AC included by default)",
            [
                sys.executable,
                str(SCRIPT_DIR / "solar_pvgis_simulation.py"),
                "--year",
                "2023",
            ],
        ),
        (
            "PVGIS 2023 outage simulation",
            [
                sys.executable,
                str(SCRIPT_DIR / "solar_outage_simulation.py"),
                "--year",
                "2023",
            ],
        ),
        (
            "PVGIS 2023 battery sensitivity (AC included by default)",
            [
                sys.executable,
                str(SCRIPT_DIR / "solar_battery_sensitivity.py"),
                "--year",
                "2023",
            ],
        ),
    ]
    output_sections = []
    failure_code = 0
    for index, (label, command) in enumerate(commands):
        run = subprocess.run(
            command,
            cwd=SCRIPT_DIR,
            check=False,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        output_sections.append(
            f"{label} (exit code {run.returncode}):\n"
            f"{run.stdout or '(No output)'}"
        )
        if run.returncode:
            failure_code = run.returncode
            print(f"{label} failed; captured output follows:", file=sys.stderr)
            if run.stdout:
                sys.stderr.write(run.stdout)
                if not run.stdout.endswith("\n"):
                    sys.stderr.write("\n")
            for skipped_label, _ in commands[index + 1:]:
                output_sections.append(
                    f"{skipped_label} skipped because {label} failed."
                )
            break

    success = failure_code == 0
    now = datetime.now().astimezone()
    message = EmailMessage()
    message["From"] = "hewitson.is.me@gmail.com"
    message["To"] = RECIPIENT
    message["Cc"] = CC
    message["Subject"] = (
        f"Solar monthly usage projection — {now:%Y-%m} "
        f"({'success' if success else f'FAILED (exit {failure_code})'})"
    )
    body = [
        f"Projection run: {now:%Y-%m-%d %H:%M:%S %Z}",
        f"Result: {'success' if success else f'FAILED (exit code {failure_code})'}",
        "",
        "Monthly projection, PVGIS and outage simulation output:",
        "=" * 72,
        "\n\n".join(output_sections),
    ]
    text = "\n".join(body)
    message.set_content(text)
    message.add_alternative(
        '<!doctype html><html><body><pre style="font-family:monospace;'
        f'white-space:pre-wrap">{escape(text)}</pre></body></html>',
        subtype="html",
    )

    sent = subprocess.run(
        ["/usr/bin/msmtp", "-a", "gmail", "-t"],
        input=message.as_bytes(),
        capture_output=True,
        check=False,
    )
    if sent.returncode:
        sys.stderr.write(sent.stderr.decode(errors="replace"))
        return sent.returncode
    print(f"Projection output emailed to {RECIPIENT} (cc {CC}).")
    return failure_code


if __name__ == "__main__":
    raise SystemExit(main())
