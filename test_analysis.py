"""Offline regression checks using small synthetic panels and temporary caches."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

import mr_data
import same_store
import weather_panel
from check_1317 import normal_moves
from noaa import monthly_total


class WeatherTests(unittest.TestCase):
    def test_choose_one_station_per_variable_across_years(self):
        base = pd.Period("2024-01", freq="M")
        now = base + 12
        near = pd.DataFrame({
            "store_id": ["A", "A", "B"],
            "station": ["far", "near", "near"],
            "rank": [1, 0, 0],
            "distance_km": [4, 1, 2],
        })
        gsom = pd.DataFrame({
            "station": ["near", "near", "far", "far"],
            "month": [base, now, base, now],
            "precip_mm": [np.nan, 100, 5, 12],
            "snow_mm": [8, 0, 1, 2],
        })
        radar = pd.DataFrame({
            "store_id": ["A", "B", "C"] * 2,
            "month": [base] * 3 + [now] * 3,
            "state": "RI", "lot_mapped": True, "images": 2, "z": [1, 2, 3, 4, 5, 6],
        })
        weather = weather_panel.store_weather(near, gsom)
        pairs = weather_panel.weather_pairs(radar, weather).set_index("store_id")
        self.assertEqual(len(pairs), 3)
        self.assertEqual(pairs.loc["A", "precip_station"], "far")
        self.assertEqual(pairs.loc["A", "snow_station"], "near")
        self.assertEqual(pairs.loc["A", "d_precip"], 7)
        self.assertEqual(pairs.loc["A", "d_snow"], -8)
        self.assertTrue(pd.isna(pairs.loc["B", "d_precip"]))
        self.assertEqual(pairs["has_weather"].to_dict(), {"A": True, "B": False, "C": False})

    def test_missing_or_flagged_totals_are_unknown(self):
        raw = pd.DataFrame({
            "SNOW": [0, 1, 2, 3, 4, -1, 5],
            "SNOW_ATTRIBUTES": [",T,,7", "0,,,W", "1,,,N", ",,X,W", None, ",,,W", ""],
        })
        totals = monthly_total(raw, "SNOW")
        self.assertEqual(totals.dropna().tolist(), [0, 1])
        self.assertTrue(monthly_total(raw, "PRCP").isna().all())

    def test_month_without_weather_leaves_a_gap_and_no_quarter(self):
        pairs = pd.DataFrame({
            "month": pd.period_range("2025-02", periods=3, freq="M"),
            "dz": [4, 10, 2], "dz_adj": [3, np.nan, 1], "has_weather": [True, False, True],
        })
        monthly, quarterly = weather_panel.index(pairs)
        self.assertEqual(monthly["n"].tolist(), [1, 0, 1])
        self.assertTrue(pd.isna(monthly["raw"].iloc[1]))
        self.assertTrue(quarterly.empty)


class IndexTests(unittest.TestCase):
    def test_same_store_change_and_composition_use_different_medians(self):
        base = pd.Period("2024-11", freq="M")
        now = base + 12
        panel = pd.DataFrame({
            "month": [base] * 4 + [now] * 5,
            "store_id": ["A", "B", "C", "D", "C", "B", "A", "D", "E"],
            "z": [0, 10, 20, 30, 19, 11, 12, np.nan, -10],
            "state": ["CA", "CA", "RI", "RI", "RI", "CA", "CA", "RI", "CA"],
            "lot_mapped": True, "images": 3,
        })
        result = same_store.compare(panel, now, base, np.random.default_rng(0))
        self.assertEqual(result["n_matched"], 3)
        self.assertEqual(result["same_store"], 1)  # median of 12, 1, -1
        self.assertEqual(result["matched_medians"], 2)  # 12 - 10
        self.assertEqual(result["all_store"], -3.5)  # 11.5 - 15
        self.assertEqual(result["composition"], -5.5)

    def test_quarters_require_three_distinct_complete_months(self):
        monthly = pd.DataFrame({
            "raw": [1, 2, 3, 4, 5, 6, 7],
            "adjusted": [2, 3, 4, 5, np.nan, 7, 8],
        }, index=pd.period_range("2024-11", periods=7, freq="M"))
        quarterly = same_store.quarterly_means(monthly)
        self.assertEqual(quarterly.index.tolist(), ["FY2025 Q4"])
        self.assertEqual(quarterly.iloc[0].tolist(), [2, 3])
        with self.assertRaises(ValueError):
            same_store.quarterly_means(monthly.iloc[[0, 1, 1]])

    def test_normal_moves_exclude_gaps_and_closure(self):
        months = pd.PeriodIndex(["2024-05", "2024-06", "2024-08", "2024-09",
                                 "2025-02", "2025-03", "2025-04"], freq="M")
        z = pd.Series([1, 2, 50, 0, 0, 20, 17], index=months)
        self.assertEqual(normal_moves(z).tolist(), [1, -3])

    def test_weighted_median_matches_ordinary_median_for_equal_weights(self):
        self.assertEqual(same_store.weighted_median([5, 1, 3, 8], [1, 1, 1, 1]), 4)
        self.assertEqual(same_store.weighted_median([1, 5, 9], [0, 3, 1]), 5)
        with self.assertRaises(ValueError):
            same_store.weighted_median([1, 2], [np.nan, 1])


class CacheTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        cache_patch = patch.object(mr_data, "CACHE_DIR", self.cache)
        cache_patch.start()
        self.addCleanup(cache_patch.stop)

    @patch("mr_data._post")
    def test_cache_only_miss_never_contacts_api(self, post):
        with self.assertRaises(FileNotFoundError):
            mr_data.query(["store_id"], cache_only=True)
        with self.assertRaises(FileNotFoundError):
            same_store.load_month(pd.Period("2025-03", "M"), cache_only=True)
        post.assert_not_called()

    @patch("mr_data.print", create=True)
    @patch("mr_data._post")
    def test_unpinned_query_rejects_mixed_pages_before_caching(self, post, _print):
        post.side_effect = [
            {"table": {"version_id": "first"}, "columns": [{"name": "z"}],
             "rows": [{"z": 1}], "next_cursor": "next"},
            {"table": {"version_id": "second"}, "columns": [{"name": "z"}],
             "rows": [{"z": 2}], "next_cursor": None},
        ]
        with self.assertRaisesRegex(ValueError, "version"):
            mr_data.query(["z"], check_version=False)
        self.assertEqual(list(self.cache.iterdir()), [])

    @patch("mr_data.print", create=True)
    @patch("mr_data._post")
    def test_repeated_cursor_stops_download_without_caching(self, post, _print):
        post.return_value = {
            "table": {"version_id": "first"}, "columns": [{"name": "z"}],
            "rows": [{"z": 1}], "next_cursor": "same",
        }
        with self.assertRaisesRegex(RuntimeError, "cursor"):
            mr_data.query(["z"], opening_version_id="first")
        self.assertEqual(post.call_count, 2)
        self.assertEqual(list(self.cache.iterdir()), [])

    @patch("mr_data.print", create=True)
    @patch("mr_data._post")
    def test_cache_checks_the_full_version_even_with_a_shared_prefix(self, post, _print):
        post.return_value = {
            "table": {"version_id": "12345678-first"}, "columns": [{"name": "z"}],
            "rows": [{"z": 5}], "next_cursor": None,
        }
        mr_data.query(["z"], opening_version_id="12345678-first")
        cached = mr_data.query(["z"], opening_version_id="12345678-first", cache_only=True)
        self.assertEqual(cached["z"].tolist(), [5])
        with self.assertRaises(FileNotFoundError):
            mr_data.query(["z"], opening_version_id="12345678-second", cache_only=True)
        post.assert_called_once()

    @patch("mr_data._post")
    def test_pinned_aggregate_rejects_wrong_version_even_if_empty(self, post):
        post.return_value = {"table": {"version_id": "wrong"}, "columns": [], "rows": []}
        with self.assertRaisesRegex(ValueError, "version"):
            mr_data.aggregate(["state"], [{"function": "count"}], opening_version_id="expected")
        self.assertEqual(list(self.cache.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
