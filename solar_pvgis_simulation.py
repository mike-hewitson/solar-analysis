#!/usr/bin/env python3
"""
Solar PVGIS Hermanus simulation

Downloads one historical year of hourly PVGIS production for:
  - 3.5 kWp east-facing, 22 degree tilt
  - 3.5 kWp west-facing, 22 degree tilt

Then combines that PV profile with the daily household-load projection
stored in solar_meter.db. The projection is mapped by month/day onto the
selected PVGIS year, while the measured complete day's hourly load shape is
retained.

The measured geyser energy is preserved each day and shifted into the
09:00-16:00 solar window, prioritising hours with PV surplus after
non-geyser household demand. Remaining geyser energy is placed within
the same window at up to the configured maximum geyser power.

This is an energy model, not a thermal tank/thermostat model.

Requires: Python 3.9+ and requests.
No pandas or other third-party package is required.
"""

import argparse
import calendar
import configparser
import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, PathPatch
from matplotlib.path import Path as MplPath

from solar_db import connect_database


SCRIPT_DIR = Path(__file__).resolve().parent
PVGIS_URL = "https://re.jrc.ec.europa.eu/api/v5_3/seriescalc"
LAT = -34.42
LON = 19.24
TZ = ZoneInfo("Africa/Johannesburg")

TILT = 22
LOSS_PCT = 14
PVTECH = "crystSi"
BATTERY_EFF = 0.95

GEYSER_START = 9
GEYSER_END = 16       # exclusive


def load_config():
    config = configparser.ConfigParser()
    config_path = SCRIPT_DIR / "config.ini"
    if not config_path.exists():
        raise FileNotFoundError(
            f"config.ini not found: {config_path}"
        )
    config.read(config_path)
    return config


def load_solar_defaults(config):
    required = (
        "pv_east_kwp",
        "pv_west_kwp",
        "inverter_kw",
        "battery_usable_kwh",
        "battery_reserve_percent",
        "geyser_max_kw",
    )
    missing = [key for key in required if not config.has_option("solar", key)]
    if missing:
        raise KeyError(
            "Missing [solar] setting(s) in config.ini: " + ", ".join(missing)
        )

    return {
        "east_kwp": config.getfloat("solar", "pv_east_kwp"),
        "west_kwp": config.getfloat("solar", "pv_west_kwp"),
        "inverter_kw": config.getfloat("solar", "inverter_kw"),
        "battery_kwh": config.getfloat("solar", "battery_usable_kwh"),
        "reserve_frac": config.getfloat("solar", "battery_reserve_percent") / 100.0,
        "geyser_max_kw": config.getfloat("solar", "geyser_max_kw"),
    }


def load_db_path(config):
    db_path = config.get("database", "path", fallback="solar_meter.db")
    path = Path(db_path).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parent / path
    return path

# Household load is supplied by the daily_load_projection table created
# by solar_usage_projection.py. The PVGIS simulation maps the projection's
# month/day onto the selected historical PVGIS year.
PROJECTION_TABLE = "daily_load_projection"


def parse_args(solar_defaults):
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, default=2023,
                   help="Historical PVGIS year to simulate (default 2023)")
    p.add_argument("--db", default=None,
                   help="SQLite database path when SQLite is configured")
    p.add_argument("--pv-cache", default=None,
                   help="Optional directory for cached PVGIS JSON files")
    p.add_argument("--output-dir", default="solar report/pvgis",
                   help="Output directory")
    p.add_argument("--battery-kwh", type=float, default=solar_defaults["battery_kwh"])
    p.add_argument("--reserve", type=float, default=solar_defaults["reserve_frac"],
                   help="Battery reserve fraction, e.g. 0.20")
    p.add_argument("--inverter-kw", type=float, default=solar_defaults["inverter_kw"])
    p.add_argument("--geyser-start", type=int, default=GEYSER_START)
    p.add_argument("--geyser-end", type=int, default=GEYSER_END)
    p.add_argument(
        "--geyser-max-kw", type=float, default=solar_defaults["geyser_max_kw"],
        help="Maximum geyser power in kW (default: [solar] geyser_max_kw from config.ini).",
    )
    p.add_argument("--geyser-load-shed-kw", type=float, default=None,
                   help="Shed/defer geyser whenever total inverter load would exceed this kW")
    p.add_argument("--geyser-restart-kw", type=float, default=None,
                   help="Restart threshold for hysteresis; defaults to load-shed threshold")
    p.add_argument("--geyser-min-soc", type=float, default=0.20,
                   help="Minimum battery SOC fraction at which geyser may run from battery")
    p.add_argument("--geyser-pv-surplus-only", action="store_true",
                   help="Only run geyser when PV can cover non-geyser load plus geyser load")
    p.add_argument("--include-aircon", dest="include_aircon", action="store_true",
                   help="Include the hourly air-conditioning profile (the default)")
    p.add_argument("--no-aircon", dest="include_aircon", action="store_false",
                   help="Disable the hourly air-conditioning profile")
    p.set_defaults(include_aircon=True)
    p.add_argument("--aircon-csv", default=None,
                   help="CSV air-conditioning hourly profile; defaults to sandbaai_ac_hourly_profile_2025.csv beside this script")
    p.add_argument("--no-download", action="store_true",
                   help="Use cached PVGIS files only")
    return p.parse_args()


def pvgis_params(peakpower, aspect, year):
    return {
        "lat": LAT,
        "lon": LON,
        "startyear": year,
        "endyear": year,
        "pvcalculation": 1,
        "peakpower": peakpower,
        "angle": TILT,
        "aspect": aspect,              # PVGIS: -90 east, +90 west
        "loss": LOSS_PCT,
        "pvtechchoice": PVTECH,
        "mountingplace": "free",
        "usehorizon": 1,
        "outputformat": "json",
        "browser": 0,
    }


def fetch_pvgis(peakpower, aspect, year, cache_dir, no_download=False):
    name = f"pvgis_{year}_{'east' if aspect < 0 else 'west'}_{peakpower:.1f}kwp.json"
    path = cache_dir / name

    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            return json.load(f), path, True

    if no_download:
        raise FileNotFoundError(
            f"PVGIS cache file not found: {path}\n"
            f"Run once without --no-download to download it."
        )

    params = pvgis_params(peakpower, aspect, year)
    print(f"Downloading PVGIS {year} {'east' if aspect < 0 else 'west'} data...")
    r = requests.get(PVGIS_URL, params=params, timeout=90)
    if not r.ok:
        try:
            msg = r.json().get("message", r.text)
        except Exception:
            msg = r.text
        raise RuntimeError(f"PVGIS request failed ({r.status_code}): {msg}")
    data = r.json()
    cache_dir.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f)
    return data, path, False


