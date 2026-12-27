#!/usr/bin/env python3
"""LAN-only dashboard for the household solar meter database."""

from __future__ import annotations

import configparser
import csv
import json
import math
import os
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from solar_db import connect_database, database_backend, sql_placeholder

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "solar_web"
TZ = ZoneInfo("Africa/Johannesburg")
THRESHOLD_W = 20.0


def as_float(value):
    return float(value) if value is not None else 0.0


def live_data():
    now = datetime.now(TZ)
    start = now - timedelta(hours=24)
    con = connect_database(readonly=True)
    try:
        rows = con.execute(
            f"""SELECT timestamp_sast, power_a_w, power_b_w
                FROM meter_readings
                WHERE timestamp_sast >= {sql_placeholder()}
                ORDER BY timestamp_sast""",
            (start.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds"),),
        ).fetchall()
    finally:
        con.close()

    start_minute = math.floor(start.timestamp() / 60)
    end_minute = math.floor(now.timestamp() / 60)
    minute_totals = {}
    for row in rows:
        stamp_text = str(row[0])
        if stamp_text.endswith("Z"):
            stamp_text = f"{stamp_text[:-1]}+00:00"
        stamp = datetime.fromisoformat(stamp_text)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=TZ)
        geyser = max(0.0, as_float(row[2]))
        if geyser < THRESHOLD_W:
            geyser = 0.0
        total = max(0.0, as_float(row[1]))
        minute = math.floor(stamp.timestamp() / 60)
        sums = minute_totals.setdefault(minute, [0.0, 0.0, 0])
        sums[0] += geyser
        sums[1] += max(0.0, total - geyser)
        sums[2] += 1

    # Keep an empty entry for minutes without readings so data gaps stay visible.
    points = []
    for minute in range(start_minute, end_minute + 1):
        values = minute_totals.get(minute)
        count = values[2] if values else 0
        points.append({
            "geyser": round(values[0] / count / 1000, 3) if count else None,
            "house": round(values[1] / count / 1000, 3) if count else None,
            "count": count,
        })
    return {"points": points, "updated": now.isoformat(), "start": start.isoformat()}


def day_power_data(day_text=None):
    selected = datetime.strptime(day_text, "%Y-%m-%d").date() if day_text else datetime.now(TZ).date() - timedelta(days=1)
    if selected > datetime.now(TZ).date():
        raise ValueError("The selected day is in the future.")
    start = datetime.combine(selected, datetime.min.time(), TZ)
    end = start + timedelta(days=1)
    con = connect_database(readonly=True)
    try:
        rows = con.execute(
            f"""SELECT timestamp_sast, power_a_w, power_b_w
                FROM meter_readings
                WHERE timestamp_sast >= {sql_placeholder()} AND timestamp_sast < {sql_placeholder()}
                ORDER BY timestamp_sast""",
            (
                start.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds"),
                end.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds"),
            ),
        ).fetchall()
    finally:
        con.close()

    first_minute = math.floor(start.timestamp() / 60)
    minute_totals = {}
    for row in rows:
        stamp_text = str(row[0])
        if stamp_text.endswith("Z"):
            stamp_text = f"{stamp_text[:-1]}+00:00"
        stamp = datetime.fromisoformat(stamp_text)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=TZ)
        geyser = max(0.0, as_float(row[2]))
        if geyser < THRESHOLD_W:
            geyser = 0.0
        total = max(0.0, as_float(row[1]))
        minute = math.floor(stamp.timestamp() / 60)
        sums = minute_totals.setdefault(minute, [0.0, 0.0, 0])
        sums[0] += geyser
        sums[1] += max(0.0, total - geyser)
        sums[2] += 1

    points = []
    for minute in range(first_minute, first_minute + 1440):
        values = minute_totals.get(minute)
        count = values[2] if values else 0
        points.append({
            "geyser": round(values[0] / count / 1000, 3) if count else None,
            "house": round(values[1] / count / 1000, 3) if count else None,
            "count": count,
        })
    return {"date": selected.isoformat(), "points": points, "start": start.isoformat(), "end": end.isoformat()}


