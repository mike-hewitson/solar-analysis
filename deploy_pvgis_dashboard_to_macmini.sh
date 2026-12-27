#!/usr/bin/env bash
# Deploy the dashboard API and frontend files from the MacBook to the mini.
set -euo pipefail

SERVER="piholeadmin@192.168.1.41"
SERVER_DIR="/home/piholeadmin/solar-health-check"
LOCAL_DIR="$HOME/Documents/Solar"

HTML="$LOCAL_DIR/solar_web/index.html"
JS="$LOCAL_DIR/solar_web/app.js"
BATTERY_JS="$LOCAL_DIR/solar_web/battery.js"
API="$LOCAL_DIR/solar_web.py"

[[ -f "$HTML" ]] || { echo "Missing dashboard HTML: $HTML"; exit 1; }
[[ -f "$JS" ]] || { echo "Missing dashboard JavaScript: $JS"; exit 1; }
[[ -f "$BATTERY_JS" ]] || { echo "Missing battery dashboard JavaScript: $BATTERY_JS"; exit 1; }
[[ -f "$API" ]] || { echo "Missing dashboard API: $API"; exit 1; }

echo "Deploying solar dashboard files to $SERVER:$SERVER_DIR"
ssh "$SERVER" "test -d '$SERVER_DIR/solar_web' && mkdir -p '$SERVER_DIR/backups'"

# Preserve the current live dashboard files before replacing them.
ssh "$SERVER" "cd '$SERVER_DIR' && stamp=\$(date +%Y%m%d-%H%M%S) && for f in solar_web.py solar_web/index.html solar_web/app.js solar_web/battery.js; do if [ -f \"\$f\" ]; then cp -p \"\$f\" \"backups/solar_web.\$(basename \"\$f\").\$stamp.bak\"; fi; done"

scp "$API" "$SERVER:$SERVER_DIR/solar_web.py"
scp "$HTML" "$JS" "$BATTERY_JS" "$SERVER:$SERVER_DIR/solar_web/"
ssh -t "$SERVER" "cd '$SERVER_DIR' && '$SERVER_DIR/.venv/bin/python' -m py_compile solar_web.py && sudo systemctl restart solar-web.service"

echo "Dashboard deployment complete. Refresh the Battery Sensitivity page in your browser."
