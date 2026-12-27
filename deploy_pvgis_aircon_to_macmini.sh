#!/usr/bin/env bash
# Run from the Solar project directory on the MacBook.
set -euo pipefail

SERVER="piholeadmin@192.168.1.41"
SERVER_DIR="/home/piholeadmin/solar-health-check"
LOCAL_DIR="$HOME/Documents/Solar"

SCRIPT="$LOCAL_DIR/solar_pvgis_simulation.py"
OUTAGE_SCRIPT="$LOCAL_DIR/solar_outage_simulation.py"
AC_CSV="$LOCAL_DIR/sandbaai_ac_hourly_profile_2025.csv"
MONTHLY_RUNNER="$LOCAL_DIR/run_solar_usage_projection_email.py"
SENSITIVITY_SCRIPT="$LOCAL_DIR/solar_battery_sensitivity.py"

[[ -f "$SCRIPT" ]] || { echo "Missing script: $SCRIPT"; exit 1; }
[[ -f "$OUTAGE_SCRIPT" ]] || { echo "Missing script: $OUTAGE_SCRIPT"; exit 1; }
[[ -f "$AC_CSV" ]] || { echo "Missing AC profile CSV: $AC_CSV"; exit 1; }
[[ -f "$MONTHLY_RUNNER" ]] || { echo "Missing monthly runner: $MONTHLY_RUNNER"; exit 1; }
[[ -f "$SENSITIVITY_SCRIPT" ]] || { echo "Missing script: $SENSITIVITY_SCRIPT"; exit 1; }

echo "Deploying PVGIS and outage simulators with AC profile to $SERVER:$SERVER_DIR"
ssh "$SERVER" "test -d '$SERVER_DIR' && test -f '$SERVER_DIR/.venv/bin/python' && mkdir -p '$SERVER_DIR/backups'"

# Back up all files this deployment replaces before copying any new versions.
ssh "$SERVER" "cd '$SERVER_DIR' && stamp=\$(date +%Y%m%d-%H%M%S) && for f in solar_pvgis_simulation.py solar_outage_simulation.py solar_battery_sensitivity.py sandbaai_ac_hourly_profile_2025.csv run_solar_usage_projection_email.py; do if [ -f \"\$f\" ]; then cp -p \"\$f\" \"backups/\$f.\$stamp.bak\"; fi; done"

scp "$SCRIPT" "$OUTAGE_SCRIPT" "$SENSITIVITY_SCRIPT" "$AC_CSV" "$MONTHLY_RUNNER" "$SERVER:$SERVER_DIR/"
ssh "$SERVER" "chmod 755 '$SERVER_DIR/solar_pvgis_simulation.py' '$SERVER_DIR/solar_outage_simulation.py' '$SERVER_DIR/solar_battery_sensitivity.py' && '$SERVER_DIR/.venv/bin/python' -m py_compile '$SERVER_DIR/solar_pvgis_simulation.py' '$SERVER_DIR/solar_outage_simulation.py' '$SERVER_DIR/solar_battery_sensitivity.py' '$SERVER_DIR/run_solar_usage_projection_email.py'"

echo "Deployment complete. Existing systemd timer and service are unchanged."