def daily_data(month=None):
    con = connect_database(readonly=True)
    try:
        dates = con.execute("SELECT DISTINCT reading_date FROM daily_load_summary ORDER BY reading_date").fetchall()
        months = sorted({str(row[0])[:7] for row in dates})
        if not month:
            month = months[-1] if months else datetime.now(TZ).strftime("%Y-%m")
        # Date strings sort lexically; use an exclusive first day of next month.
        year, mon = map(int, month.split("-"))
        next_month = f"{year + (mon == 12):04d}-{1 if mon == 12 else mon + 1:02d}-01"
        rows = con.execute(
            f"""SELECT reading_date, total_energy_kwh, geyser_energy_kwh,
                       non_geyser_energy_kwh, is_complete_day
                FROM daily_load_summary
                WHERE reading_date >= {sql_placeholder()} AND reading_date < {sql_placeholder()}
                ORDER BY reading_date""",
            (f"{month}-01", next_month),
        ).fetchall()
        today_sast = datetime.now(TZ).date().isoformat()
        rows = [row for row in rows if str(row[0]) < today_sast]
        monthly_rows = con.execute(
            """SELECT substr(reading_date, 1, 7) AS month,
                      SUM(total_energy_kwh), SUM(geyser_energy_kwh),
                      SUM(non_geyser_energy_kwh), COUNT(*), SUM(is_complete_day)
               FROM daily_load_summary GROUP BY substr(reading_date, 1, 7) ORDER BY month"""
        ).fetchall()
    finally:
        con.close()
    return {
        "month": month,
        "months": months,
        "days": [{"date": str(r[0]), "total": as_float(r[1]), "geyser": as_float(r[2]),
                  "house": as_float(r[3]), "complete": bool(r[4])} for r in rows],
        "monthly": [{"month": str(r[0]), "total": as_float(r[1]), "geyser": as_float(r[2]),
                     "house": as_float(r[3]), "days": int(r[4]), "complete_days": int(r[5])} for r in monthly_rows],
    }


