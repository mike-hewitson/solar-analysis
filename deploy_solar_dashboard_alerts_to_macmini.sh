#!/usr/bin/env bash
# Deploy the dashboard, silent daily report runners, and alert checker to the mini.
set -euo pipefail

SERVER="piholeadmin@192.168.1.41"
SERVER_DIR="/home/piholeadmin/solar-health-check"
LOCAL_DIR="$(cd "$(dirname "$0")" && pwd)"

FILES=(
  solar_web.py
  solar_alert_check.py
  solar_notifications.py
  run_solar_analysis_email.sh
  run_solar_report_email.py
  run_daily_stacked_plot_email.py
)
UNITS=(systemd/solar-alert-check.service systemd/solar-alert-check.timer)

for file in "${FILES[@]}" "${UNITS[@]}"; do
  [[ -f "$LOCAL_DIR/$file" ]] || { echo "Missing deployment file: $LOCAL_DIR/$file" >&2; exit 1; }
done

ssh "$SERVER" "test -d '$SERVER_DIR' && mkdir -p '$SERVER_DIR/backups' '$SERVER_DIR/systemd'"
ssh "$SERVER" "cd '$SERVER_DIR' && stamp=\$(date +%Y%m%d-%H%M%S) && for f in solar_web.py solar_alert_check.py solar_notifications.py run_solar_analysis_email.sh run_solar_report_email.py run_daily_stacked_plot_email.py solar_web/index.html solar_web/app.js solar_web/battery.js solar_web/style.css systemd/solar-alert-check.service systemd/solar-alert-check.timer; do if [ -f \"\$f\" ]; then cp -p \"\$f\" \"backups/\$(basename \"\$f\").\$stamp.bak\"; fi; done"

scp "${FILES[@]/#/$LOCAL_DIR/}" "$SERVER:$SERVER_DIR/"
scp "${UNITS[@]/#/$LOCAL_DIR/}" "$SERVER:$SERVER_DIR/systemd/"
scp "$LOCAL_DIR/solar_web/index.html" "$LOCAL_DIR/solar_web/app.js" "$LOCAL_DIR/solar_web/battery.js" "$LOCAL_DIR/solar_web/style.css" "$SERVER:$SERVER_DIR/solar_web/"

ssh -t "$SERVER" "cd '$SERVER_DIR' && chmod 755 run_solar_analysis_email.sh run_solar_report_email.py run_daily_stacked_plot_email.py solar_alert_check.py && sudo install -m 644 systemd/solar-alert-check.service systemd/solar-alert-check.timer /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl enable --now solar-alert-check.timer && sudo systemctl restart solar-web.service && systemctl list-timers solar-alert-check.timer --no-pager"

echo "Solar dashboard and two-hour alert checker deployed to $SERVER."
