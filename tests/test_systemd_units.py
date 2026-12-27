import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSTEMD = ROOT / "systemd"


class SystemdUnitTests(unittest.TestCase):
    def test_documented_schedule_units_are_present(self):
        expected = {
            "solar-tuya-extractor.timer": "OnCalendar=*-*-* *:00:00 Africa/Johannesburg",
            "solar-db-backup.timer": "OnCalendar=*-*-* 22:00:00 Africa/Johannesburg",
            "solar-health-check.timer": "OnCalendar=*-*-* 05:00:00 Africa/Johannesburg",
            "solar-analysis.timer": "OnCalendar=*-*-* 05:05:00 Africa/Johannesburg",
            "solar-report.timer": "OnCalendar=*-*-* 05:10:00 Africa/Johannesburg",
            "solar-usage-projection.timer": "OnCalendar=*-*-01 05:15:00 Africa/Johannesburg",
            "solar-stacked-plot.timer": "OnCalendar=*-*-* 05:20:00 Africa/Johannesburg",
        }
        for name, schedule in expected.items():
            with self.subTest(unit=name):
                timer = (SYSTEMD / name).read_text()
                self.assertIn(schedule, timer)
                service_name = next(
                    line.split("=", 1)[1]
                    for line in timer.splitlines()
                    if line.startswith("Unit=")
                )
                self.assertTrue((SYSTEMD / service_name).is_file())

    def test_two_hour_alert_and_dashboard_service_are_present(self):
        alert_timer = (SYSTEMD / "solar-alert-check.timer").read_text()
        self.assertIn("OnBootSec=10min", alert_timer)
        self.assertIn("OnUnitActiveSec=2h", alert_timer)
        self.assertTrue((SYSTEMD / "solar-alert-check.service").is_file())
        self.assertTrue((SYSTEMD / "solar-web.service").is_file())


if __name__ == "__main__":
    unittest.main()
