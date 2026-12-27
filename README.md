# Solar Meter Data Project

This folder contains the tools used to collect, store, clean, analyse and report
electricity-consumption data from the Tuya smart meter.

The project is intended to become the measured-load foundation for the new-house
solar, inverter and battery design.

## Solar dashboard

`solar_web.py` serves a read-only dashboard for devices on the home network. It
shows a rolling 24-hour power chart (geyser, rest of house, or both), daily
energy for a selectable month, and monthly energy totals. Directly below the
live chart, a date selector shows a full calendar day's per-minute power chart
defaulting to yesterday, with the same geyser/rest-of-house/both controls and
hover values. Its Summary page
shows average use across complete days, the geyser share, peak daily total and
rest-of-house power, latest reading and database coverage, yesterday's energy
split, and the 15 largest timestamp gaps over five minutes from the database
integrity check. Yesterday's use is compared with the preceding 30 complete
days when at least seven baseline days are available. It also shows the last
five days of per-day reading coverage, the last five extractor runs, and whether readings
are current, delayed, or stale. Hovering a live, daily or monthly bar shows geyser, non-geyser and
total values. The charts use the
existing blue/orange series colors; geyser readings below 20 W are treated as
zero, matching the analysis scripts. It refreshes live power every 30 seconds
and adapts to phone, tablet and desktop screens. Live chart ticks show actual
South African clock time. The daily chart omits the current Johannesburg
calendar day because its summary is still incomplete.

The **Solar Analysis** tab shows the three highest distinct 1-, 5- and
15-minute rolling-average loads, separated into groups by window, plus average
energy for the report's solar planning windows, including the overnight
18:00–06:00 window. `solar_report.py` writes these values to
`solar report/solar dashboard analysis.json`; its existing daily
report run refreshes that file. Run `./.venv/bin/python solar_report.py` once
after first deployment if you want the tab populated before the next scheduled
report.

The **PVGIS Analysis** tab shows the 2023 simulation's model inputs, Sankey
flow, monthly and annual results, and ten worst 14-day periods ranked by grid
import. With AC enabled, annual results include an AC usage card, while the
monthly and worst-period tables include AC consumption. Generate its data on
the mini with
`./.venv/bin/python solar_pvgis_simulation.py --year 2023 --include-aircon`;
this writes `solar report/pvgis/pvgis 2023 dashboard.json` and the matching
Sankey image. AC is disabled by default unless `--include-aircon` is supplied.
The simulation needs a complete `daily_load_projection` table, normally
created by `solar_usage_projection.py`. The monthly mini schedule refreshes
the projection first, then runs the 2023 PVGIS and outage simulations. The simulator also
needs `requests` installed in the project virtual environment; it is included
in `requirements-postgres.txt`.

The **Outage Simulation** tab shows the model inputs and the three worst 1-,
2- and 3-day windows, ranked by unserved household energy. The primary
resilience case starts each outage with a full battery. Results include PV,
non-geyser household load, total projected load including geyser, unserved
energy, battery state of charge and discretionary geyser heating. Geyser
energy is shown separately because it is only heated from surplus PV after
the battery is full; it is excluded from unserved household energy. Generate
its source data on the mini with
`./.venv/bin/python solar_outage_simulation.py --year 2023`; the dashboard reads
the `full battery` CSV in `solar report/outage simulation/`. This is a planning
estimate based on historical PVGIS weather and projected load, not a guarantee
of real outage performance.
Both simulation pages are labelled as planning outputs rather than live
equipment telemetry and show the source data's generation time.

Copy the dashboard files from the project checkout to the Pi-hole mini (or the
Mac mini that hosts the database), then start it from the project directory.
For the Pi-hole host, run these from the project folder on your Mac:

```bash
scp solar_web.py piholeadmin@pihole:~/solar-health-check/
scp solar_report.py piholeadmin@pihole:~/solar-health-check/
scp solar_pvgis_simulation.py piholeadmin@pihole:~/solar-health-check/
scp solar_outage_simulation.py piholeadmin@pihole:~/solar-health-check/
scp -r solar_web piholeadmin@pihole:~/solar-health-check/
scp systemd/solar-web.service piholeadmin@pihole:~/solar-health-check/systemd/
```

To deploy the updated PVGIS dashboard HTML and JavaScript, run
`./deploy_pvgis_dashboard_to_macmini.sh` from the MacBook project directory.
The script backs up the current dashboard files on the mini before copying;
refresh the PVGIS Analysis page after deployment.

For the first Solar Analysis load, generate its JSON data on the mini (the
normal daily report run does this afterward):

```bash
cd ~/solar-health-check
./.venv/bin/python solar_report.py
```

Generate PVGIS dashboard data once, and again whenever its model inputs change:

```bash
./.venv/bin/python solar_pvgis_simulation.py --year 2023 --include-aircon
```

The AC profile is `sandbaai_ac_hourly_profile_2025.csv`, loaded from beside the
simulator by default. To use another profile, pass `--aircon-csv /path/to/file.csv`.
The CSV needs `time` and `ac_kw` columns. Its 2025 hourly values are mapped by
month, day and hour onto the selected PVGIS year.

