#!/usr/bin/env python3
"""Check solar collection and load anomalies, notifying once per incident."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from solar_db import connect_database, sql_placeholder

ROOT = Path(__file__).resolve().parent
TZ = ZoneInfo("Africa/Johannesburg")
STATE = Path.home() / ".local" / "state" / "solar-alerts.json"
NTFY_ENV = Path.home() / ".config" / "solar-db-backup" / "ntfy.env"
RECIPIENTS = ("mike@hewitson.co.za", "hewitson.is.me@gmail.com")


def get_ntfy_topic():
    try:
        for line in NTFY_ENV.read_text().splitlines():
            line = line.strip().removeprefix("export ")
            if line.startswith("NTFY_TOPIC="):
                return line.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return os.environ.get("SOLAR_NTFY_TOPIC", "").strip()


def alerts_now():
    now = datetime.now(TZ)
    alerts = {}
    con = connect_database(readonly=True)
    try:
        latest = con.execute("SELECT MAX(timestamp_sast) FROM meter_readings").fetchone()[0]
        if latest:
            stamp = datetime.fromisoformat(str(latest).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=TZ)
            age = now - stamp
            if age > timedelta(hours=4):
                alerts["stale_readings"] = f"Latest meter reading is {age.total_seconds()/3600:.1f} hours old (last: {latest} SAST)."
        else:
            alerts["no_readings"] = "The meter database has no readings."

        run = con.execute("""SELECT started_at, rows_rejected, status, notes
                             FROM extraction_runs ORDER BY id DESC LIMIT 1""").fetchone()
        if run:
            if str(run[2]).lower() not in {"success", "complete", "completed"}:
                alerts["extractor_failed"] = f"Latest extraction run at {run[0]} has status {run[2]}. {run[3] or ''}".strip()
            elif int(run[1] or 0) > 0:
                alerts["rejected_readings"] = f"Latest successful extraction rejected {run[1]} reading(s), at {run[0]}."

        today = now.date().isoformat()
        days = con.execute(f"""SELECT reading_date, total_energy_kwh, geyser_energy_kwh FROM daily_load_summary
                             WHERE is_complete_day = 1 AND reading_date < {sql_placeholder()}
                             ORDER BY reading_date DESC LIMIT 31""", (today,)).fetchall()
        if len(days) >= 8:
            yesterday = days[0]
            baseline_values = [float(row[1]) for row in days[1:31] if row[1] is not None]
            baseline = sum(baseline_values) / len(baseline_values) if baseline_values else 0
            consumption = float(yesterday[1] or 0)
            if baseline >= 1 and consumption >= max(15, baseline * 2):
                alerts["unusual_daily_use"] = (f"{yesterday[0]} use was {consumption:.1f} kWh, "
                                               f"over twice the {len(baseline_values)}-day baseline of {baseline:.1f} kWh/day.")
            geyser_values = [float(row[2]) for row in days[1:31] if row[2] is not None]
            geyser_baseline = sum(geyser_values) / len(geyser_values) if geyser_values else 0
            geyser_use = float(yesterday[2] or 0)
            if geyser_baseline >= 0.1 and geyser_use >= max(7, geyser_baseline * 2):
                alerts["unusual_geyser_use"] = (
                    f"{yesterday[0]} geyser use was {geyser_use:.1f} kWh, over twice the "
                    f"{len(geyser_values)}-day baseline of {geyser_baseline:.1f} kWh/day."
                )
    finally:
        con.close()
    return alerts


def deliver(title, body):
    email = EmailMessage()
    email["From"] = "hewitson.is.me@gmail.com"
    email["To"] = RECIPIENTS[0]
    email["Cc"] = RECIPIENTS[1]
    email["Subject"] = title
    email.set_content(body)
    sent = subprocess.run(["/usr/bin/msmtp", "-a", "gmail", "-t"], input=email.as_bytes(), capture_output=True)
    if sent.returncode:
        raise RuntimeError(f"Email alert failed: {sent.stderr.decode(errors='replace').strip()}")

    topic = get_ntfy_topic()
    if not topic:
        raise RuntimeError("Email sent, but NTFY_TOPIC is not configured.")
    url = topic if topic.startswith(("https://", "http://")) else f"https://ntfy.sh/{quote(topic, safe='')}"
    response = requests.post(url, data=body.encode(), headers={"Title": title, "Priority": "4", "Tags": "warning"}, timeout=10)
    response.raise_for_status()


def main():
    current = alerts_now()
    try:
        previous = json.loads(STATE.read_text())
    except (OSError, json.JSONDecodeError):
        previous = {}
    active = previous.get("active", {})
    new = {key: value for key, value in current.items() if key not in active}
    for key, detail in new.items():
        deliver(f"Solar alert: {key.replace('_', ' ')}", f"{detail}\n\nDetected {datetime.now(TZ).isoformat()}.")
        print(f"Alert sent: {key}")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"active": current, "checked_at": datetime.now(TZ).isoformat()}, indent=2) + "\n")


if __name__ == "__main__":
    main()