def summary_data():
    con = connect_database(readonly=True)
    try:
        coverage = con.execute(
            "SELECT MIN(timestamp_sast), MAX(timestamp_sast), COUNT(*) FROM meter_readings"
        ).fetchone()
        daily = con.execute(
            """SELECT reading_date, total_energy_kwh, geyser_energy_kwh,
                      non_geyser_energy_kwh, peak_total_power_w, peak_non_geyser_power_w,
                      is_complete_day
               FROM daily_load_summary ORDER BY reading_date"""
        ).fetchall()
        if database_backend() in {"postgres", "postgresql"}:
            gap_seconds = (
                "EXTRACT(EPOCH FROM "
                "(timestamp_sast::timestamp - previous::timestamp))"
            )
            rounded_gap = f"ROUND(({gap_seconds})::numeric, 3)"
        else:
            gap_seconds = "(julianday(timestamp_sast) - julianday(previous)) * 86400"
            rounded_gap = f"ROUND(({gap_seconds}), 3)"
        timestamp_gaps = con.execute(f"""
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
        recent_start = (datetime.now(TZ).date() - timedelta(days=13)).isoformat()
        coverage_rows = con.execute(f"""
            SELECT reading_date, COUNT(*), MIN(timestamp_sast), MAX(timestamp_sast)
            FROM meter_readings
            WHERE reading_date >= {sql_placeholder()}
            GROUP BY reading_date ORDER BY reading_date
        """, (recent_start,)).fetchall()
        coverage_by_date = {str(row[0]): row for row in coverage_rows}
        recent_reading_count = sum(int(row[1]) for row in coverage_rows)
        recent_coverage = []
        for offset in range(9, 14):
            day = (datetime.fromisoformat(recent_start).date() + timedelta(days=offset)).isoformat()
            row = coverage_by_date.get(day)
            recent_coverage.append({
                "date": day,
                "readings": int(row[1]) if row else 0,
                "first": str(row[2]) if row else None,
                "last": str(row[3]) if row else None,
            })
        extraction_runs = con.execute("""
            SELECT source_file, started_at, completed_at, rows_read, rows_inserted,
                   rows_updated, rows_rejected, status, notes
            FROM extraction_runs ORDER BY id DESC LIMIT 5
        """).fetchall()
    finally:
        con.close()
    complete = [r for r in daily if bool(r[6])]
    yesterday_date = (datetime.now(TZ).date() - timedelta(days=1)).isoformat()
    yesterday_row = next((r for r in daily if str(r[0]) == yesterday_date), None)
    baseline_rows = [r for r in daily if bool(r[6]) and str(r[0]) < yesterday_date][-30:]
    recent_baseline = (
        sum(as_float(r[1]) for r in baseline_rows) / len(baseline_rows)
        if baseline_rows else None
    )
    total = sum(as_float(r[1]) for r in complete)
    geyser = sum(as_float(r[2]) for r in complete)
    house = sum(as_float(r[3]) for r in complete)
    n = len(complete)
    peak_total = max(daily, key=lambda r: as_float(r[4]), default=None)
    peak_house = max(daily, key=lambda r: as_float(r[5]), default=None)
    return {
        "yesterday_date": yesterday_date,
        "yesterday_has_data": yesterday_row is not None,
        "yesterday_complete": bool(yesterday_row[6]) if yesterday_row else False,
        "yesterday_total_kwh": as_float(yesterday_row[1]) if yesterday_row else None,
        "yesterday_geyser_kwh": as_float(yesterday_row[2]) if yesterday_row else None,
        "yesterday_house_kwh": as_float(yesterday_row[3]) if yesterday_row else None,
        "recent_baseline_kwh": recent_baseline,
        "recent_baseline_days": len(baseline_rows),
        "yesterday_vs_baseline_pct": (
            100 * (as_float(yesterday_row[1]) - recent_baseline) / recent_baseline
            if yesterday_row and bool(yesterday_row[6]) and len(baseline_rows) >= 7 and recent_baseline else None
        ),
        "complete_days": n,
        "avg_total_kwh": total / n if n else 0,
        "avg_geyser_kwh": geyser / n if n else 0,
        "avg_house_kwh": house / n if n else 0,
        "geyser_share_pct": 100 * geyser / total if total else 0,
        "peak_total_w": as_float(peak_total[4]) if peak_total else 0,
        "peak_total_date": str(peak_total[0]) if peak_total else None,
        "peak_house_w": as_float(peak_house[5]) if peak_house else 0,
        "peak_house_date": str(peak_house[0]) if peak_house else None,
        "first_reading": str(coverage[0]) if coverage and coverage[0] else None,
        "latest_reading": str(coverage[1]) if coverage and coverage[1] else None,
        "reading_count": int(coverage[2]) if coverage else 0,
        "timestamp_gaps": [
            {"previous": str(row[0]), "current": str(row[1]), "gap_seconds": float(row[2])}
            for row in timestamp_gaps
        ],
        "recent_coverage": recent_coverage,
        "recent_reading_count": recent_reading_count,
        "extraction_runs": [
            {"source": str(row[0]), "started_at": str(row[1]), "completed_at": str(row[2]) if row[2] else None,
             "rows_read": row[3], "inserted": row[4], "updated": row[5], "rejected": row[6],
             "status": str(row[7]), "notes": str(row[8] or "")}
            for row in extraction_runs
        ],
        "generated_at": datetime.now(TZ).isoformat(),
    }


def outage_data():
    output_dir = ROOT / "solar report" / "outage simulation"
    candidates = sorted(output_dir.glob("pvgis * outage windows - full battery.csv"))
    if not candidates:
        raise FileNotFoundError(
            "Outage simulation data is missing. Run ./.venv/bin/python "
            "solar_outage_simulation.py --year 2023."
        )
    csv_path = candidates[-1]
    year = int(csv_path.name.split()[1])
    with csv_path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    grouped = {}
    for row in rows:
        duration = int(row["duration_days"])
        grouped.setdefault(duration, []).append(row)
    worst = {}
    for duration in (1, 2, 3):
        ranked = sorted(
            grouped.get(duration, []),
            key=lambda r: (
                float(r["unserved_house_kwh"]),
                -float(r["min_soc_kwh"]),
                -float(r["geyser_heated_kwh"]),
            ),
            reverse=True,
        )
        worst[str(duration)] = [
            {
                "rank": index,
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                **{
                    key: float(row[key])
                    for key in (
                        "start_soc_kwh", "end_soc_kwh", "min_soc_kwh",
                        "pv_kwh", "house_load_kwh", "geyser_required_kwh",
                        "geyser_heated_kwh", "battery_discharge_kwh",
                        "unserved_house_kwh",
                    )
                },
                "projected_total_load_kwh": (
                    float(row["house_load_kwh"])
                    + float(row["geyser_required_kwh"])
                ),
                "reserve_reached": row["reserve_reached"].lower() == "true",
                "reserve_reached_at": row["reserve_reached_at"],
            }
            for index, row in enumerate(ranked[:3], start=1)
        ]

    base = {}
    pvgis_path = ROOT / "solar report" / "pvgis" / f"pvgis {year} dashboard.json"
    if pvgis_path.exists():
        base = json.loads(pvgis_path.read_text()).get("base_info", {})
    config = configparser.ConfigParser()
    config.read(ROOT / "config.ini")
    solar = config["solar"] if config.has_section("solar") else {}
    battery_kwh = max(
        (float(row["start_soc_kwh"]) for row in rows),
        default=float(solar.get("battery_usable_kwh", 15.0)),
    )
    base_info = {
        "location": base.get("location", "PVGIS historical weather profile"),
        "pv_total_kwp": base.get(
            "pv_total_kwp",
            float(solar.get("pv_east_kwp", 0.0)) + float(solar.get("pv_west_kwp", 0.0)),
        ),
        "inverter_kw": base.get("inverter_kw", float(solar.get("inverter_kw", 0.0))),
        "battery_usable_kwh": battery_kwh,
        "battery_reserve_pct": base.get(
            "battery_reserve_pct", float(solar.get("battery_reserve_percent", 20.0))
        ),
        "starting_charge": "Full battery (100%)",
        "load_model": "daily_load_projection + measured hourly household load shape",
        "geyser_strategy": "PV surplus only after the battery is full",
        "year": year,
        "generated_at": datetime.fromtimestamp(csv_path.stat().st_mtime, TZ).isoformat(),
    }
    return {"year": year, "generated_at": base_info["generated_at"], "base_info": base_info, "worst_periods": worst}


def battery_sensitivity_data():
    path = ROOT / "solar report" / "battery sensitivity" / "battery sensitivity 2023.csv"
    if not path.is_file():
        raise FileNotFoundError(
            "Battery sensitivity data is missing. Run ./.venv/bin/python "
            "solar_battery_sensitivity.py --year 2023."
        )

    numeric_fields = (
        "battery_kwh", "annual_pv_kwh", "annual_load_kwh", "annual_aircon_kwh",
        "annual_grid_kwh", "annual_curtailed_kwh", "annual_battery_charge_kwh",
        "annual_battery_discharge_kwh", "annual_pv_direct_kwh",
        "annual_pv_to_geyser_kwh", "june_pv_kwh", "june_grid_kwh",
        "june_curtailed_kwh", "min_soc_kwh", "max_soc_kwh",
        "worst_14d_grid_kwh", "worst_14d_min_soc_kwh",
    )
    with path.open(newline="", encoding="utf-8") as handle:
        source_rows = list(csv.DictReader(handle))
    if not source_rows:
        raise ValueError("Battery sensitivity CSV contains no scenarios.")

    cases = []
    for source in source_rows:
        row = dict(source)
        for field in numeric_fields:
            value = row.get(field, "")
            row[field] = float(value) if value not in (None, "") else None
        cases.append(row)
    cases.sort(key=lambda row: row["battery_kwh"])

    baseline_capacity = cases[0]["battery_kwh"]
    baseline_grid = cases[0]["annual_grid_kwh"]
    for row in cases:
        added_capacity = row["battery_kwh"] - baseline_capacity
        row["annual_grid_saved_kwh"] = baseline_grid - row["annual_grid_kwh"]
        row["grid_saved_per_added_kwh"] = (
            row["annual_grid_saved_kwh"] / added_capacity
            if added_capacity > 0 else None
        )

    return {
        "year": 2023,
        "generated_at": datetime.fromtimestamp(path.stat().st_mtime, TZ).isoformat(),
        "baseline_battery_kwh": baseline_capacity,
        "aircon_included": bool(cases[0].get("annual_aircon_kwh") or 0),
        "aircon_kwh": cases[0].get("annual_aircon_kwh") or 0.0,
        "cases": cases,
    }


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/live":
                self.send_json(live_data())
            elif parsed.path == "/api/day-power":
                day_text = parse_qs(parsed.query).get("date", [None])[0]
                try:
                    self.send_json(day_power_data(day_text))
                except ValueError as exc:
                    self.send_json({"error": str(exc)}, 400)
            elif parsed.path == "/api/usage":
                month = parse_qs(parsed.query).get("month", [None])[0]
                self.send_json(daily_data(month))
            elif parsed.path == "/api/summary":
                self.send_json(summary_data())
            elif parsed.path == "/api/analysis":
                path = ROOT / "solar report" / "solar dashboard analysis.json"
                if not path.exists():
                    self.send_json({"error": "Solar analysis data has not been generated yet. Run solar_report.py."}, 503)
                else:
                    self.send_json(json.loads(path.read_text()))
            elif parsed.path == "/api/pvgis":
                path = ROOT / "solar report" / "pvgis" / "pvgis 2023 dashboard.json"
                if not path.exists():
                    self.send_json({"error": "PVGIS dashboard data is missing. Run solar_pvgis_simulation.py --year 2023."}, 503)
                else:
                    self.send_json(json.loads(path.read_text()))
            elif parsed.path == "/api/pvgis/sankey":
                data_path = ROOT / "solar report" / "pvgis" / "pvgis 2023 dashboard.json"
                if not data_path.exists():
                    self.send_json({"error": "PVGIS dashboard data is missing. Run solar_pvgis_simulation.py --year 2023."}, 503)
                else:
                    data = json.loads(data_path.read_text())
                    image_path = ROOT / "solar report" / "pvgis" / Path(data["sankey_file"]).name
                    self.send_file(image_path, "image/png")
            elif parsed.path == "/api/outage":
                self.send_json(outage_data())
            elif parsed.path == "/api/battery-sensitivity":
                self.send_json(battery_sensitivity_data())
            elif parsed.path == "/" or parsed.path == "/index.html":
                self.send_file(WEB / "index.html", "text/html; charset=utf-8")
            elif parsed.path in ("/style.css", "/app.js", "/battery.js"):
                name = parsed.path.lstrip("/")
                mime = "text/css; charset=utf-8" if name.endswith("css") else "text/javascript; charset=utf-8"
                self.send_file(WEB / name, mime)
            else:
                self.send_error(404)
        except Exception as exc:  # noqa: BLE001 - keep request threads alive and return JSON errors.
            self.send_json({"error": str(exc)}, 500)

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, mime):
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")


if __name__ == "__main__":
    host = os.environ.get("SOLAR_WEB_HOST", "0.0.0.0")
    port = int(os.environ.get("SOLAR_WEB_PORT", "8080"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Solar dashboard listening on http://{host}:{port}")
    server.serve_forever()