Generate the outage windows used by the Outage Simulation tab:

```bash
./.venv/bin/python solar_outage_simulation.py --year 2023
```

Install and start the service once:

```bash
sudo install -m 644 ~/solar-health-check/systemd/solar-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now solar-web.service
```

For subsequent dashboard updates, copy the changed files, then restart the
service:

```bash
sudo systemctl restart solar-web.service
```

Open `http://<mini-ip>:8081` on a device connected to the home network. The
service binds to the LAN interfaces and has no login, so do not forward port
8081 from the internet. It uses the existing `[database]` settings in
`config.ini` and the read-only database connector. The daily and monthly charts
use `daily_load_summary`, so run `solar_analysis.py` on its normal schedule to
keep those summaries current. The service uses port 8081, restarts if it exits,
and logs to the systemd journal. Check its status with:

```bash
sudo systemctl status solar-web.service --no-pager -l
```

View its recent log with:

```bash
sudo journalctl -u solar-web.service -n 50 --no-pager
```

---

## 1. Project overview

The data flow is:

```text
Tuya Smart Meter
       │
       ▼
tuya_power_extractor.py
       │
       ▼
PostgreSQL: solar_meter (Ubuntu mini)
       │
       ├── raw meter readings
       │
       ▼
solar_analysis.py
       │
       ▼
derived analysis tables
       │
       ▼
solar_report.py
       │
       ├── charts
       └── CSV reports
```

The live database is PostgreSQL on the Ubuntu mini. The MacBook's
`solar_meter.db` SQLite file is retained as a migration-era fallback; it is not
the active database used by the mini's scheduled jobs.

Raw meter readings are retained. Cleaning and analysis are performed in derived
database objects so that the original measurements are not destroyed.

---

# 2. Files in the Solar folder

The normal working folder is:

```text
~/Documents/Solar/
```

The important files are:

| File | Purpose |
|---|---|
| `config.ini` | Tuya credentials, database location and analysis settings |
| `tuya_power_extractor.py` | Downloads meter readings from Tuya and stores them in the configured database |
| `solar_analysis.py` | Checks database integrity, then builds cleaned readings, daily summaries and hourly profiles |
| `solar_report.py` | Produces charts, CSV reports and planning summaries |
| `solar_geyser_topup_analysis.py` | One-off estimate of top-up energy compared with shower-related heating sessions |
| `plot_non_geyser_power.py` | Plots total and/or non-geyser power for a selected day from existing database readings |
| `solar_meter.db` | MacBook SQLite database retained as a fallback copy |
| `solar report/` | Output directory created by `solar_report.py` |

There may also be older extractor scripts in the folder. These are historical
versions and should not normally be used unless specifically required.

---

# 3. Configuration

`config.ini` contains the Tuya credentials and project settings.

Typical structure:

```ini
[tuya]
device_id = YOUR_DEVICE_ID
access_id = YOUR_ACCESS_ID
access_key = YOUR_ACCESS_KEY

[database]
path = solar_meter.db

[analysis]
geyser_noise_threshold_w = 20

[solar]
geyser_max_kw = 2.00
```

`[solar] geyser_max_kw` is the default maximum geyser power used by the battery,
PVGIS and outage simulations. A script's `--geyser-max-kw` option overrides this
value for an individual run.

## Important

`config.ini` contains credentials.

Do not publish it, email it unnecessarily, or put it into a public Git repository.

The database path can be relative:

```ini
path = solar_meter.db
```

This means the database is expected in the same project directory as the scripts.

---

# 4. Tuya meter channels

The current meter interpretation is:

### Power_A

`Power_A_W` is the total electricity consumption of the house.

There is currently no solar generation, so this represents electricity being
imported from the grid.

### Power_B

`Power_B_W` is the electricity measured by the CT associated with the geyser.

The geyser is the only significant load on that CT.

Power_B is therefore treated as:

```text
Geyser consumption
```

Small Power_B readings are regarded as CT/electrical noise.

The raw Power_B measurement is retained unchanged in the database.

The cleaning rule is applied only in the analysis layer.

---

# 5. Geyser noise threshold

The current setting is:

```ini
geyser_noise_threshold_w = 20
```

This means:

```text
Power_B < 20 W  →  0 W geyser load
Power_B ≥ 20 W  →  retained as geyser load
```

Negative cleaned values are also treated as zero.

This threshold is deliberately configurable.

As more real-world data is collected, the Power_B distribution can be examined
and the threshold changed if necessary.

---

# 6. Program 1 — Tuya data extractor

## `tuya_power_extractor.py`

This program retrieves meter readings from the Tuya Cloud API and writes them
to the database configured in `config.ini`. It requests `power_a` and `power_b`
together and stores the combined readings.

The extractor is designed to be **idempotent**:

- Re-fetching an overlapping time range is safe.
- Existing timestamps are updated rather than duplicated.
- New timestamps are inserted.
- Extraction runs are recorded in the database.
- No-argument runs save a successful catch-up endpoint in `database_info`.

The database therefore contains one row per unique meter timestamp.

## Running the extractor

Change to the Solar directory:

```bash
cd ~/Documents/Solar
```

