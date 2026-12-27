import csv
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from datetime import date, datetime
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import solar_outage_simulation as outage
import solar_pvgis_simulation as pvgis
import solar_web


class SolarSimulationTests(unittest.TestCase):
    def test_aircon_is_enabled_by_default_and_can_be_disabled(self):
        defaults = {
            "battery_kwh": 15.0,
            "reserve_frac": 0.2,
            "inverter_kw": 10.0,
            "geyser_max_kw": 2.0,
        }
        with patch.object(sys, "argv", ["solar_pvgis_simulation.py"]):
            self.assertTrue(pvgis.parse_args(defaults).include_aircon)
        with patch.object(sys, "argv", ["solar_pvgis_simulation.py", "--no-aircon"]):
            self.assertFalse(pvgis.parse_args(defaults).include_aircon)

    def test_unused_geyser_restart_option_is_removed(self):
        defaults = {
            "battery_kwh": 15.0,
            "reserve_frac": 0.2,
            "inverter_kw": 10.0,
            "geyser_max_kw": 2.0,
        }
        with patch.object(
            sys,
            "argv",
            ["solar_pvgis_simulation.py", "--geyser-restart-kw", "1.5"],
        ), self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            pvgis.parse_args(defaults)

    def test_pv_profile_combines_east_and_west_local_hour_data(self):
        stamp = datetime(2023, 1, 1, 10, tzinfo=ZoneInfo("Africa/Johannesburg"))
        east = {stamp: 1.25}
        west = {stamp: 2.5}
        with (
            patch.object(
                pvgis,
                "fetch_pvgis",
                side_effect=[({}, "east.json", True), ({}, "west.json", True)],
            ),
            patch.object(pvgis, "pvgis_hourly", side_effect=[east, west]),
        ):
            result, east_source, west_source = pvgis.build_pv_profile(
                2023,
                {"east_kwp": 3.5, "west_kwp": 3.5},
                None,
                no_download=True,
            )
        self.assertEqual(result, {(stamp.date(), stamp.hour): 3.75})
        self.assertEqual(east_source, ("east.json", True))
        self.assertEqual(west_source, ("west.json", True))

    def test_outage_uses_surplus_for_ac_only_after_battery_and_geyser(self):
        day = date(2023, 1, 1)
        args = SimpleNamespace(
            start_soc_mode="full",
            battery_kwh=10.0,
            reserve=0.2,
            geyser_max_kw=2.0,
            aircon_profile={(day, 12): 3.0},
        )
        profile = {
            "non_geyser_kwh": 1.0,
            "hourly_non_geyser": {h: 0.0 for h in range(24)},
        }
        projection = {(1, 1): {"non_geyser_kwh": 0.0, "geyser_kwh": 1.0}}
        result = outage.simulate_outage(
            {(day, 12): 4.0}, profile, projection, args, 0, 1,
            [{"date": day.isoformat(), "end_soc_kwh": 10.0}],
        )
        self.assertEqual(result["geyser_heated_kwh"], 1.0)
        self.assertEqual(result["aircon_available_kwh"], 3.0)
        self.assertEqual(result["aircon_served_kwh"], 3.0)
        self.assertEqual(result["curtailed_kwh"], 0.0)
        self.assertEqual(result["unserved_house_kwh"], 0.0)

    def test_outage_does_not_use_battery_for_ac(self):
        day = date(2023, 1, 1)
        args = SimpleNamespace(
            start_soc_mode="normal",
            battery_kwh=10.0,
            reserve=0.2,
            geyser_max_kw=2.0,
            aircon_profile={(day, 12): 3.0},
        )
        profile = {
            "non_geyser_kwh": 1.0,
            "hourly_non_geyser": {h: 0.0 for h in range(24)},
        }
        projection = {(1, 1): {"non_geyser_kwh": 0.0, "geyser_kwh": 0.0}}
        result = outage.simulate_outage(
            {}, profile, projection, args, 1, 1,
            [
                {"date": "2022-12-31", "end_soc_kwh": 3.0},
                {"date": day.isoformat(), "end_soc_kwh": 3.0},
            ],
        )
        self.assertEqual(result["start_soc_kwh"], 3.0)
        self.assertEqual(result["aircon_served_kwh"], 0.0)
        self.assertEqual(result["battery_discharge_kwh"], 0.0)

    def test_normal_soc_baseline_receives_aircon_profile(self):
        expected_profile = {(date(2023, 1, 1), 12): 1.5}
        args = SimpleNamespace(
            battery_kwh=10.0,
            reserve=0.2,
            inverter_kw=5.0,
            geyser_max_kw=2.0,
            aircon_profile=expected_profile,
        )
        captured = {}

        def simulate_year(pv, load_profile, projection, model_args, year):
            captured["aircon_profile"] = model_args.aircon_profile
            return [], {"load": 0.0, "grid": 0.0}, {}, 10.0, 10.0

        model = SimpleNamespace(simulate_year=simulate_year)
        outage.simulate_normal_year(model, {}, {}, {}, args, 2023)
        self.assertEqual(captured["aircon_profile"], expected_profile)

    def test_battery_sensitivity_data_reports_ac_and_marginal_savings(self):
        fields = [
            "battery_kwh", "annual_pv_kwh", "annual_load_kwh", "annual_aircon_kwh",
            "annual_grid_kwh", "annual_curtailed_kwh", "annual_battery_charge_kwh",
            "annual_battery_discharge_kwh", "annual_pv_direct_kwh",
            "annual_pv_to_geyser_kwh", "june_pv_kwh", "june_grid_kwh",
            "june_curtailed_kwh", "min_soc_kwh", "max_soc_kwh",
            "worst_14d_grid_kwh", "worst_14d_start", "worst_14d_end",
            "worst_14d_min_soc_kwh",
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "solar report" / "battery sensitivity"
            output.mkdir(parents=True)
            path = output / "battery sensitivity 2023.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for capacity, grid in [(10, 500), (15, 400)]:
                    writer.writerow({
                        "battery_kwh": capacity,
                        "annual_pv_kwh": 9000,
                        "annual_load_kwh": 6400,
                        "annual_aircon_kwh": 1292,
                        "annual_grid_kwh": grid,
                        "annual_curtailed_kwh": 3000,
                        "june_grid_kwh": 200,
                        "min_soc_kwh": 3,
                        "worst_14d_grid_kwh": 100,
                        "worst_14d_start": "2023-06-01",
                        "worst_14d_end": "2023-06-14",
                    })
            with patch.object(solar_web, "ROOT", root):
                data = solar_web.battery_sensitivity_data()

        self.assertTrue(data["aircon_included"])
        self.assertEqual(data["aircon_kwh"], 1292.0)
        self.assertEqual(data["cases"][1]["annual_grid_saved_kwh"], 100.0)
        self.assertEqual(data["cases"][1]["grid_saved_per_added_kwh"], 20.0)


if __name__ == "__main__":
    unittest.main()