def build_pv_profile(year, solar_defaults, cache_dir, no_download=False):
    """Fetch both roof orientations and return PV by South African local hour."""
    east_data, east_path, east_cached = fetch_pvgis(
        solar_defaults["east_kwp"], -90, year, cache_dir, no_download
    )
    west_data, west_path, west_cached = fetch_pvgis(
        solar_defaults["west_kwp"], 90, year, cache_dir, no_download
    )
    east = pvgis_hourly(east_data)
    west = pvgis_hourly(west_data)
    pv_by_local_hour = {
        (ts.date(), ts.hour): power + west.get(ts, 0.0)
        for ts, power in east.items()
    }
    return pv_by_local_hour, (east_path, east_cached), (west_path, west_cached)


def pvgis_hourly(data):
    rows = data["outputs"]["hourly"]
    out = {}
    for row in rows:
        ts = datetime.strptime(row["time"], "%Y%m%d:%H%M").replace(
            tzinfo=ZoneInfo("UTC")
        ).astimezone(TZ)
        # P is average PV power for the hour, in W.
        out[ts] = max(0.0, float(row.get("P", 0.0))) / 1000.0
    return out


def load_complete_measured_day(db_path):
    conn = connect_database(db_path, named_rows=True)

    rows = conn.execute("""
        SELECT timestamp_sast, reading_date, power_a_w, power_b_w
        FROM meter_readings
        ORDER BY timestamp_sast
    """).fetchall()
    conn.close()

    by_date = defaultdict(list)
    for r in rows:
        by_date[r["reading_date"]].append(r)

    candidates = []
    for d, rs in by_date.items():
        if len(rs) < 1000:
            continue
        first = datetime.fromisoformat(rs[0]["timestamp_sast"])
        last = datetime.fromisoformat(rs[-1]["timestamp_sast"])
        if first.time() <= datetime.strptime("00:05", "%H:%M").time() and \
           last.time() >= datetime.strptime("23:55", "%H:%M").time():
            candidates.append((d, rs))

    if not candidates:
        raise RuntimeError("No complete measured day was found in meter_readings.")

    date_str, rs = sorted(candidates, key=lambda x: x[0])[-1]
    threshold = 20.0

    # Build hourly energy by splitting each valid trapezoidal interval at hour boundaries.
    hourly_total = defaultdict(float)
    hourly_geyser = defaultdict(float)

    parsed = []
    for r in rs:
        ts = datetime.fromisoformat(r["timestamp_sast"])
        a = float(r["power_a_w"] or 0.0)
        b = float(r["power_b_w"] or 0.0)
        b = max(0.0, b)
        if b < threshold:
            b = 0.0
        a = max(0.0, a)
        parsed.append((ts, a, b))

    for i in range(len(parsed) - 1):
        t0, a0, b0 = parsed[i]
        t1, a1, b1 = parsed[i + 1]
        dt = (t1 - t0).total_seconds()
        if dt <= 0 or dt > 300:
            continue

        # Linear/trapezoidal integration, split over hour boundaries.
        cur = t0
        while cur < t1:
            hour_start = cur.replace(minute=0, second=0, microsecond=0)
            hour_end = hour_start + timedelta(hours=1)
            seg_end = min(t1, hour_end)
            f0 = (cur - t0).total_seconds() / dt
            f1 = (seg_end - t0).total_seconds() / dt

            aa0 = a0 + (a1 - a0) * f0
            aa1 = a0 + (a1 - a0) * f1
            bb0 = b0 + (b1 - b0) * f0
            bb1 = b0 + (b1 - b0) * f1

            seg_hours = (seg_end - cur).total_seconds() / 3600.0
            total_kwh = ((aa0 + aa1) / 2.0) / 1000.0 * seg_hours
            geyser_kwh = ((bb0 + bb1) / 2.0) / 1000.0 * seg_hours

            h = hour_start.hour
            hourly_total[h] += total_kwh
            hourly_geyser[h] += geyser_kwh
            cur = seg_end

    hourly_non_geyser = {
        h: max(0.0, hourly_total[h] - hourly_geyser[h])
        for h in range(24)
    }

    total = sum(hourly_total.values())
    geyser = sum(hourly_geyser.values())

    return {
        "date": date_str,
        "hourly_total": dict(hourly_total),
        "hourly_geyser": dict(hourly_geyser),
        "hourly_non_geyser": hourly_non_geyser,
        "total_kwh": total,
        "geyser_kwh": geyser,
        "non_geyser_kwh": sum(hourly_non_geyser.values()),
    }


def schedule_geyser(load, pv, geyser_energy, start_hour, end_hour, max_kw):
    scheduled = {h: 0.0 for h in range(24)}
    remaining = geyser_energy

    candidates = list(range(start_hour, end_hour))
    # First use hours where PV exceeds non-geyser load.
    candidates.sort(
        key=lambda h: max(0.0, pv.get(h, 0.0) - load.get(h, 0.0)),
        reverse=True,
    )

    for h in candidates:
        if remaining <= 1e-9:
            break
        surplus = max(0.0, pv.get(h, 0.0) - load.get(h, 0.0))
        amount = min(remaining, max_kw, surplus)
        scheduled[h] += amount
        remaining -= amount

    # Preserve measured daily geyser energy. Any remaining energy is scheduled
    # at the same maximum power within the solar window, favouring higher PV.
    for h in candidates:
        if remaining <= 1e-9:
            break
        room = max_kw - scheduled[h]
        if room <= 0:
            continue
        amount = min(remaining, room)
        scheduled[h] += amount
        remaining -= amount

    if remaining > 1e-6:
        raise RuntimeError(
            f"Geyser energy {geyser_energy:.3f} kWh cannot fit into "
            f"{start_hour:02d}:00-{end_hour:02d}:00 at {max_kw:.2f} kW."
        )
    return scheduled


