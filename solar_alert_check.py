#!/usr/bin/env python3
"""Check solar collection and load anomalies, notifying once per incident."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from solar_db import connect_database, database_backend, sql_placeholder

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


def deliver_ntfy(title, body):
    topic = get_ntfy_topic()
    if not topic:
        raise RuntimeError("NTFY_TOPIC is not configured.")
    url = topic if topic.startswith(("https://", "http://")) else f"https://ntfy.sh/{quote(topic, safe='')}"
    response = requests.post(url, data=body.encode(), headers={"Title": title, "Priority": "4", "Tags": "warning"}, timeout=10)
    response.raise_for_status()


def new_summary_gaps(last_scan):
    """Find newly created >5-minute gaps that appear in Summary's top 15."""
    con = connect_database(readonly=True)
    try:
        latest = con.execute("SELECT MAX(timestamp_sast) FROM meter_readings").fetchone()[0]
        if not latest or not last_scan:
            return [], str(latest) if latest else last_scan
        if database_backend() in {"postgres", "postgresql"}:
            gap_seconds = "EXTRACT(EPOCH FROM (timestamp_sast::timestamp - previous::timestamp))"
            rounded_gap = f"ROUND(({gap_seconds})::numeric, 3)"
        else:
            gap_seconds = "(julianday(timestamp_sast) - julianday(previous)) * 86400"
            rounded_gap = f"ROUND(({gap_seconds}), 3)"
        rows = con.execute(f"""
            WITH ordered AS (
                SELECT timestamp_sast,
                       LAG(timestamp_sast) OVER (ORDER BY timestamp_sast) AS previous
                FROM meter_readings
            )
            SELECT previous, timestamp_sast, {rounded_gap} AS gap_seconds
            FROM ordered
            WHERE previous IS NOT NULL AND {gap_seconds} > 300
            ORDER BY gap_seconds DESC
            LIMIT 15
        """).fetchall()
        fresh = [
            {"previous": str(row[0]), "current": str(row[1]), "seconds": float(row[2])}
            for row in rows if str(row[1]) > str(last_scan)
        ]
        return fresh, str(latest)
    finally:
        con.close()


def current_top_three():
    """Load the current entries represented by the Solar Analysis top-three tables."""
    path = ROOT / "solar report" / "solar dashboard analysis.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None, []
    snapshot = {}
    entries = []
    for minutes, events in (data.get("rolling_averages") or {}).items():
        snapshot[str(minutes)] = []
        for event in events[:3]:
            identity = f"{event.get('start', '')}|{event.get('end', '')}"
            snapshot[str(minutes)].append(identity)
            entries.append((str(minutes), identity, event))
    return snapshot, entries


def main():
    if sys.argv[1:] == ["--test-new-alerts"]:
        deliver_ntfy(
            "TEST: New solar timestamp gap",
            "This test message simulates a new meter timestamp gap greater than five minutes. No meter data or alert state was changed.",
        )
        deliver_ntfy(
            "TEST: New solar top-three average load",
            "This test message simulates a new entry in the Solar Analysis top-three average-load tables. No analysis data or alert state was changed.",
        )
        print("Both ntfy test alerts sent.")
        return

    try:
        previous = json.loads(STATE.read_text())
    except (OSError, json.JSONDecodeError):
        previous = {}
    current = alerts_now()
    active = previous.get("active", {})
    new = {key: value for key, value in current.items() if key not in active}
    for key, detail in new.items():
        deliver(f"Solar alert: {key.replace('_', ' ')}", f"{detail}\n\nDetected {datetime.now(TZ).isoformat()}.")
        print(f"Alert sent: {key}")

    gaps, latest_gap_scan = new_summary_gaps(previous.get("last_gap_scan"))
    if gaps:
        details = "\n".join(
            f"{gap['seconds'] / 60:.1f} minutes: {gap['previous']} → {gap['current']} SAST"
            for gap in gaps
        )
        deliver_ntfy("New solar meter timestamp gap", details)
        print(f"ntfy alert sent for {len(gaps)} new timestamp gap(s).")

    top_three, entries = current_top_three()
    new_peaks = []
    if top_three is not None and "analysis_top3" in previous:
        prior_top_three = previous["analysis_top3"]
        for minutes, identity, event in entries:
            if identity not in prior_top_three.get(minutes, []):
                new_peaks.append((minutes, event))
    if new_peaks:
        details = "\n".join(
            f"{minutes}-minute average: {event.get('total_kw', 0):.3f} kW "
            f"({event.get('start')} to {event.get('end')} SAST)"
            for minutes, event in new_peaks
        )
        deliver_ntfy("New solar top-three average load", details)
        print(f"ntfy alert sent for {len(new_peaks)} new top-three load entr(y/ies).")

    STATE.parent.mkdir(parents=True, exist_ok=True)
    state = {
        "active": current,
        "checked_at": datetime.now(TZ).isoformat(),
        "last_gap_scan": latest_gap_scan,
    }
    if top_three is not None:
        state["analysis_top3"] = top_three
    elif "analysis_top3" in previous:
        state["analysis_top3"] = previous["analysis_top3"]
    STATE.write_text(json.dumps(state, indent=2) + "\n")


if __name__ == "__main__":
    main()
