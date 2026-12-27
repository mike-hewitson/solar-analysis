#!/usr/bin/env bash
# Deploy the complete Solar application and its systemd schedule definitions.
set -euo pipefail

SERVER="${1:-piholeadmin@192.168.1.41}"
MODE="${2:-}"
if [[ "$SERVER" == "-h" || "$SERVER" == "--help" ]]; then
  echo "Usage: $0 [piholeadmin@host] [--enable]"
  echo "Without --enable, the script deploys code and leaves systemd unchanged."
  exit 0
fi
if [[ "$MODE" != "" && "$MODE" != "--enable" ]]; then
  echo "Usage: $0 [user@host] [--enable]" >&2
  exit 2
fi

LOCAL_DIR="$(cd "$(dirname "$0")" && pwd)"
REMOTE_DIR="/home/piholeadmin/solar-health-check"
REMOTE_EXTRACTOR_DIR="/home/piholeadmin/solar-tuya-extractor"
FILES=(
  "$LOCAL_DIR"/*.py
  "$LOCAL_DIR"/*.sh
  "$LOCAL_DIR"/requirements*.txt
  "$LOCAL_DIR"/pyproject.toml
  "$LOCAL_DIR"/config.example.ini
  "$LOCAL_DIR"/README.md
  "$LOCAL_DIR"/sandbaai_ac_hourly_profile_2025.csv
  "$LOCAL_DIR"/solar_web
  "$LOCAL_DIR"/tests
)

echo "Deploying Solar code to $SERVER:$REMOTE_DIR"
ssh "$SERVER" "mkdir -p '$REMOTE_DIR/backups'"
ssh "$SERVER" "cd '$REMOTE_DIR' && stamp=\$(date -u +%Y%m%dT%H%M%SZ) && mkdir -p \"backups/\$stamp\" && if [ -d systemd ]; then tar -czf \"backups/\$stamp/systemd.tar.gz\" systemd; fi && for f in *.py *.sh requirements*.txt pyproject.toml config.example.ini README.md sandbaai_ac_hourly_profile_2025.csv solar_web tests; do if [ -e \"\$f\" ]; then cp -a \"\$f\" \"backups/\$stamp/\"; fi; done"
scp -r "${FILES[@]}" "$SERVER:$REMOTE_DIR/"
scp -r "$LOCAL_DIR/systemd" "$SERVER:$REMOTE_DIR/"

ssh "$SERVER" "cd '$REMOTE_DIR' && if [ ! -f config.ini ]; then cp config.example.ini config.ini && chmod 600 config.ini; fi && python3 -c 'import sys; assert sys.version_info >= (3, 11), \"Python 3.11 or newer is required\"' && if [ ! -d .venv ]; then python3 -m venv .venv; fi && .venv/bin/python -c 'import sys; assert sys.version_info >= (3, 11), \"The existing .venv must use Python 3.11 or newer\"' && .venv/bin/python -m pip install -r requirements-postgres.txt && chmod 755 run_solar_analysis_email.sh && .venv/bin/python -m py_compile *.py"

if [[ "$MODE" == "--enable" ]]; then
  ssh -t "$SERVER" "cd '$REMOTE_DIR' && if grep -q 'CHANGE_ME' config.ini; then echo 'Fill in config.ini before enabling the Solar jobs.' >&2; exit 1; fi && sudo bash '$REMOTE_DIR/install_systemd_units.sh' '$REMOTE_DIR/systemd' && sudo systemctl daemon-reload && sudo systemctl enable solar-web.service && sudo systemctl restart solar-web.service && sudo systemctl enable --now solar-tuya-extractor.timer solar-db-backup.timer solar-health-check.timer solar-analysis.timer solar-report.timer solar-stacked-plot.timer solar-alert-check.timer solar-usage-projection.timer && systemctl list-timers --all --no-pager | grep -E 'solar-(tuya-extractor|db-backup|health-check|analysis|report|stacked-plot|alert-check|usage-projection)'"
else
  if ssh "$SERVER" "test -d '$REMOTE_EXTRACTOR_DIR'"; then
    ssh "$SERVER" "cd '$REMOTE_EXTRACTOR_DIR' && stamp=\$(date -u +%Y%m%dT%H%M%SZ) && mkdir -p backups/\$stamp && for f in tuya_power_extractor.py solar_notifications.py; do if [ -f \"\$f\" ]; then cp -p \"\$f\" \"backups/\$stamp/\"; fi; done"
    scp "$LOCAL_DIR/tuya_power_extractor.py" "$LOCAL_DIR/solar_notifications.py" "$SERVER:$REMOTE_EXTRACTOR_DIR/"
    ssh "$SERVER" "cd '$REMOTE_EXTRACTOR_DIR' && .venv/bin/python -m py_compile tuya_power_extractor.py solar_notifications.py"
  fi
  echo "Code deployed; systemd was left unchanged. Provision config.ini, database, email and private environment files, then rerun with --enable."
fi
