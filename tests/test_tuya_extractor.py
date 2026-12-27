import sqlite3
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import solar_analysis
import tuya_power_extractor as extractor

TZ = ZoneInfo("Africa/Johannesburg")


class TuyaExtractorTests(unittest.TestCase):
    def test_power_conversion_keeps_the_meter_sign_convention(self):
        self.assertEqual(extractor.convert_power("power_a", "-1234"), 123.4)
        self.assertEqual(extractor.convert_power("power_b", "250"), -25.0)

    def test_combines_nearby_channels_and_keeps_unmatched_rows(self):
        a_time = int(datetime(2026, 10, 9, 12, 0, tzinfo=TZ).timestamp() * 1000)
        b_near = a_time + 1000
        b_only = a_time + 60_000

        rows = extractor.combine(
            [(a_time, 100.0)],
            [(b_near, 200.0), (b_only, 300.0)],
        )

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["timestamp"], "2026-10-09 12:00:00.000")
        self.assertEqual(rows[0]["power_a_w"], 100.0)
        self.assertEqual(rows[0]["power_b_w"], 200.0)
        self.assertEqual(rows[1]["timestamp"], "2026-10-09 12:01:00.000")
        self.assertIsNone(rows[1]["power_a_w"])
        self.assertEqual(rows[1]["power_b_w"], 300.0)

    def test_fetch_window_retries_rate_limit_and_follows_pagination(self):
        first_page = {
            "success": True,
            "result": {
                "logs": [{"code": "power_a", "event_time": 1000, "value": "-50"}],
                "hasMore": True,
                "lastRowKey": "page-2",
            },
        }
        second_page = {
            "success": True,
            "result": {
                "logs": [{"code": "power_b", "eventTime": 2000, "value": "20"}],
                "has_more": False,
            },
        }
        with (
            patch.object(
                extractor,
                "fetch_page",
                side_effect=[{"success": False, "code": 429}, first_page, second_page],
            ) as fetch_page,
            patch.object(extractor, "tracked_sleep"),
        ):
            rows = extractor.fetch_window(None, "device", ["power_a", "power_b"], 0, 3000, 0)

        self.assertEqual(rows["power_a"], [{"event_time_ms": 1000, "watts": 5.0}])
        self.assertEqual(rows["power_b"], [{"event_time_ms": 2000, "watts": -2.0}])
        self.assertEqual(fetch_page.call_count, 3)
        self.assertIsNone(fetch_page.call_args_list[0].args[-1])
        self.assertEqual(fetch_page.call_args_list[2].args[-1], "page-2")

    def test_store_readings_is_idempotent_and_updates_existing_timestamp(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            """CREATE TABLE meter_readings (
                id INTEGER PRIMARY KEY,
                timestamp_sast TEXT UNIQUE,
                reading_date TEXT,
                power_a_w REAL,
                power_b_w REAL,
                source_file TEXT
            )"""
        )
        initial = [{
            "timestamp": "2026-10-09 12:00:00.000",
            "power_a_w": 100.0,
            "power_b_w": 200.0,
        }]
        updated = [{**initial[0], "power_b_w": 210.0}]
        try:
            with patch.object(extractor, "sql_placeholder", return_value="?"):
                self.assertEqual(extractor.store_readings(connection, initial, "first run"), (1, 0))
                self.assertEqual(extractor.store_readings(connection, updated, "retry"), (0, 1))
            rows = connection.execute(
                "SELECT timestamp_sast, reading_date, power_a_w, power_b_w, source_file FROM meter_readings"
            ).fetchall()
        finally:
            connection.close()

        self.assertEqual(rows, [("2026-10-09 12:00:00.000", "2026-10-09", 100.0, 210.0, "retry")])

    def test_checkpoint_round_trips_without_changing_database_schema(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE TABLE database_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        endpoint = datetime(2026, 10, 9, 12, 15, tzinfo=TZ)
        try:
            with patch.object(extractor, "sql_placeholder", return_value="?"):
                extractor.save_checkpoint(connection, endpoint)
                loaded = extractor.load_checkpoint(connection)
            values = connection.execute("SELECT key, value FROM database_info").fetchall()
        finally:
            connection.close()

        self.assertEqual(loaded, endpoint)
        self.assertEqual(values, [("tuya_extractor_checkpoint_sast", endpoint.isoformat())])

    def test_extraction_load_and_analysis_match_known_daily_energy(self):
        connection = sqlite3.connect(":memory:")
        connection.executescript("""
            CREATE TABLE meter_readings (
                id INTEGER PRIMARY KEY,
                timestamp_sast TEXT UNIQUE,
                reading_date TEXT,
                power_a_w REAL,
                power_b_w REAL,
                source_file TEXT
            );
            CREATE TABLE extraction_runs (
                id INTEGER PRIMARY KEY,
                source_file TEXT,
                started_at TEXT,
                completed_at TEXT,
                rows_read INTEGER,
                rows_inserted INTEGER,
                rows_updated INTEGER,
                rows_rejected INTEGER,
                status TEXT,
                notes TEXT
            );
            CREATE TABLE database_info (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        start = datetime(2026, 1, 1, tzinfo=TZ)
        sample_seconds = 240
        timestamps = [
            int((start.timestamp() + sample_seconds * index) * 1000)
            for index in range(24 * 60 // 4 + 1)
        ]
        channels = {
            "power_a": [(stamp, 1000.0) for stamp in timestamps],
            "power_b": [(stamp, 500.0) for stamp in timestamps],
        }
        rows = extractor.combine(channels["power_a"], channels["power_b"])
        source_name = "synthetic Tuya parity fixture"
        endpoint = datetime(2026, 1, 2, tzinfo=TZ)

        try:
            with (
                patch.object(extractor, "sql_placeholder", return_value="?"),
                patch.object(solar_analysis, "database_backend", return_value="sqlite"),
            ):
                inserted, updated = extractor.store_readings(connection, rows, source_name)
                extractor.record_run(
                    connection,
                    source_name,
                    "2026-01-02T00:05:00+02:00",
                    "2026-01-02T00:05:01+02:00",
                    len(rows), inserted, updated, 0, "success", "synthetic fixture",
                )
                extractor.save_checkpoint(connection, endpoint)
                solar_analysis.create_schema(connection, 20.0)
                solar_analysis.populate_daily(connection)
                solar_analysis.populate_hourly(connection)
            daily = connection.execute(
                """SELECT reading_count, is_complete_day, total_energy_kwh,
                          geyser_energy_kwh, non_geyser_energy_kwh
                   FROM daily_load_summary WHERE reading_date = '2026-01-01'"""
            ).fetchone()
            hourly = connection.execute(
                """SELECT COUNT(*), MIN(avg_total_energy_kwh), MAX(avg_total_energy_kwh),
                          MIN(avg_geyser_energy_kwh), MAX(avg_geyser_energy_kwh)
                   FROM hourly_load_profile"""
            ).fetchone()
            reading_count = connection.execute("SELECT COUNT(*) FROM meter_readings").fetchone()[0]
        finally:
            connection.close()

        self.assertEqual((inserted, updated, reading_count), (len(rows), 0, len(rows)))
        self.assertEqual(daily[0:2], (360, 1))
        self.assertAlmostEqual(daily[2], 24.0, places=6)
        self.assertAlmostEqual(daily[3], 12.0, places=6)
        self.assertAlmostEqual(daily[4], 12.0, places=6)
        self.assertEqual(hourly[0], 24)
        self.assertAlmostEqual(hourly[1], 1.0, places=6)
        self.assertAlmostEqual(hourly[2], 1.0, places=6)
        self.assertAlmostEqual(hourly[3], 0.5, places=6)
        self.assertAlmostEqual(hourly[4], 0.5, places=6)


if __name__ == "__main__":
    unittest.main()