def load_daily_projection(db_path):
    """
    Load the full daily household projection generated by
    solar_usage_projection.py.

    The simulation year may differ from the projection year, so the
    projection is indexed by month/day.
    """
    with connect_database(db_path, named_rows=True) as conn:
        rows = conn.execute(f"""
            SELECT projection_date, month, day, scaling_factor,
                   total_energy_kwh, geyser_energy_kwh, non_geyser_energy_kwh
            FROM {PROJECTION_TABLE}
            ORDER BY projection_date
        """).fetchall()

    if not rows:
        raise RuntimeError(
            f"No rows found in {PROJECTION_TABLE}. "
            "Run solar_usage_projection.py first."
        )

    projection = {}
    for row in rows:
        projection[(int(row["month"]), int(row["day"]))] = {
            "date": row["projection_date"],
            "scaling_factor": float(row["scaling_factor"]),
            "total_kwh": float(row["total_energy_kwh"]),
            "geyser_kwh": float(row["geyser_energy_kwh"]),
            "non_geyser_kwh": float(row["non_geyser_energy_kwh"]),
        }

    # The projection should contain every day of its source year.
    missing = [
        (month, day)
        for month in range(1, 13)
        for day in range(1, calendar.monthrange(2026, month)[1] + 1)
        if (month, day) not in projection
    ]
    if missing:
        raise RuntimeError(
            f"{PROJECTION_TABLE} is missing {len(missing)} calendar day(s), "
            f"for example {missing[:5]}. Run solar_usage_projection.py again."
        )

    return projection


