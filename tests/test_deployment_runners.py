import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from email import message_from_bytes
from pathlib import Path
from unittest.mock import patch

import run_postgres_backup
import run_solar_health_check_email


class DeploymentRunnerTests(unittest.TestCase):
    def test_health_check_runner_emails_captured_check_output(self):
        check = subprocess.CompletedProcess([], 0, stdout="Database check complete.\n")
        sent = subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")
        with patch.object(
            run_solar_health_check_email.subprocess, "run", side_effect=[check, sent]
        ) as run:
            result = run_solar_health_check_email.main()

        self.assertEqual(result, 0)
        self.assertIn("--check-only", run.call_args_list[0].args[0])
        email = message_from_bytes(run.call_args_list[1].kwargs["input"])
        self.assertIn("Solar database health check", email["Subject"])
        self.assertIn("Database check complete.", email.get_payload(0).get_payload(decode=True).decode())

    def test_postgres_backup_writes_to_configured_directory_atomically(self):
        now = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as directory:
            def fake_dump(command, **kwargs):
                target = Path(next(arg.removeprefix("--file=") for arg in command if arg.startswith("--file=")))
                target.write_bytes(b"custom-format dump")
                return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")

            with (
                patch.dict(os.environ, {"SOLAR_DB_NAME": "solar_meter", "SOLAR_BACKUP_DIR": directory}),
                patch.object(run_postgres_backup.subprocess, "run", side_effect=fake_dump),
            ):
                output = run_postgres_backup.create_backup(now)

            self.assertEqual(output.name, "solar_meter_20261227T200000Z.dump")
            self.assertEqual(output.read_bytes(), b"custom-format dump")
            self.assertEqual(list(Path(directory).iterdir()), [output])

    def test_postgres_backup_failure_removes_partial_output(self):
        now = datetime(2026, 12, 27, 20, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as directory:
            failed = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"database unavailable")
            with (
                patch.dict(os.environ, {"SOLAR_DB_NAME": "solar_meter", "SOLAR_BACKUP_DIR": directory}),
                patch.object(run_postgres_backup.subprocess, "run", return_value=failed),
                self.assertRaisesRegex(RuntimeError, "database unavailable"),
            ):
                run_postgres_backup.create_backup(now)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