### Catch up from the saved endpoint (default)

```bash
python3 tuya_power_extractor.py
```

With no arguments, the script resumes from the saved endpoint. On its first
run, it uses the day after the most recent successful legacy daily extraction.
Each run re-fetches a 10-minute overlap to pick up late Tuya readings and stops
5 minutes before the current time. The endpoint advances only after readings,
run history, and checkpoint are committed successfully. A missed manual run
therefore makes the next run cover the whole gap. This is the normal command
for manual catch-up runs, such as when testing from the MacBook. On the Ubuntu
mini, systemd runs this no-argument catch-up automatically every two hours.

### Extract a specific date

```bash
python3 tuya_power_extractor.py --date 2026-10-09
```

The extractor requests the complete South African calendar day, from midnight
on the selected date up to (but not including) midnight on the following day.
Use this option for historical backfills; it does not move the catch-up cursor.

### Failure notification

The extractor can send a failure alert to the existing ntfy topic. Set the
`SOLAR_NTFY_TOPIC` environment variable before running it; the topic is not
stored in the script or project files. Successful runs do not send a message.
If the variable is unset, the extraction still runs normally and reports that
failure alerts are not configured if a run fails.

On the mini, the systemd wrapper reads `NTFY_TOPIC` from
`~/.config/solar-db-backup/ntfy.env` and passes it to the extractor as
`SOLAR_NTFY_TOPIC`. The topic value remains in that private environment file.

## Mini deployment and schedule

The routine extractor runs on the Ubuntu Mac mini (`pihole`) from
`~/solar-tuya-extractor`, using the mini's local PostgreSQL database. Its
systemd oneshot service runs the extractor without arguments, and its timer
runs every two hours at even hours in `Africa/Johannesburg` time. The timer is
persistent, so a run missed while the mini is off is started after it returns.

The first catch-up on the mini completed successfully on 2026-10-13: 54 rows
were inserted, 57 overlapping rows were updated, and the Tuya API reported no
failures.

Useful commands to check or start the mini service:

```bash
systemctl list-timers --all --no-pager | grep solar-tuya
sudo systemctl status solar-tuya-extractor.service --no-pager -l
sudo journalctl -u solar-tuya-extractor.service -n 40 --no-pager
sudo systemctl start solar-tuya-extractor.service
```

Avoid starting a manual extractor run on the MacBook while a mini run is in
progress. Both installations use the same PostgreSQL checkpoint and database.

The mini runs the following daily jobs from `~/solar-health-check`, all using
the local PostgreSQL database. Times are in `Africa/Johannesburg`:

| Time | Job | Result |
|---|---|---|
| 22:00 | `solar-db-backup.timer` | Creates a PostgreSQL custom-format dump in `~/solar-backups/` |
| 05:00 | `solar-health-check.timer` | Emails the database integrity and coverage report |
| 05:05 | `solar-analysis.timer` | Rebuilds analysis tables silently; output is in the systemd journal |
| 05:10 | `solar-report.timer` | Regenerates charts and dashboard analysis silently; output is in the systemd journal |
| 05:20 | `solar-stacked-plot.timer` | Regenerates yesterday's stacked chart silently |
| Every 2 hours | `solar-alert-check.timer` | Checks collection health and unusual daily use; sends incident alerts by email and ntfy |
| 05:15 on the first | `solar-usage-projection.timer` | Updates the monthly measured usage projection, runs the 2023 PVGIS and outage simulations, and emails all output |

The health-check and monthly projection emails go through the configured Gmail
`msmtp` account to `mike@hewitson.co.za` and `hewitson.is.me@gmail.com`. Daily
analysis and chart reports are stored as files and journal output, without
routine email. The alert checker notifies both addresses and the configured
ntfy topic when readings are stale for more than four hours, an extraction
fails or rejects rows, or completed-day total or geyser use is at least twice
its recent baseline (with a minimum absolute-use threshold). Each alert is sent
once until that condition clears; state is kept in
`~/.local/state/solar-alerts.json`. Report generation
failures and missing charts continue to send ntfy alerts. The checker also sends
ntfy alerts for new timestamp gaps over five minutes that appear in the
Summary's top 15 gap list, and for new entries in the Solar Analysis top-three
rolling-load tables. Existing gaps and peaks are recorded as a baseline on the
first checker run, so they do not trigger a burst of notifications. The ntfy
topic is read from the mini's
private `~/.config/solar-db-backup/ntfy.env`; the topic value is not stored in
this README. Report output and CSV/PNG files are kept under
`~/solar-health-check/solar report/`.

Useful commands to inspect the daily jobs:

```bash
systemctl list-timers --all --no-pager | grep -E 'solar-(db-backup|health-check|analysis|report|alert-check)'
sudo systemctl status solar-health-check.service solar-analysis.service solar-report.service solar-alert-check.service --no-pager -l
sudo journalctl -u solar-health-check.service -u solar-analysis.service -u solar-report.service -u solar-alert-check.service -n 60 --no-pager
```

Deploy these updates to the Mac mini by running
`./deploy_solar_dashboard_alerts_to_macmini.sh` from the project directory.
It backs up replaced files, installs and enables the alert timer, and restarts
the dashboard service.