def load_aircon_profile(csv_path, simulation_year):
    """Read hourly AC kW from the exported CSV and map month/day/hour to simulation year.

    CSV expected to contain a timestamp column named 'time' and a power column
    named 'ac_kw' (the exported Sandbaai profile format). Values represent the
    average AC kW during that hour, therefore numerically equal hourly kWh.
    """
    profile = {}
    with Path(csv_path).expanduser().open("r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "time" not in reader.fieldnames or "ac_kw" not in reader.fieldnames:
            raise ValueError(
                f"Aircon CSV must contain 'time' and 'ac_kw' columns. Found: {reader.fieldnames}"
            )
        for row in reader:
            ts = datetime.fromisoformat(row["time"])
            # Match the historical weather/solar simulation by month, day and hour.
            # Ignore Feb 29 if the source profile is leap-year but target isn't.
            try:
                mapped_date = datetime(simulation_year, ts.month, ts.day).date()
            except ValueError:
                continue
            kw = float(row["ac_kw"])
            if kw < 0:
                raise ValueError(f"Negative AC load in CSV at {row['time']}: {kw}")
            profile[(mapped_date, ts.hour)] = kw

    if not profile:
        raise ValueError(f"No hourly AC values loaded from {csv_path}")
    return profile


def simulate_year(pv_by_local_hour, load_profile, daily_projection, args, year):
    start_soc = args.battery_kwh
    reserve_kwh = args.battery_kwh * args.reserve
    min_geyser_soc_kwh = args.battery_kwh * args.geyser_min_soc
    shed_threshold = args.geyser_load_shed_kw
    restart_threshold = (args.geyser_restart_kw if args.geyser_restart_kw is not None
                         else shed_threshold)

    daily = []
    annual = defaultdict(float)
    monthly = defaultdict(lambda: defaultdict(float))
    min_soc = start_soc
    max_soc = start_soc

    year_start = datetime(year, 1, 1).date()
    year_end = datetime(year, 12, 31).date()
    dates = sorted({d for d, h in pv_by_local_hour if year_start <= d <= year_end})
    aircon_profile = getattr(args, "aircon_profile", {}) or {}

    for day in dates:
        pv = {h: pv_by_local_hour.get((day, h), 0.0) for h in range(24)}
        projected = daily_projection[(day.month, day.day)]
        if load_profile["non_geyser_kwh"] <= 0:
            raise RuntimeError("Measured non-geyser daily energy is zero; cannot scale the hourly profile.")

        non_geyser_scale = projected["non_geyser_kwh"] / load_profile["non_geyser_kwh"]
        non_geyser = {h: v * non_geyser_scale for h, v in load_profile["hourly_non_geyser"].items()}
        geyser_target = projected["geyser_kwh"]
        aircon = {h: aircon_profile.get((day, h), 0.0) for h in range(24)}

        # Build the geyser schedule. In the controlled modes this is a daily
        # dispatch problem: use PV-surplus hours first, but never schedule the
        # geyser above the configured inverter-load threshold. If the battery
        # is already below the configured SOC threshold, the geyser is only
        # allowed when PV covers the load (or when control is disabled).
        geyser_sched = {h: 0.0 for h in range(24)}
        remaining_geyser = geyser_target
        shed_events = 0
        shed_hours = 0.0
        control_hours = 0.0

        candidates = list(range(args.geyser_start, args.geyser_end))
        candidates.sort(key=lambda h: max(0.0, pv[h] - non_geyser.get(h, 0.0)), reverse=True)

        if shed_threshold is None:
            baseline_load = {
                h: non_geyser.get(h, 0.0) + aircon[h] for h in range(24)
            }
            geyser_sched = schedule_geyser(
                baseline_load, pv, geyser_target,
                args.geyser_start, args.geyser_end, args.geyser_max_kw
            )
        else:
            # Greedy allocation to the best PV-surplus hours. This preserves
            # the daily energy target where the system has sufficient capacity;
            # any unallocated energy is explicitly reported as shed/deferred.
            for h in candidates:
                if remaining_geyser <= 1e-9:
                    break
                base = non_geyser.get(h, 0.0) + aircon[h]
                max_by_inverter = max(0.0, shed_threshold - base)
                allowed = min(args.geyser_max_kw, max_by_inverter)
                if args.geyser_pv_surplus_only:
                    allowed = min(allowed, max(0.0, pv[h] - base))
                amount = min(remaining_geyser, allowed)
                if amount > 1e-9:
                    geyser_sched[h] = amount
                    remaining_geyser -= amount
                    control_hours += 1.0

        total_load = {
            h: non_geyser.get(h, 0.0) + geyser_sched[h] + aircon[h]
            for h in range(24)
        }

        day_pv = sum(pv.values())
        day_load = sum(total_load.values())
        day_geyser = sum(geyser_sched.values())
        day_aircon = sum(aircon.values())
        geyser_shed = max(0.0, geyser_target - day_geyser)

        pv_direct = pv_to_geyser = pv_to_aircon = 0.0
        charge_input = discharge_output = 0.0
        battery_to_household = battery_to_geyser = battery_to_aircon = 0.0
        grid_to_household = grid_to_geyser = grid_to_aircon = 0.0
        grid = curtailed = 0.0
        peak_load = peak_grid = 0.0
        peak_inverter_load = 0.0

        # If controlled geyser operation is requested, enforce battery-SOC
        # protection dynamically during the hourly dispatch. If an hour was
        # scheduled while SOC later proves too low, the geyser is shed for that
        # hour and the energy becomes unmet rather than silently drawing the
        # battery below the requested operating threshold.
        actual_geyser = {h: geyser_sched[h] for h in range(24)}
        soc_shed = 0.0

        for h in range(24):
            p = pv[h]
            non_h = non_geyser.get(h, 0.0)
            geyser_h = actual_geyser[h]

            if shed_threshold is not None and geyser_h > 0:
                if start_soc < min_geyser_soc_kwh and p <= non_h + geyser_h + 1e-9:
                    actual_geyser[h] = 0.0
                    soc_shed += geyser_h
                    geyser_h = 0.0

            aircon_h = aircon[h]
            load = non_h + geyser_h + aircon_h
            peak_load = max(peak_load, load)
            peak_inverter_load = max(peak_inverter_load, load)

            # Allocate PV to household, then geyser, then aircon, then battery.
            direct_non = min(non_h, p)
            remaining_pv = max(0.0, p - direct_non)
            direct_geyser = min(geyser_h, remaining_pv)
            remaining_pv = max(0.0, remaining_pv - direct_geyser)
            direct_aircon = min(aircon_h, remaining_pv)
            remaining_pv = max(0.0, remaining_pv - direct_aircon)

            remaining_non = max(0.0, non_h - direct_non)
            remaining_geyser = max(0.0, geyser_h - direct_geyser)
            remaining_aircon = max(0.0, aircon_h - direct_aircon)
            remaining_load = remaining_non + remaining_geyser + remaining_aircon

            pv_direct += direct_non + direct_geyser + direct_aircon
            pv_to_geyser += direct_geyser
            pv_to_aircon += direct_aircon

            battery_to_non_h = battery_to_geyser_h = battery_to_aircon_h = 0.0
            grid_to_non_h = grid_to_geyser_h = grid_to_aircon_h = 0.0

            if remaining_pv > 0:
                room = max(0.0, args.battery_kwh - start_soc)
                charge_input_h = min(remaining_pv, room / BATTERY_EFF)
                start_soc += charge_input_h * BATTERY_EFF
                charge_input += charge_input_h
                curtailed += max(0.0, remaining_pv - charge_input_h)
            elif remaining_load > 0:
                available = max(0.0, start_soc - reserve_kwh)
                battery_draw = min(remaining_load / BATTERY_EFF, available)
                start_soc -= battery_draw
                delivered = battery_draw * BATTERY_EFF
                discharge_output += delivered

                battery_to_non_h = min(remaining_non, delivered)
                delivered_left = max(0.0, delivered - battery_to_non_h)
                battery_to_geyser_h = min(remaining_geyser, delivered_left)
                delivered_left = max(0.0, delivered_left - battery_to_geyser_h)
                battery_to_aircon_h = min(remaining_aircon, delivered_left)

                remaining_non -= battery_to_non_h
                remaining_geyser -= battery_to_geyser_h
                remaining_aircon -= battery_to_aircon_h
                remaining = max(0.0, remaining_non + remaining_geyser + remaining_aircon)
                if remaining > 0:
                    grid_to_non_h = min(remaining_non, remaining)
                    remaining -= grid_to_non_h
                    grid_to_geyser_h = min(remaining_geyser, remaining)
                    remaining -= grid_to_geyser_h
                    grid_to_aircon_h = min(remaining_aircon, remaining)
                    grid += grid_to_non_h + grid_to_geyser_h + grid_to_aircon_h
                    peak_grid = max(peak_grid, grid_to_non_h + grid_to_geyser_h + grid_to_aircon_h)

            battery_to_household += battery_to_non_h
            battery_to_geyser += battery_to_geyser_h
            battery_to_aircon += battery_to_aircon_h
            grid_to_household += grid_to_non_h
            grid_to_geyser += grid_to_geyser_h
            grid_to_aircon += grid_to_aircon_h
            min_soc = min(min_soc, start_soc)
            max_soc = max(max_soc, start_soc)

        # Any energy prevented by the load/SOC controls is demand that was
        # deliberately deferred/shed; it is not counted as household load
        # because it was not actually consumed by the simulated system.
        geyser_shed = max(0.0, geyser_target - sum(actual_geyser.values()))
        if geyser_shed > 1e-9 and shed_threshold is not None:
            shed_events = 1
            shed_hours = geyser_shed / max(args.geyser_max_kw, 1e-9)

        m = day.month
        for key, value in {
            "pv": day_pv, "load": day_load, "geyser": sum(actual_geyser.values()),
            "aircon": day_aircon,
            "pv_direct": pv_direct, "pv_to_geyser": pv_to_geyser,
            "pv_to_aircon": pv_to_aircon,
            "charge": charge_input, "discharge": discharge_output,
            "battery_to_household": battery_to_household,
            "battery_to_geyser": battery_to_geyser,
            "battery_to_aircon": battery_to_aircon,
            "grid_to_household": grid_to_household,
            "grid_to_geyser": grid_to_geyser,
            "grid_to_aircon": grid_to_aircon, "grid": grid,
            "curtailed": curtailed, "geyser_shed": geyser_shed,
        }.items():
            annual[key] += value
            monthly[m][key] += value

        daily.append({
            "date": str(day), "pv_kwh": day_pv, "load_kwh": day_load,
            "aircon_kwh": day_aircon,
            "geyser_kwh": sum(actual_geyser.values()),
            "geyser_target_kwh": geyser_target, "geyser_shed_kwh": geyser_shed,
            "pv_direct_kwh": pv_direct, "pv_to_geyser_kwh": pv_to_geyser,
            "battery_charge_kwh": charge_input, "battery_discharge_kwh": discharge_output,
            "battery_to_household_kwh": battery_to_household,
            "battery_to_geyser_kwh": battery_to_geyser,
            "grid_to_household_kwh": grid_to_household,
            "grid_to_geyser_kwh": grid_to_geyser, "grid_kwh": grid,
            "curtailed_kwh": curtailed, "end_soc_kwh": start_soc,
            "peak_load_kw": peak_load, "peak_grid_kw": peak_grid,
            "peak_inverter_load_kw": peak_inverter_load,
            "geyser_shed_event": shed_events, "geyser_shed_hours": shed_hours,
            "soc_shed_kwh": soc_shed,
        })

    annual["year"] = year
    return daily, annual, monthly, min_soc, max_soc


def make_sankey_chart(out_dir, annual, start_soc, end_soc, inverter_kw, battery_kwh, reserve):
    """Create the aggregate annual Sankey using the simulation's actual flows.

    The layout follows the Sankey-style chart used in the Step 6 simulation:
    source boxes on the left, destinations on the right, smooth ribbons whose
    widths are proportional to annual kWh, and explicit battery losses/SOC
    change below the main flow.
    """
    pv_kwh = annual["pv"]
    aircon_kwh = annual["aircon"]
    household_kwh = annual["load"] - annual["geyser"] - aircon_kwh
    geyser_kwh = annual["geyser"]
    pv_to_household = annual["pv_direct"] - annual["pv_to_geyser"] - annual["pv_to_aircon"]
    pv_to_geyser = annual["pv_to_geyser"]
    pv_to_aircon = annual["pv_to_aircon"]
    battery_charge = annual["charge"]
    battery_discharge = annual["discharge"]
    battery_to_household = annual["battery_to_household"]
    battery_to_geyser = annual["battery_to_geyser"]
    battery_to_aircon = annual["battery_to_aircon"]
    grid_to_household = annual["grid_to_household"]
    grid_to_geyser = annual["grid_to_geyser"]
    grid_to_aircon = annual["grid_to_aircon"]
    grid_import = annual["grid"]
    curtailed = annual["curtailed"]

    net_soc_change = end_soc - start_soc
    battery_losses = battery_charge - battery_discharge - net_soc_change

    # Hard reconciliation checks. These make the chart fail loudly rather
    # than silently displaying an energy-flow error.
    checks = {
        "PV": pv_to_household + pv_to_geyser + pv_to_aircon + battery_charge + curtailed - pv_kwh,
        "household": pv_to_household + battery_to_household + grid_to_household - household_kwh,
        "geyser": pv_to_geyser + battery_to_geyser + grid_to_geyser - geyser_kwh,
        "aircon": pv_to_aircon + battery_to_aircon + grid_to_aircon - aircon_kwh,
        "grid": grid_to_household + grid_to_geyser + grid_to_aircon - grid_import,
        "battery": battery_to_household + battery_to_geyser + battery_to_aircon - battery_discharge,
    }
    for name, error in checks.items():
        if abs(error) > 1e-6:
            raise RuntimeError(f"Sankey {name} reconciliation failed: {error:.9f} kWh")

    # Keep the same dark, compact visual language as the existing Step 6 chart.
    fig, ax = plt.subplots(figsize=(14, 9.0))
    fig.patch.set_facecolor("#11161C")
    ax.set_facecolor("#11161C")
    ax.set_xlim(0, 160)
    ax.set_ylim(-12, 88)
    ax.axis("off")

    pv_color = "#F5B642"
    battery_color = "#5BC0EB"
    grid_color = "#B7BBC2"
    household_color = "#6CC070"
    geyser_color = "#E07A5F"
    curtail_color = "#777D87"
    node_edge = "#313943"
    text_primary = "#F1F3F5"
    text_muted = "#A8AFB8"

    largest = max(pv_kwh, grid_import, battery_discharge, battery_charge,
                  household_kwh, geyser_kwh, aircon_kwh, curtailed, 1.0)
    flow_scale = 31.0 / largest
    node_width = 27.0
    left_x = 6.0
    right_x = 127.0

    def h(value):
        return max(7.0, value * flow_scale)

    def node(x, cy, title, value, color):
        nh = h(value)
        patch = FancyBboxPatch(
            (x, cy - nh / 2), node_width, nh,
            boxstyle="round,pad=0.0,rounding_size=2.2",
            facecolor=color, edgecolor=node_edge, linewidth=0.6,
            alpha=0.98, zorder=3,
        )
        ax.add_patch(patch)
        ax.text(x + 2.3, cy + 2.5, title.upper(), color="#E9EDF2",
                fontsize=7.3, fontweight="bold", ha="left", va="center", zorder=5)
        ax.text(x + 2.3, cy - 1.8, f"{value:,.0f}", color="#FFFFFF",
                fontsize=15, fontweight="bold", ha="left", va="center", zorder=5)
        return {"x0": x, "x1": x + node_width,
                "y0": cy - nh / 2, "y1": cy + nh / 2, "h": nh}

    pv_box = node(left_x, 57, "PV", pv_kwh, pv_color)
    battery_out_box = node(left_x, 39, "Battery out", battery_discharge, battery_color)
    grid_box = node(left_x, 21, "Grid", grid_import, grid_color)

    household_box = node(right_x, 66, "Household", household_kwh, household_color)
    geyser_box = node(right_x, 50, "Geyser", geyser_kwh, geyser_color)
    aircon_box = node(right_x, 34, "Aircon", aircon_kwh, "#B58AE6") if aircon_kwh > 1e-9 else None
    battery_in_box = node(right_x, 18, "Battery in", battery_charge, battery_color)
    curtailed_box = node(right_x, 2, "Curtailed", curtailed, curtail_color) if curtailed > 1e-9 else None

    def flow_slots(box, values, total_value, top=True):
        total_value = max(float(total_value), 1e-12)
        edge_inset = min(1.4, box["h"] * 0.12)
        flow_h = max(box["h"] - 2.0 * edge_inset, 0.1)
        cursor = box["y1"] - edge_inset if top else box["y0"] + edge_inset
        out = []
        for value in values:
            fh = flow_h * max(0.0, float(value)) / total_value
            if fh <= 1e-10:
                out.append(None)
                continue
            cy = cursor - fh / 2 if top else cursor + fh / 2
            out.append((cy, fh))
            cursor = cursor - fh if top else cursor + fh
        return out

    def ribbon(box_a, slot_a, box_b, slot_b, color, alpha=0.58):
        if slot_a is None or slot_b is None:
            return
        ya, ha = slot_a
        yb, hb = slot_b
        x0 = box_a["x1"] - 0.4
        x1 = box_b["x0"] + 0.4
        c1 = x0 + (x1 - x0) * 0.42
        c2 = x0 + (x1 - x0) * 0.58

        verts = [
            (x0, ya + ha / 2),
            (c1, ya + ha / 2),
            (c2, yb + hb / 2),
            (x1, yb + hb / 2),
            (x1, yb - hb / 2),
            (c2, yb - hb / 2),
            (c1, ya - ha / 2),
            (x0, ya - ha / 2),
            (x0, ya + ha / 2),
        ]
        codes = [
            MplPath.MOVETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.LINETO, MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.CLOSEPOLY,
        ]
        ax.add_patch(PathPatch(
            MplPath(verts, codes),
            facecolor=color, edgecolor="none", alpha=alpha, zorder=1,
        ))

    pv_out = flow_slots(
        pv_box, [pv_to_household, pv_to_geyser, pv_to_aircon, battery_charge, curtailed],
        pv_kwh
    )
    battery_out = flow_slots(
        battery_out_box, [battery_to_household, battery_to_geyser, battery_to_aircon],
        battery_discharge
    )
    grid_out = flow_slots(
        grid_box, [grid_to_household, grid_to_geyser, grid_to_aircon], grid_import
    )

    house_in = flow_slots(
        household_box, [pv_to_household, battery_to_household, grid_to_household],
        household_kwh, top=False
    )
    geyser_in = flow_slots(
        geyser_box, [pv_to_geyser, battery_to_geyser, grid_to_geyser],
        geyser_kwh, top=False
    )
    aircon_in = flow_slots(
        aircon_box, [pv_to_aircon, battery_to_aircon, grid_to_aircon],
        aircon_kwh, top=False
    ) if aircon_box else [None, None, None]
    batt_in = flow_slots(battery_in_box, [battery_charge], battery_charge, top=False)
    curt_in = flow_slots(curtailed_box, [curtailed], curtailed, top=False) if curtailed_box else [None]

    ribbon(pv_box, pv_out[0], household_box, house_in[0], pv_color)
    ribbon(pv_box, pv_out[1], geyser_box, geyser_in[0], pv_color, 0.50)
    if aircon_box:
        ribbon(pv_box, pv_out[2], aircon_box, aircon_in[0], "#B58AE6", 0.54)
    ribbon(pv_box, pv_out[3], battery_in_box, batt_in[0], battery_color, 0.62)
    if curtailed_box:
        ribbon(pv_box, pv_out[4], curtailed_box, curt_in[0], curtail_color, 0.48)

    ribbon(battery_out_box, battery_out[0], household_box, house_in[1], battery_color, 0.60)
    ribbon(battery_out_box, battery_out[1], geyser_box, geyser_in[1], battery_color, 0.52)
    if aircon_box:
        ribbon(battery_out_box, battery_out[2], aircon_box, aircon_in[1], "#B58AE6", 0.54)
    ribbon(grid_box, grid_out[0], household_box, house_in[2], grid_color, 0.55)
    ribbon(grid_box, grid_out[1], geyser_box, geyser_in[2], grid_color, 0.50)
    if aircon_box:
        ribbon(grid_box, grid_out[2], aircon_box, aircon_in[2], grid_color, 0.50)

    ax.text(80, 80.5, "PVGIS — Annual Aggregate Energy Flow",
            color=text_primary, fontsize=12, fontweight="bold",
            ha="center", va="center")
    ax.text(80, 77.8, "Ribbon width ∝ energy (kWh)",
            color=text_muted, fontsize=7.5, ha="center", va="center")

    if battery_losses > 1e-9:
        ax.text(80, -4.0, f"Battery losses  {battery_losses:.1f} kWh",
                color=text_muted, fontsize=7.5, ha="center", va="center")
    if abs(net_soc_change) > 1e-9:
        sign = "+" if net_soc_change > 0 else "−"
        ax.text(80, -6.2, f"Net battery SOC change  {sign}{abs(net_soc_change):.1f} kWh",
                color=text_muted, fontsize=7.2, ha="center", va="center")

    footer = f"{battery_kwh:.0f} kWh usable battery  •  {inverter_kw:.0f} kW inverter  •  {reserve * 100:.0f}% reserve"
    ax.text(80, -9.0, footer, color=text_muted, fontsize=7.2,
            ha="center", va="center")

    path = out_dir / f"pvgis {annual['year']} annual sankey.png"
    fig.savefig(path, dpi=180, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)

    csv_path = out_dir / f"pvgis {annual['year']} sankey energy flows.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["flow", "kwh"])
        w.writerows([
            ["PV generation", pv_kwh],
            ["Household load", household_kwh],
            ["Geyser load", geyser_kwh],
            ["Aircon load", aircon_kwh],
            ["PV to household", pv_to_household],
            ["PV to geyser", pv_to_geyser],
            ["PV to aircon", pv_to_aircon],
            ["PV to battery", battery_charge],
            ["PV curtailed", curtailed],
            ["Battery to household", battery_to_household],
            ["Battery to geyser", battery_to_geyser],
            ["Battery to aircon", battery_to_aircon],
            ["Battery discharge", battery_discharge],
            ["Battery losses", battery_losses],
            ["Grid to household", grid_to_household],
            ["Grid to geyser", grid_to_geyser],
            ["Grid to aircon", grid_to_aircon],
            ["Grid import", grid_import],
            ["Starting SOC", start_soc],
            ["Ending SOC", end_soc],
            ["Net SOC change", net_soc_change],
        ])
    return path, csv_path


def write_csv(path, rows, fieldnames):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def write_dashboard_json(out_dir, year, base_info, daily, monthly, annual,
                         min_soc, max_soc, worst_windows, sankey_path):
    annual_results = {
        "pv_generation_kwh": annual["pv"],
        "household_load_kwh": annual["load"],
        "geyser_used_kwh": annual["geyser"],
        "geyser_shed_kwh": annual["geyser_shed"],
        "aircon_load_kwh": annual["aircon"],
        "direct_pv_to_load_kwh": annual["pv_direct"],
        "direct_pv_to_geyser_kwh": annual["pv_to_geyser"],
        "direct_pv_to_aircon_kwh": annual["pv_to_aircon"],
        "battery_charge_input_kwh": annual["charge"],
        "battery_discharge_output_kwh": annual["discharge"],
        "grid_import_kwh": annual["grid"],
        "pv_curtailed_kwh": annual["curtailed"],
        "minimum_battery_soc_kwh": min_soc,
        "maximum_battery_soc_kwh": max_soc,
        "ending_battery_soc_kwh": daily[-1]["end_soc_kwh"],
        "peak_simulated_load_kw": max(row["peak_load_kw"] for row in daily),
        "peak_inverter_load_kw": max(row["peak_inverter_load_kw"] for row in daily),
        "geyser_shed_events": sum(row["geyser_shed_event"] for row in daily),
        "geyser_shed_hours": sum(row["geyser_shed_hours"] for row in daily),
    }
    payload = {
        "year": year,
        "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "base_info": base_info,
        "annual_results": annual_results,
        "monthly_results": monthly,
        "worst_14_day_periods": [
            {
                "rank": rank,
                "start_date": row[3],
                "end_date": row[4],
                "grid_import_kwh": row[0],
                "pv_generation_kwh": row[1],
                "aircon_load_kwh": row[5],
                "minimum_end_soc_kwh": row[2],
            }
            for rank, row in enumerate(worst_windows[:10], start=1)
        ],
        "sankey_file": sankey_path.name,
    }
    path = out_dir / f"pvgis {year} dashboard.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def main():
    config = load_config()
    solar_defaults = load_solar_defaults(config)
    args = parse_args(solar_defaults)
    args.aircon_profile = {}
    aircon_csv_path = None
    if args.include_aircon:
        aircon_csv_path = (Path(args.aircon_csv).expanduser() if args.aircon_csv
                           else SCRIPT_DIR / "sandbaai_ac_hourly_profile_2025.csv")
        args.aircon_profile = load_aircon_profile(aircon_csv_path, args.year)
    db = Path(args.db).expanduser() if args.db else load_db_path(config)
    out = Path(args.output_dir).expanduser()
    cache = Path(args.pv_cache).expanduser() if args.pv_cache else out / "pvgis cache"
    out.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)

    print("=" * 52)
    print("Hermanus PVGIS historical-year solar simulation")
    print("=" * 52)
    print(f"PVGIS year:                 {args.year}")
    print(f"Location:                   {LAT:.4f}, {LON:.4f}")
    print(f"PV:                         {solar_defaults['east_kwp'] + solar_defaults['west_kwp']:.2f} kWp "
          f"({solar_defaults['east_kwp']:.2f} east + {solar_defaults['west_kwp']:.2f} west)")
    print(f"Roof tilt:                  {TILT}°")
    print(f"PVGIS system losses:        {LOSS_PCT}%")
    print(f"Inverter:                   {args.inverter_kw:.2f} kW")
    print(f"Battery usable:              {args.battery_kwh:.2f} kWh")
    print(f"Battery reserve:             {args.reserve * 100:.1f}%")
    print(f"Geyser window:              {args.geyser_start:02d}:00-{args.geyser_end:02d}:00")
    print(f"Geyser load-shed threshold: {args.geyser_load_shed_kw if args.geyser_load_shed_kw is not None else 'OFF'} kW")
    print(f"Geyser minimum SOC:         {args.geyser_min_soc * 100:.0f}%")
    print(f"Geyser PV-surplus-only:     {'YES' if args.geyser_pv_surplus_only else 'NO'}")
    print("Monthly household-demand model:")

    pv_by_local_hour, east_source, west_source = build_pv_profile(
        args.year, solar_defaults, cache, args.no_download
    )
    east_path, east_cached = east_source
    west_path, west_cached = west_source

    load_profile = load_complete_measured_day(db)
    daily_projection = load_daily_projection(db)

    print(f"Measured load day:          {load_profile['date']}")
    print(f"Measured daily load:        {load_profile['total_kwh']:.3f} kWh")
    print(f"Measured geyser:            {load_profile['geyser_kwh']:.3f} kWh")
    print(f"Measured non-geyser:        {load_profile['non_geyser_kwh']:.3f} kWh")
    print(f"Projection table:           {PROJECTION_TABLE}")
    print(f"Projection days available:  {len(daily_projection)}")
    if args.include_aircon:
        print(f"Aircon load included:       YES ({aircon_csv_path})")
        print(f"Aircon annual profile:      {sum(args.aircon_profile.values()):.1f} kWh")
    else:
        print("Aircon load included:       NO (disabled by --no-aircon)")
    print()


    daily, annual, monthly, min_soc, max_soc = simulate_year(
        pv_by_local_hour, load_profile, daily_projection, args, args.year
    )

    daily_fields = list(daily[0].keys())
    write_csv(out / f"pvgis {args.year} daily simulation.csv", daily, daily_fields)

    monthly_rows = []
    for m in range(1, 13):
        d = monthly[m]
        month_days = [x for x in daily if datetime.fromisoformat(x["date"]).month == m]
        row = {
            "month": m,
            "target_load_kwh": d["load"],
            "days": len(month_days),
            "end_soc_kwh": month_days[-1]["end_soc_kwh"] if month_days else 0.0,
        }
        row.update({k + "_kwh": d[k] for k in
                    ["pv", "load", "geyser", "aircon", "pv_direct", "pv_to_geyser",
                     "pv_to_aircon", "charge", "discharge", "grid", "curtailed", "geyser_shed"]})
        monthly_rows.append(row)
    write_csv(out / f"pvgis {args.year} monthly simulation.csv",
              monthly_rows, list(monthly_rows[0].keys()))

    worst = sorted(daily, key=lambda x: x["grid_kwh"], reverse=True)[:10]
    worst_soc = sorted(daily, key=lambda x: x["end_soc_kwh"])[:10]
    write_csv(out / f"pvgis {args.year} worst grid days.csv", worst, daily_fields)
    write_csv(out / f"pvgis {args.year} lowest SOC days.csv", worst_soc, daily_fields)

    sankey_path, sankey_csv = make_sankey_chart(
        out, annual, args.battery_kwh, daily[-1]["end_soc_kwh"],
        args.inverter_kw, args.battery_kwh, args.reserve
    )
    print(f"Sankey chart:               {sankey_path}")
    print(f"Sankey flow data:            {sankey_csv}")
    print()

    print("Monthly results:")
    print("Month  PV kWh  Load kWh  AC kWh  Grid kWh  End-of-month SOC")
    print("-----  ------  --------  ------  --------  ----------------")
    for row in monthly_rows:
        month = row["month"]
        end_day = [x for x in daily if datetime.fromisoformat(x["date"]).month == month][-1]
        print(f"{month:>5}  {row['pv_kwh']:>6.1f}  {row['load_kwh']:>8.1f}  "
              f"{row['aircon_kwh']:>6.1f}  {row['grid_kwh']:>8.1f}  "
              f"{end_day['end_soc_kwh']:>16.2f}")

    print()
    print("Annual results:")
    print(f"PV generation:              {annual['pv']:.1f} kWh")
    print(f"Household load:             {annual['load']:.1f} kWh")
    print(f"Geyser energy actually used: {annual['geyser']:.1f} kWh")
    print(f"Geyser energy shed/deferred: {annual['geyser_shed']:.1f} kWh")
    print(f"Aircon energy:               {annual['aircon']:.1f} kWh")
    print(f"Direct PV to load:          {annual['pv_direct']:.1f} kWh")
    print(f"Direct PV to geyser:        {annual['pv_to_geyser']:.1f} kWh")
    print(f"Battery charge input:       {annual['charge']:.1f} kWh")
    print(f"Battery discharge output:   {annual['discharge']:.1f} kWh")
    print(f"Grid import:                {annual['grid']:.1f} kWh")
    print(f"PV curtailed:               {annual['curtailed']:.1f} kWh")
    print(f"Minimum battery SOC:        {min_soc:.2f} kWh")
    print(f"Maximum battery SOC:        {max_soc:.2f} kWh")
    print(f"Peak simulated load:         {max(x['peak_load_kw'] for x in daily):.3f} kW")
    print(f"Peak inverter load:          {max(x['peak_inverter_load_kw'] for x in daily):.3f} kW")
    print(f"Geyser shed events:          {sum(x['geyser_shed_event'] for x in daily)}")
    print(f"Geyser shed hours equiv.:    {sum(x['geyser_shed_hours'] for x in daily):.1f} h")
    print()

    # Identify the most stressful consecutive 14-day periods by grid import.
    # This is more useful for winter battery sizing than a monthly total alone.
    window = 14
    windows = []
    if len(daily) >= window:
        for i in range(len(daily) - window + 1):
            chunk = daily[i:i + window]
            windows.append((
                sum(x["grid_kwh"] for x in chunk),
                sum(x["pv_kwh"] for x in chunk),
                min(x["end_soc_kwh"] for x in chunk),
                chunk[0]["date"],
                chunk[-1]["date"],
                sum(x["aircon_kwh"] for x in chunk),
            ))
        windows.sort(reverse=True)
        selected_windows = []
        occupied_dates = set()
        for candidate in windows:
            candidate_dates = {
                (datetime.fromisoformat(candidate[3]) + timedelta(days=offset)).date()
                for offset in range(window)
            }
            if candidate_dates.isdisjoint(occupied_dates):
                selected_windows.append(candidate)
                occupied_dates.update(candidate_dates)
                if len(selected_windows) == 10:
                    break
        windows = selected_windows
        print(f"Worst non-overlapping {window}-day periods by grid import:")
        print("Start       End         Grid kWh  PV kWh  AC kWh  Min end SOC")
        print("----------  ----------  --------  ------  ------  -----------")
        for w in windows:
            print(f"{w[3]}  {w[4]}  {w[0]:>8.1f}  {w[1]:>6.1f}  "
                  f"{w[5]:>6.1f}  {w[2]:>11.2f}")
        print()

    base_info = {
        "location": "Hermanus, South Africa",
        "latitude": LAT,
        "longitude": LON,
        "pvgis_version": "5.3",
        "pv_east_kwp": solar_defaults["east_kwp"],
        "pv_west_kwp": solar_defaults["west_kwp"],
        "pv_total_kwp": solar_defaults["east_kwp"] + solar_defaults["west_kwp"],
        "roof_tilt_deg": TILT,
        "system_losses_pct": LOSS_PCT,
        "inverter_kw": args.inverter_kw,
        "battery_usable_kwh": args.battery_kwh,
        "battery_reserve_pct": args.reserve * 100,
        "geyser_window": f"{args.geyser_start:02d}:00–{args.geyser_end:02d}:00",
        "geyser_max_kw": args.geyser_max_kw,
        "geyser_load_shed_kw": args.geyser_load_shed_kw,
        "geyser_min_soc_pct": args.geyser_min_soc * 100,
        "geyser_pv_surplus_only": args.geyser_pv_surplus_only,
        "aircon_included": args.include_aircon,
        "aircon_profile_kwh": sum(args.aircon_profile.values()),
        "measured_load_day": load_profile["date"],
        "measured_daily_load_kwh": load_profile["total_kwh"],
        "measured_geyser_kwh": load_profile["geyser_kwh"],
        "measured_non_geyser_kwh": load_profile["non_geyser_kwh"],
        "projection_days_available": len(daily_projection),
    }
    dashboard_json = write_dashboard_json(
        out, args.year, base_info, daily, monthly_rows, annual,
        min_soc, max_soc, windows, sankey_path,
    )
    print(f"Dashboard data:             {dashboard_json}")

    print("Lowest-SOC days:")
    print("Date        PV kWh  Grid kWh  End SOC  Geyser kWh  AC kWh")
    print("----------  ------  --------  -------  ----------  ------")
    for x in worst_soc[:10]:
        print(f"{x['date']}  {x['pv_kwh']:>6.1f}  {x['grid_kwh']:>8.1f}  "
              f"{x['end_soc_kwh']:>7.2f}  {x['geyser_kwh']:>10.2f}  "
              f"{x['aircon_kwh']:>6.2f}")
    print()

    print("Highest-grid winter days:")
    winter_days = [x for x in daily if 5 <= datetime.fromisoformat(x["date"]).month <= 8]
    winter_days.sort(key=lambda x: (-x["grid_kwh"], x["end_soc_kwh"]))
    print("Date        PV kWh  Grid kWh  End SOC  Geyser kWh  AC kWh")
    print("----------  ------  --------  -------  ----------  ------")
    for x in winter_days[:15]:
        print(f"{x['date']}  {x['pv_kwh']:>6.1f}  {x['grid_kwh']:>8.1f}  "
              f"{x['end_soc_kwh']:>7.2f}  {x['geyser_kwh']:>10.2f}  "
              f"{x['aircon_kwh']:>6.2f}")
    print()
    print("PVGIS source:")
    print("  Joint Research Centre / European Commission, PVGIS 5.3")
    print(f"  East cache: {east_path}")
    print(f"  West cache: {west_path}")
    print()
    print("Important limitations:")
    print("  * PVGIS provides the historical solar/weather profile; it is not a")
    print("    site measurement at the house.")
    print("  * Daily household energy comes from daily_load_projection. That")
    print("    projection is based on the current measured daily baseline and")
    print("    monthly usage curve. As more meter data accumulates, it should")
    print("    eventually be replaced with measured daily/hourly load profiles.")
    print("  * The projection year is mapped by month/day onto the selected PVGIS")
    print("    year; this does not imply that the projected load occurred on the")
    print("    historical PVGIS dates.")
    print("  * The geyser is modelled as an energy-shiftable load, not as a")
    print("    physical hot-water tank with thermostat cycling.")
    print("  * Geyser load-shed control, when enabled, is a dispatch/demand-management")
    print("    model; it does not model actual tank temperature or recovery dynamics.")
    print("  * Zero export is assumed; excess PV is curtailed once the battery")
    print("    is full and household load is satisfied.")

if __name__ == "__main__":
    main()
