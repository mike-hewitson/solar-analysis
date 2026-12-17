#!/bin/sh
# Refresh solar analysis silently; systemd journal keeps the command output.
set -u
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"
exec ./.venv/bin/python solar_analysis.py