The systemd timers are persistent, so a scheduled run missed while the mini is
off is started after it returns. The Tuya extractor remains on its separate
every-two-hours schedule.

The extractor, backup, health check, analysis and report jobs each send a
`/start` ping before running, a success ping after a successful run, and `/fail`
if systemd reports an unsuccessful run. This allows Healthchecks.io to measure
run time and receive immediate failure signals. The check-in URLs are
stored privately on the mini in
`~/.config/solar-heartbeats/solar.env` (mode `600`) and must not be shared or
committed to this project. Healthchecks.io alerts are routed through the
configured ntfy integration. The five checks were manually verified as up.

The monthly usage projection runs after the 05:05 analysis refresh so it sees
the latest month-end meter summaries. The same job then runs
`./.venv/bin/python solar_pvgis_simulation.py --year 2023 --include-aircon` and
`./.venv/bin/python solar_outage_simulation.py --year 2023` using the refreshed
projection table. The PVGIS dashboard JSON, Sankey image, and outage-window CSV
are regenerated. PVGIS results include AC energy in the annual card, monthly
table and worst 14-day table; the monthly email includes all three commands'
output. If any command fails, later simulations are skipped and the failure is
reported in the email.

To install and enable the monthly projection timer on the mini:

```bash
sudo install -m 644 systemd/solar-usage-projection.service /etc/systemd/system/
sudo install -m 644 systemd/solar-usage-projection.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now solar-usage-projection.timer
```

To deploy the AC-enabled simulator, profile and monthly runner from the project
folder on the Mac, run:

```bash
./deploy_pvgis_aircon_to_macmini.sh
```

The script backs up files before replacing them. The existing monthly timer and
service already invoke the runner, so no timer reload is needed.

To enable run-time measurement and failure signaling, install the Healthchecks
drop-ins and reload systemd:

```bash
for unit in solar-tuya-extractor solar-db-backup solar-health-check solar-analysis solar-report; do
  sudo install -D -m 644 \
    "$HOME/solar-health-check/systemd/$unit.service.d/healthchecks.conf" \
    "/etc/systemd/system/$unit.service.d/healthchecks.conf"
done
sudo systemctl daemon-reload
```

Useful commands to check or start the analysis email service:

```bash
systemctl list-timers --all --no-pager | grep solar-analysis
sudo systemctl status solar-analysis.service --no-pager -l
sudo journalctl -u solar-analysis.service -n 40 --no-pager
sudo systemctl start solar-analysis.service
```

### Optionally write a CSV copy

```bash
python3 tuya_power_extractor.py --output-csv yesterday.csv
```

A relative CSV path is written in the Solar project directory. CSV output is
optional; the database selected in `config.ini` remains the primary data store.

## Current performance defaults

The following settings are the tested defaults in `tuya_power_extractor.py`:

| Setting | Default |
|---|---:|
| Extraction window | 15 minutes |
| Ordinary pagination delay | 0.25 seconds |
| Initial rate-limit backoff | 1.5 seconds |
| Maximum rate-limit backoff | 30 seconds |
| Channels requested together | `power_a`, `power_b` |

The 15-minute windows and 0.25-second pagination delay were tested on more than
one extraction run. The faster run returned the same reading counts as the
original slower run, with no API failures, rate-limit retries or rejected rows.
These values are a practical baseline; further performance tuning is
intentionally paused unless a problem appears.

The script retains a 1.5-second initial backoff for actual rate-limit responses,
which doubles as needed up to 30 seconds. This protection is separate from the
short ordinary pagination delay.

For a one-off run, either tuning option can be overridden:

```bash
# Use 15-minute windows with the default 0.25-second pagination delay
python3 tuya_power_extractor.py --date 2026-10-09

# Example: override the window size or pagination delay
python3 tuya_power_extractor.py --date 2026-10-09 --window-minutes 10
python3 tuya_power_extractor.py --date 2026-10-09 --pagination-delay 0.5
```

The extractor prints a timing summary at the end, including API requests,
request time, pagination and between-window sleeps, rate-limit retries, and
database storage time. This makes it easier to spot a change in API behaviour.

## Configuration

Configuration is held separately in `config.ini`:

```ini
[tuya]
device_id = YOUR_DEVICE_ID
access_id = YOUR_ACCESS_ID
access_key = YOUR_ACCESS_KEY

[database]
path = solar_meter.db

[analysis]
geyser_noise_threshold_w = 20
```

Do not put real Tuya credentials into files that are shared or uploaded.

---

# 7. Program 2 — Analysis layer

## `solar_analysis.py`

This program checks the configured database, then takes its raw readings and
creates the derived analysis layer.

It does **not** modify or delete the raw meter readings.

Run:

```bash
cd ~/Documents/Solar
python3 solar_analysis.py
```

It rebuilds the derived analysis from the raw readings.

The integrity check reports database storage, timestamp duplicates, recent
daily coverage, the largest timestamp gaps, and recent extraction runs. To run
only that read-only check without rebuilding derived tables:

```bash
python3 solar_analysis.py --check-only
```

This means it is safe to run again after:

