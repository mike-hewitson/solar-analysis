#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this installer with sudo." >&2
  exit 1
fi

SOURCE_DIR="${1:?Usage: install_systemd_units.sh <systemd-source-directory>}"
[[ -d "$SOURCE_DIR" ]] || { echo "Missing systemd source directory: $SOURCE_DIR" >&2; exit 1; }

while IFS= read -r -d '' source; do
  relative="${source#"$SOURCE_DIR"/}"
  install -D -m 644 "$source" "/etc/systemd/system/$relative"
done < <(find "$SOURCE_DIR" -type f -print0)
