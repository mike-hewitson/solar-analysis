#!/usr/bin/env bash
# Deploy the PVGIS dashboard HTML and JavaScript from the MacBook to the mini.
set -euo pipefail

SERVER="piholeadmin@192.168.1.41"
SERVER_DIR="/home/piholeadmin/solar-health-check"
LOCAL_DIR="$HOME/Documents/Solar"

HTML="$LOCAL_DIR/solar_web/index.html"
JS="$LOCAL_DIR/solar_web/app.js"

[[ -f "$HTML" ]] || { echo "Missing dashboard HTML: $HTML"; exit 1; }
[[ -f "$JS" ]] || { echo "Missing dashboard JavaScript: $JS"; exit 1; }

echo "Deploying PVGIS dashboard files to $SERVER:$SERVER_DIR/solar_web"
ssh "$SERVER" "test -d '$SERVER_DIR/solar_web' && mkdir -p '$SERVER_DIR/backups'"

# Preserve the current live dashboard files before replacing them.
ssh "$SERVER" "cd '$SERVER_DIR' && stamp=\$(date +%Y%m%d-%H%M%S) && for f in solar_web/index.html solar_web/app.js; do if [ -f \"\$f\" ]; then cp -p \"\$f\" \"backups/solar_web.\$(basename \"\$f\").\$stamp.bak\"; fi; done"

scp "$HTML" "$JS" "$SERVER:$SERVER_DIR/solar_web/"

echo "Dashboard deployment complete. Refresh the PVGIS Analysis page in your browser."