- downloading additional readings
- changing the geyser noise threshold
- correcting analysis logic
- rebuilding the database from a backup

---

# 8. What the analysis layer calculates

## Clean meter readings

The analysis creates:

```text
v_meter_readings_clean
```

This provides:

- timestamp
- total house power
- cleaned geyser power
- non-geyser power
- interval energy

The important relationship is:

```text
Non-geyser power
    =
Total house power - cleaned geyser power
```

---

## Interval energy

Energy is calculated from the measured power and the elapsed time between
successive readings.

Only intervals of up to five minutes are used.

If a large gap occurs, the program does not invent energy for the missing period.

This is important because the Tuya API sometimes has small gaps between readings.

---

# 9. Daily summary

The analysis creates:

```text
daily_load_summary
```

It contains:

- number of readings
- first timestamp
- last timestamp
- coverage span
- complete-day flag
- total energy
- geyser energy
- non-geyser energy
- average total power
- average geyser power
- average non-geyser power
- peak total power
- peak non-geyser power

A day is considered complete when there is suitable coverage near both the
beginning and end of the calendar day.

Partial days are retained but are not used for the average hourly profile.

---

# 10. Hourly load profile

The analysis creates:

```text
hourly_load_profile
```

This uses **complete days only**.

For each hour it calculates:

- average total power
- average geyser power
- average non-geyser power
- average total energy
- average geyser energy
- average non-geyser energy

Hourly energy is calculated by:

1. summing the individual meter intervals within each hour for each complete day
2. then averaging those hourly totals across complete days

This is important.

It prevents a common error where averaging the energy of individual
10-second meter readings produces the energy of only one sampling interval
instead of the energy consumed during the entire hour.

---

# 11. Program 3 — Report generator

## `solar_report.py`

This program reads the derived analysis tables and produces graphical and CSV
reports.

The text summary reports the highest instantaneous total load from complete
days, with the geyser and non-geyser readings from that same timestamp. The
split therefore describes the composition of the total peak rather than the
independent maximum of each load.

Run:

```bash
cd ~/Documents/Solar
python3 solar_report.py
```

It creates:

```text
solar report/
```

inside the project directory.

---

# 12. Report files

The report generator currently produces six files.

## Daily chart

```text
solar daily load profile.png
```

Shows daily electricity consumption split into:

- geyser
- non-geyser

The chart includes only dates in the current calendar month, using the
`Africa/Johannesburg` timezone. Complete days are identified separately.

---

## Hourly energy chart

```text
solar hourly energy profile.png
```

Shows the actual average kWh consumed during each hour.

This is particularly useful for solar modelling.

---

## Monthly chart

```text
solar monthly load profile.png
```

Shows monthly electricity consumption from October 2026 onward, split into
geyser and non-geyser energy. The current month is shown month-to-date; totals
are labelled on the chart only when every day in that month has complete
readings.

---

## Daily CSV

```text
solar daily load summary.csv
```

Contains the daily analysis data in spreadsheet-compatible format.

---

## Hourly CSV

```text
solar hourly load profile.csv
```

Contains the complete-day hourly profile.

---

## Monthly CSV

```text
solar monthly load summary.csv
```

Contains monthly total, geyser and non-geyser energy, plus the number of days
with readings and complete-day coverage. Months start at October 2026.



---

# 13. Program 4 — Single-day power chart

## `plot_non_geyser_power.py`

This script creates a bar chart for one calendar day using readings already
stored in the configured database (SQLite or PostgreSQL). Each option shows
per-minute average power; `--chart both` stacks geyser and non-geyser bars so
their combined height represents total household power. It does **not** contact
Tuya, extract data, or modify the database.

If `--date` is omitted, it charts yesterday using South African local time.

Run from the Solar directory:

```bash
cd ~/Documents/Solar
```

To run this chart from the mini against its local PostgreSQL database, copy the
script into the same directory as the analysis and report scripts:

```bash
# Run on the MacBook
cd ~/Documents/Solar
scp plot_non_geyser_power.py piholeadmin@192.168.1.41:~/solar-health-check/

# Then run on the mini
cd ~/solar-health-check
./.venv/bin/python plot_non_geyser_power.py
```

The default database and output paths are relative to the script directory.
On the mini, the PNG is saved under `~/solar-health-check/solar report/`.

### Chart non-geyser power (default)

```bash
./.venv/bin/python plot_non_geyser_power.py
```

### Chart geyser power

```bash
./.venv/bin/python plot_non_geyser_power.py --chart geyser
```

### Chart total household power

```bash
./.venv/bin/python plot_non_geyser_power.py --chart total
```

### Chart geyser, non-geyser and total power

```bash
./.venv/bin/python plot_non_geyser_power.py --chart both
```

### Chart a specific date

Supply the date in `YYYY-MM-DD` format:

```bash
./.venv/bin/python plot_non_geyser_power.py --date 2026-10-11
```

Combine the date and chart selection as needed:

```bash
./.venv/bin/python plot_non_geyser_power.py --date 2026-10-11 --chart both
./.venv/bin/python plot_non_geyser_power.py --date 2026-10-11 --chart geyser
```

### Display the graph after saving

Add `--show` to open the graph window:

