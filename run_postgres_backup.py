#!/usr/bin/env python3
"""Create one PostgreSQL custom-format backup for the systemd backup service."""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from solar_notifications import notify_failure

ROOT = Path(__file__).resolve().parent


def create_backup(now: datetime | None = None) -> Path:
    config = configparser.ConfigParser()
    config.read(ROOT / "config.ini")
    database_config = config["database"] if config.has_section("database") else {}
    database = os.environ.get(
        "SOLAR_DB_NAME", str(database_config.get("name", "solar_meter"))
    ).strip()
    user = os.environ.get(
        "SOLAR_DB_USER", str(database_config.get("user", "solar_app"))
    ).strip()
    host = os.environ.get(
        "SOLAR_DB_HOST", str(database_config.get("host", "localhost"))
    ).strip()
    port = os.environ.get(
        "SOLAR_DB_PORT", str(database_config.get("port", "5432"))
    ).strip()
    backup_dir = Path(
        os.environ.get("SOLAR_BACKUP_DIR", str(Path.home() / "solar-backups"))
    ).expanduser()
    now = now or datetime.now(UTC)
    timestamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    output = backup_dir / f"{database}_{timestamp}.dump"
    temporary = output.with_suffix(output.suffix + ".partial")

    if not database or not user:
        raise ValueError("SOLAR_DB_NAME and SOLAR_DB_USER must be configured.")
    backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PGDATABASE"] = database
    env["PGUSER"] = user
    if host:
        env["PGHOST"] = host
    if port:
        env["PGPORT"] = port
    password = env.get("SOLAR_DB_PASSWORD")
    if password:
        env["PGPASSWORD"] = password

    command = [
        "/usr/bin/pg_dump",
        "--format=custom",
        "--no-owner",
        "--no-privileges",
        f"--file={temporary}",
        f"--dbname={database}",
    ]
    try:
        run = subprocess.run(command, capture_output=True, check=False, env=env)
        if run.returncode:
            detail = run.stderr.decode(errors="replace").strip()
            raise RuntimeError(detail or f"pg_dump exited with status {run.returncode}.")
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("pg_dump completed without producing a non-empty backup.")
        temporary.chmod(0o600)
        os.replace(temporary, output)
        return output
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    try:
        output = create_backup()
    except Exception as exc:  # noqa: BLE001 - notify and return failure for any backup error.
        print(f"PostgreSQL backup failed: {exc}", file=sys.stderr)
        notify_failure("Solar database backup failed.", str(exc))
        return 1
    print(f"PostgreSQL backup saved: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