```bash
./.venv/bin/python plot_non_geyser_power.py --chart both --show
```

### Output

All chart options use bars. For `--chart both`, geyser and non-geyser power are
shown as stacked bars, with a legend and daily energy totals in the footer.

The PNG graph is saved in a `solar report/` folder beside the script. On the
MacBook this is:

```text
~/Documents/Solar/solar report/
```

On the mini it is `~/solar-health-check/solar report/`.

The filename includes the chart type and date, for example:

```text
non_geyser_power_2026-10-11.png
geyser_power_2026-10-11.png
total_power_2026-10-11.png
geyser_non_geyser_and_total_power_2026-10-11.png
```

The script also prints the number of readings, the energy totals relevant to
the selected chart, and the peak total and non-geyser power with their times.
Energy integration ignores gaps longer than five minutes.

Non-geyser power is calculated as total household power (`Power_A`) minus
cleaned geyser power (`Power_B`). Negative geyser readings are treated as zero,
and geyser readings below the 20 W noise threshold are treated as zero.
Negative resulting non-geyser power is also clamped to zero.

The script requires Matplotlib. If needed, install it with:

```bash
python3 -m pip install matplotlib
```

---

# 15. Normal operating procedure

The mini collects Tuya readings automatically every two hours. The rest of the
workflow can be run from the MacBook, whose database configuration connects to
PostgreSQL on the mini:

### Step 1 — Check the mini extractor

Confirm the timer and most recent run:

```bash
ssh piholeadmin@192.168.1.41
systemctl list-timers --all --no-pager | grep solar-tuya
sudo systemctl status solar-tuya-extractor.service --no-pager -l
```

To start an extra catch-up run manually on the mini, use:

```bash
sudo systemctl start solar-tuya-extractor.service
```

For a historical backfill, run the extractor from the MacBook with a date:

```bash
cd ~/Documents/Solar
python3 tuya_power_extractor.py --date 2026-10-09
```

### Step 2 — Review the daily analysis email

The mini rebuilds the analysis tables and emails the complete analysis output
daily at 05:05 SAST. To rebuild the tables manually from the MacBook when
needed:

```bash
python3 solar_analysis.py
```

### Step 3 — Generate the report

```bash
python3 solar_report.py
```

The complete workflow is therefore:

```text
Tuya
 ↓
tuya_power_extractor.py
 ↓
solar_meter.db
 ↓
solar_analysis.py
 ↓
derived analysis
 ↓
solar_report.py
 ↓
charts + CSV reports
```

---

# 15. Database

The live database is PostgreSQL:

```text
Database: solar_meter
Host: Ubuntu mini (local jobs connect to 127.0.0.1)
Role: solar_app
```

The MacBook's `solar_meter.db` is the SQLite copy retained after migration. The
mini is the active collection and reporting host.

The partial September 2026 meter import (28–30 September) was removed from the
active PostgreSQL database because it covered only the last few days of the
month. Daily and hourly analysis tables were rebuilt afterward. The SQLite
fallback and archived source/backup files were left unchanged.

The main raw table is:

```text
meter_readings
```

Important fields include:

```text
timestamp_sast
reading_date
power_a_w
power_b_w
source_file
imported_at
```

There is a unique constraint on the timestamp, preventing duplicate readings.

The database also contains:

```text
extraction_runs
```

which records extraction attempts and their results.

Derived objects include:

```text
v_meter_readings_clean
daily_load_summary
hourly_load_profile
```

The derived objects can safely be rebuilt from the raw data.

`solar_analysis.py` starts with a database integrity check showing row counts,
duplicate timestamps, storage size, recent daily coverage, extraction history,
and up to 15 largest timestamp gaps longer than five minutes. Gap durations use
`HH:MM:SS`; storage is shown in megabytes (MB). Run
`python3 solar_analysis.py --check-only` to perform the check without rebuilding
the analysis tables.

---

# 16. Backups

The mini creates a daily PostgreSQL custom-format dump at 22:00 SAST in:

```text
~/solar-backups/solar_meter_<UTC timestamp>.dump
```

The job is `solar-db-backup.service`, scheduled by `solar-db-backup.timer`.
Failure sends an ntfy message using the private topic configuration at
`~/.config/solar-db-backup/ntfy.env`. AWS/S3 off-host backup is not yet
configured. Keep the MacBook SQLite fallback and normal Mac backups until
off-host PostgreSQL backups are established and verified.

---

# 17. Current data interpretation

The current project assumes:

```text
Power_A = total house load
Power_B = geyser load
```

Therefore:

```text
Non-geyser load = Power_A - cleaned Power_B
```

This interpretation should be revisited if the electrical installation changes.

For example, if additional circuits are later connected to the Power_B CT,
Power_B will no longer represent the geyser alone.

---

# 18. Current limitations

At present, the hourly profile is based only on complete calendar days.

This is intentional.

Partial days can seriously distort hourly averages.

For example, if data starts at 15:00, the missing morning hours must not be
interpreted as zero consumption.

As more days accumulate, the hourly profile will automatically become more
representative.

---

# 19. Solar-planning use

The eventual purpose of this data is to provide a measured load profile for
the house's solar design.

Important metrics include:

- daily energy consumption
- daytime energy consumption
- morning demand
- evening demand
- overnight demand
- geyser energy
- non-geyser energy
- peak instantaneous load
- sustained load
- solar-window consumption
- load that can potentially be shifted
- battery discharge requirements

The current report already calculates several useful windows:

```text
18:00–06:00
06:00–09:00
09:00–15:00
15:00–18:00
09:00–17:00
```

These will eventually be compared with the expected PV production profile from
the proposed east/west roof installation.

---

# 20. Current solar-system context

The measured load data is intended to support the new-house solar design.

Current design assumptions include:

- east/west roof
- approximately 22° roof pitch
- approximately 60 m² west-facing roof
- approximately 100 m² east-facing roof
- no significant shading
- no grid export
- entire house inverter-backed during normal operation
- grid supplements solar/battery when required
- electric oven is inverter-backed
- gas hob
- no electric space heating
- no swimming pool
- EV-ready
- geyser is a controllable load
- proposed battery modelling includes a 15 kWh battery option

The measured load profile should eventually replace the generic consumption
assumptions used in earlier solar simulations.

---

# 21. Python environment

The current project has been running using:

```bash
python3
```

The Mac's current Python installation is also producing a urllib3 warning about
LibreSSL.

This warning does not currently prevent the extractor from working.

Matplotlib is required by:

```text
solar_report.py
```

If it is not installed:

```bash
python3 -m pip install --user matplotlib
```

Then verify:

```bash
python3 -c "import matplotlib; print(matplotlib.__version__)"
```

A future improvement would be to move the project to a Homebrew Python
installation and/or a dedicated Python virtual environment.

That is not required for the current system to operate.

---

# 22. Troubleshooting

## `ModuleNotFoundError: No module named 'matplotlib'`

Install matplotlib:

```bash
python3 -m pip install --user matplotlib
```

Then rerun:

```bash
python3 solar_report.py
```

---

## Tuya authentication error

Check:

```text
config.ini
```

particularly:

```ini
device_id =
access_id =
access_key =
```

Do not put these credentials directly on the command line unless temporarily
debugging.

---

## Database not found

Check that the current directory is:

```bash
cd ~/Documents/Solar
```

and that:

```text
solar_meter.db
```

exists there.

The configured path is read from:

```ini
[database]
path = solar_meter.db
```

---

## No hourly data

Run:

```bash
python3 solar_analysis.py
```

The hourly profile only uses complete days.

If there are no complete days yet, the hourly profile will contain no useful
data.

---

# 23. Useful checks

Check that the database exists:

```bash
ls -lh ~/Documents/Solar/solar_meter.db
```

Check the project files:

```bash
ls -lh ~/Documents/Solar/
```

Run the extractor help:

```bash
python3 tuya_power_extractor.py --help
```

Run analysis:

```bash
python3 solar_analysis.py
```

Generate reports:

```bash
python3 solar_report.py
```

---

# 24. Recommended long-term workflow

As data accumulates, the preferred workflow is:

```text
1. Extract new Tuya data
        ↓
2. Rebuild analysis
        ↓
3. Generate report
        ↓
4. Review charts
        ↓
5. Periodically use the measured profile
   in the solar/PV/battery model
```

There is no need to manually edit the SQLite database.

The raw readings should be treated as historical measurements.

If an analysis rule changes — for example, the geyser noise threshold changesfrom 20 W to 25 W — simply change `config.ini` and rerun:

```bash
python3 solar_analysis.py
```

The derived analysis will be rebuilt using the new rule while the raw readings
remain unchanged.

---

# 25. Future extensions

The project is deliberately structured so that further analysis can be added
without changing the raw data collection.

Potential future additions include:

- multi-day load-profile charts
- weekday/weekend comparisons
- monthly consumption summaries
- load-duration curves
- peak-demand analysis
- geyser runtime analysis
- daytime versus night-time consumption
- solar self-consumption modelling
- PV production simulation
- battery state-of-charge simulation
- inverter loading analysis
- geyser load-shedding/load-management simulation
- comparison of measured demand against proposed inverter sizes

The ultimate objective is to use the measured household profile to replace
generic assumptions in the solar-system design.

---

## Annual PVGIS simulation: daily load inputs

### Monthly usage source

`solar_usage_projection.py` uses `monthly-usage.csv` for historical months that
do not have a complete set of measured daily summaries. For a closed month with
meter readings on every calendar date, it uses the sum of
`daily_load_summary.total_energy_kwh`, matching the solar report's monthly
total. This allows newly measured months, such as October 2026, to replace the
older CSV estimate automatically; the current partial month is excluded until
it closes.

The PVGIS simulation uses two different household-load inputs:

1. **Daily energy targets:** the `daily_load_projection` table supplies projected
   total, geyser and non-geyser energy for every calendar day of the simulated year.
   The projection is mapped to the PVGIS year by month and day.
2. **Hourly load shape:** the latest complete measured day in `meter_readings` is
   used to construct the hourly household-load profile. The non-geyser hourly profile
   is scaled separately for each simulated day to match that day's projected
   non-geyser energy. The geyser target comes from that day's projected geyser energy.

Consequently, the startup figures labelled “Measured load day”, “Measured daily
load”, “Measured geyser” and “Measured non-geyser” describe the latest complete
measured day. They are diagnostic baseline figures; they are **not** copied as the
same daily energy total for every day of the annual simulation.

The script prints `Projection days available` to show how many daily projection
records were loaded. It expects a full calendar year's worth of dates.

The hourly profile in this script is based on the latest complete measured day,
not an average of all complete days. As more measurements accumulate, this remains
a limitation unless the load-profile logic is deliberately changed.

### Air-conditioning load

The PVGIS simulator can add an hourly AC load from
`sandbaai_ac_hourly_profile_2025.csv`. The profile was modelled from historical
Open-Meteo Sandbaai temperatures using this demand curve:

- Below 23°C: 0 kW
- At 23°C: 0.5 kW
- Above 23°C: add 0.4 kW per °C
- At 28°C and above: cap demand at 2.5 kW

The profile contains 8,760 hourly values and totals approximately 1,291.82 kWh
for 2025. Pass `--include-aircon` to include it in hourly dispatch, battery and
grid calculations. AC is off by default. The dashboard reports AC energy
separately in the annual card, monthly table and worst 14-day table; the Sankey
also shows AC as a separate load sink.

---

## Grid-outage resilience simulation

Script:

```text
solar_outage_simulation.py
```

The outage simulation reuses the PVGIS model in `solar_pvgis_simulation.py` and
uses `daily_load_projection` for daily demand. It evaluates every possible outage
start date in the selected PVGIS year for one-, two- and three-day outages.

Run from the Solar project directory:

```bash
cd ~/Documents/Solar
./.venv/bin/python solar_outage_simulation.py --year 2023
```

By default, **each outage starts with a fully charged battery**. This is the primary
resilience case: the grid fails unexpectedly while the battery is full. The model
uses a 15 kWh usable battery, 20% reserve and the inverter rating configured
under `[solar] inverter_kw` in `config.ini` (currently 10 kW).

A secondary mode starts each outage with the state of charge reached by the
preceding normal grid-connected day:

```bash
./.venv/bin/python solar_outage_simulation.py --year 2023 --start-soc-mode normal
```

This represents an outage occurring after poor-solar days have already depleted
the battery. It is a separate stress test and should not be confused with the
default full-battery case.

During an outage, the dispatch priority is:

```text
PV → non-geyser household load → battery
                                  ↓
                      surplus PV after battery is full
                                  ↓
                                geyser
```

The geyser is discretionary during an outage and is heated only from PV surplus
after the battery is full. The model does not deliberately discharge the battery
to heat the geyser. Grid import is zero during the simulated outage; any household
load that cannot be supplied by PV and battery down to the reserve is recorded as
unserved.

The script writes all tested outage windows to:

```text
solar report/outage simulation/
```

The output CSV filename identifies the PVGIS year and starting-SOC mode, for example:

```text
pvgis 2023 outage windows - full battery.csv
pvgis 2023 outage windows - normal SOC.csv
```

Results include outage dates and duration, starting/minimum/ending battery SOC,
PV generation, non-geyser household load, battery charge and discharge, unserved
household energy, geyser energy required and heated, curtailed PV, and whether the
battery reserve was reached.

Important limitations:

- “House load” in the outage model excludes the geyser, because geyser heating is
  treated as discretionary during an outage.
- The model does not explicitly separate oven use from the measured non-geyser load.
- The geyser is modelled as an energy load, not as a physical hot-water tank with
  thermostat and temperature dynamics.
- This is a resilience study using historical PVGIS weather and projected demand,
  not an engineering certification or a guarantee of performance during a real outage.

---

# 26. One-off geyser top-up estimate

Run:

```bash
python3 solar_geyser_topup_analysis.py
```

By default, this reads the last 10 complete local calendar days and writes a
session-level CSV under `solar report/`. Use `--days N` to change the period,
`--end-date YYYY-MM-DD` to set its exclusive end date, or `--showers-per-day N`
to change how many large daily sessions are treated as shower-related.

The script integrates cleaned Power_B geyser readings. Each day, it treats the
two largest heating sessions as shower-related recovery and the remaining
smaller sessions as routine top-ups. The reported top-up proportion is top-up
energy divided by all measured geyser energy across the period. Intervals over
five minutes are omitted to avoid estimating energy across large data gaps.
This is an estimate based on session size, not a direct measurement of hot-water
use or tank heat loss. Review the session-level CSV to check that the
classification matches the observed pattern.

---

## Quick reference

```bash
# Go to project
cd ~/Documents/Solar

# View the mini's extractor schedule
ssh piholeadmin@192.168.1.41
systemctl list-timers --all --no-pager | grep solar-tuya

# Start an extra catch-up run on the mini
sudo systemctl start solar-tuya-extractor.service
exit

# Backfill a specific day from the MacBook
cd ~/Documents/Solar
python3 tuya_power_extractor.py --date YYYY-MM-DD

# Rebuild analysis
python3 solar_analysis.py

# Generate charts and CSV reports
python3 solar_report.py
```

That's the complete normal workflow.
