# -*- coding: utf-8 -*-
"""Deterministic policy tests; numeric fixtures are synthetic, NOT real prices.

Run: PYTHONDONTWRITEBYTECODE=1 python -m unittest -v test_history
Live availability is audited separately; passing synthetic parser tests never
means Investing delivered live daily prices.
"""
import copy
import json
import sys
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import historical as h

NOW = datetime.fromisoformat("2026-11-18T11:00:00+08:00")
DATES = ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-16", "2026-11-17"]


def fixture_history(dates=None):
    """Explicit synthetic values used solely to test data isolation/policy."""
    dates = dates or DATES
    records = {}
    for key, seed in (("gold", 100), ("comex", 110), ("dxy", 10), ("us10y", 4), ("tips10", 2)):
        records[key] = [{"date": d, "asof": d, "value": seed + i / 10, "status": "ok"}
                        for i, d in enumerate(dates)]
    return {"schema": h.SCHEMA, "status": "ok", "records": records,
            "sources": {}, "calendar": {"status": "missing"}}


class CompletedDatesTests(unittest.TestCase):
    def test_beijing_morning_is_previous_ny_completed_day(self):
        result = h.build_compare({}, NOW)
        self.assertEqual(result["dates"], DATES)
        self.assertEqual(len(result["baselines"]), 6)
        self.assertTrue(result["policy"]["calendar_missing"])
        self.assertEqual(result["quality"]["status"], "incomplete")
        self.assertTrue(all(b["gold"] is None for b in result["baselines"]))

    def test_before_17_excludes_today_even_when_downloaded(self):
        hist = fixture_history(DATES + ["2026-11-18"])
        result = h.build_compare({"history": hist}, "2026-11-18T16:59:59-05:00")
        self.assertEqual(result["dates"], DATES)
        self.assertNotIn("2026-11-18", result["dates"])

    def test_at_17_accepts_today(self):
        result = h.build_compare({}, "2026-11-18T17:00:00-05:00")
        self.assertEqual(result["dates"][-1], "2026-11-18")
        self.assertEqual(result["dates"][0], "2026-11-11")

    def test_weekend_excluded_saturday_and_sunday(self):
        for now in ("2026-11-14T20:00:00-05:00", "2026-11-15T20:00:00-05:00"):
            dates = h.build_compare({}, now)["dates"]
            self.assertEqual(dates[-1], "2026-11-13")
            self.assertTrue(all(datetime.fromisoformat(d).weekday() < 5 for d in dates))

    def test_monday_before_close_uses_friday(self):
        result = h.build_compare({}, "2026-11-16T16:00:00-05:00")
        self.assertEqual(result["dates"][-1], "2026-11-13")

    def test_dst_ny_not_fixed_utc_offset(self):
        self.assertEqual(h.build_compare({}, "2026-07-14T20:59:59+00:00")["dates"][-1], "2026-07-13")
        self.assertEqual(h.build_compare({}, "2026-07-14T21:00:00+00:00")["dates"][-1], "2026-07-14")
        self.assertEqual(h.build_compare({}, "2026-11-18T21:59:59+00:00")["dates"][-1], "2026-11-17")

    def test_naive_application_time_is_beijing(self):
        result = h.build_compare({}, datetime(2026, 11, 18, 11))
        self.assertEqual(result["dates"], DATES)
        self.assertEqual(result["policy"]["naive_now_timezone"], "Asia/Shanghai")

    def test_verified_cme_full_closure_only(self):
        hist = fixture_history()
        hist["calendar"] = {"status": "verified", "source": "CME verified metals holiday fixture",
                            "url": h.CME_URL, "verified_at": "2026-11-01T12:00:00Z",
                            "coverage_start": "2026-11-01", "coverage_end": "2026-11-30",
                            "closed_dates": ["2026-11-12"]}
        result = h.build_compare({"history": hist}, NOW)
        self.assertNotIn("2026-11-12", result["dates"])
        self.assertIn("2026-11-09", result["dates"])
        self.assertEqual(len(result["dates"]), 6)
        self.assertFalse(result["policy"]["calendar_missing"])

    def test_unverified_holidays_not_accepted(self):
        hist = fixture_history()
        hist["calendar"] = {"status": "verified", "source": "US business calendar",
                            "url": "https://example.com/calendar", "closed_dates": ["2026-11-11"],
                            "coverage_start": "2026-11-01", "coverage_end": "2026-11-30"}
        self.assertIn("2026-11-11", h.build_compare({"history": hist}, NOW)["dates"])

    def test_downloaded_gold_calendar_supported_with_coverage(self):
        hist = fixture_history(["2026-11-09"] + DATES)
        hist["calendar"] = {"status": "verified", "kind": "downloaded_gold_dates",
                            "url": h.URLS["gold"], "dates": ["2026-11-09"] + DATES,
                            "coverage_start": "2026-11-09", "coverage_end": "2026-11-17"}
        self.assertEqual(h.build_compare({"history": hist}, NOW)["dates"], DATES)

    def test_old_download_cannot_be_last_six(self):
        old = ["2026-10-15", "2026-10-16", "2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22"]
        hist = fixture_history(old)
        hist["calendar"] = {"status": "verified", "kind": "downloaded_gold_dates", "url": h.URLS["gold"],
                            "dates": old, "coverage_start": old[0], "coverage_end": old[-1]}
        result = h.build_compare({"history": hist}, NOW)
        self.assertEqual(result["dates"], DATES)
        self.assertTrue(all(b["gold"] is None for b in result["baselines"]))
        self.assertTrue(result["policy"]["calendar_missing"])


class HistoryValuesTests(unittest.TestCase):
    def test_veterans_bond_only_gold_still_present(self):
        result = h.build_compare({"history": fixture_history()}, NOW)
        row = next(b for b in result["baselines"] if b["date"] == "2026-11-11")
        self.assertIsNotNone(row["gold"])
        self.assertIsNotNone(row["comex"])
        self.assertIsNotNone(row["dxy"])
        for key in ("us10y", "tips10", "bei10"):
            self.assertIsNone(row[key])
            self.assertEqual(row["metadata"][key]["status"], "closed")

    def test_rows_metadata_every_cell_and_compatibility(self):
        result = h.build_compare({"history": fixture_history()}, NOW)
        for b in result["baselines"]:
            for r in result["rows"]:
                self.assertIn(r["key"], b)
                m = b["metadata"][r["key"]]
                self.assertTrue({"status", "source", "url", "asof", "close_basis", "reason"} <= set(m))
            self.assertEqual(b["meta"], b["metadata"])
        self.assertTrue(all({"key", "label", "dp", "unit", "higher_is_bull"} <= set(r) for r in result["rows"]))

    def test_legacy_manual_realtime_snapshots_never_used(self):
        raw = {"history": {"baselines": [{"date": d, "gold": 999, "score": 99} for d in DATES]},
               "tv": {"values": {"gold_spot": {"price": 999}}},
               "manual": {"spdr": 999}, "usty": {"us10y": 9, "tips10": 8, "bei10": 1}}
        result = h.build_compare(raw, NOW)
        self.assertEqual(result["dates"], DATES)
        self.assertTrue(all(b["gold"] is None and b["score"] is None and b["spdr"] is None for b in result["baselines"]))

    def test_same_day_required_no_forward_fill_no_lone_bei(self):
        hist = fixture_history()
        hist["records"]["tips10"] = [r for r in hist["records"]["tips10"] if r["date"] != "2026-11-12"]
        raw = {"history": hist, "usty": {"history": [{"date": "2026-11-12", "bei10": 77}]}}
        row = h.build_compare(raw, NOW)["baselines"][2]
        self.assertIsNotNone(row["us10y"])
        self.assertIsNone(row["tips10"])
        self.assertIsNone(row["bei10"])

    def test_raw_usty_history_iso_daily_records(self):
        raw = {"usty": {"status": "ok", "history": [
            {"date": "2026-11-17", "us10y": 5.10, "tips10": 2.89, "bei10": 555},
            {"date": "2026-11-11", "us10y": 9, "tips10": 8}]}}
        rows = h.build_compare(raw, NOW)["baselines"]
        self.assertAlmostEqual(rows[-1]["bei10"], 2.21)
        self.assertEqual(rows[-1]["metadata"]["tips10"]["asof"], "2026-11-17")
        self.assertIsNone(rows[1]["us10y"])

    def test_official_raw_usty_history_can_supply_failed_download(self):
        hist = {"records": {}, "sources": {"us10y": {"status": "failed", "reason": "timeout"},
                                             "tips10": {"status": "failed", "reason": "timeout"}}}
        raw = {"history": hist, "usty": {"status": "ok", "history": [
            {"date": "2026-11-17", "us10y": 5.10, "tips10": 2.89}]}}
        row = h.build_compare(raw, NOW)["baselines"][-1]
        self.assertAlmostEqual(row["bei10"], 2.21)
        raw["usty"]["status"] = "failed"
        self.assertIsNone(h.build_compare(raw, NOW)["baselines"][-1]["us10y"])

    def test_mismatched_asof_rejected(self):
        hist = fixture_history()
        hist["records"]["tips10"][-1]["asof"] = "2026-11-16"
        row = h.build_compare({"history": hist}, NOW)["baselines"][-1]
        self.assertIsNone(row["tips10"])
        self.assertIsNone(row["bei10"])
        self.assertEqual(row["metadata"]["tips10"]["status"], "invalid")

    def test_order_dedup_and_conflicting_same_day_null(self):
        hist = fixture_history()
        hist["records"]["gold"].reverse()
        hist["records"]["gold"].append(copy.deepcopy(hist["records"]["gold"][0]))
        result = h.build_compare({"history": hist}, NOW)
        self.assertEqual(result["dates"], DATES)
        self.assertEqual(len(result["baselines"]), 6)
        self.assertEqual(result["baselines"][-1]["gold"], 100.5)
        hist["records"]["gold"].append({"date": DATES[-1], "asof": DATES[-1], "value": 900})
        row = h.build_compare({"history": hist}, NOW)["baselines"][-1]
        self.assertIsNone(row["gold"])
        self.assertEqual(row["metadata"]["gold"]["status"], "conflict")

    def test_future_report_and_intraday_cannot_leak(self):
        hist = fixture_history()
        hist["records"]["gold"][-1]["available_at"] = "2026-11-18T08:00:00-05:00"
        hist["records"]["comex"][-1]["is_intraday"] = True
        row = h.build_compare({"history": hist}, NOW)["baselines"][-1]
        self.assertIsNone(row["gold"])
        self.assertIsNone(row["comex"])
        self.assertEqual(row["metadata"]["gold"]["status"], "not_available")

    def test_failed_source_null_and_url_reason(self):
        hist = fixture_history()
        hist["sources"]["gold"] = {"status": "failed", "url": h.URLS["gold"], "reason": "HTTP 403"}
        result = h.build_compare({"history": hist}, NOW)
        self.assertTrue(all(b["gold"] is None for b in result["baselines"]))
        for b in result["baselines"]:
            self.assertEqual(b["metadata"]["gold"]["status"], "failed")
            self.assertEqual(b["metadata"]["gold"]["reason"], "HTTP 403")
            self.assertEqual(b["metadata"]["gold"]["url"], h.URLS["gold"])

    def test_stale_cache_metadata_is_visible(self):
        hist = fixture_history()
        hist["_stale"] = True
        result = h.build_compare({"history": hist}, NOW)
        self.assertTrue(result["quality"]["cache_stale"])
        self.assertEqual(result["baselines"][-1]["metadata"]["gold"]["status"], "stale")

    def test_finite_numeric_only(self):
        for bad in (float("nan"), float("inf"), True, "1,23", "N/A"):
            hist = fixture_history()
            hist["records"]["gold"][-1]["value"] = bad
            self.assertIsNone(h.build_compare({"history": hist}, NOW)["baselines"][-1]["gold"])

    def test_only_numeric_color_no_bullish_semantics(self):
        result = h.build_compare({"history": fixture_history()}, NOW)
        row = result["baselines"][-1]
        for key in ("gold", "dxy", "us10y", "tips10"):
            self.assertEqual(row["colors"][key], "red")
        self.assertTrue(all(r["higher_is_bull"] for r in result["rows"]))
        self.assertEqual(result["baselines"][2]["colors"]["us10y"], "neutral")

    def test_build_is_pure_network_and_cache_free(self):
        raw = {"history": fixture_history()}
        before = copy.deepcopy(raw)
        with patch.object(h.requests, "get", side_effect=AssertionError("network forbidden")), \
                patch.object(h, "fetch_history", side_effect=AssertionError("cache call forbidden")):
            h.build_compare(raw, NOW)
        self.assertEqual(raw, before)


class PublicationTests(unittest.TestCase):
    def test_cftc_report_date_not_release_date_no_lookahead(self):
        hist = fixture_history()
        hist["records"]["cftc_net"] = [
            {"date": "2026-11-03", "value": 12, "available_at": "2026-11-06T15:30:00-05:00"},
            {"date": "2026-11-10", "value": 23, "available_at": "2026-11-13T15:30:00-05:00"}]
        result = h.build_compare({"history": hist}, NOW)
        self.assertEqual([b["cftc_net"] for b in result["baselines"]], [12, 12, 12, 23, 23, 23])
        self.assertEqual(result["baselines"][3]["metadata"]["cftc_net"]["asof"], "2026-11-10")

    def test_cftc_revision_does_not_rewrite_prepublication_columns(self):
        hist = fixture_history()
        hist["records"]["cftc_net"] = [
            {"date": "2026-11-10", "value": 23, "available_at": "2026-11-13T15:30:00-05:00"},
            {"date": "2026-11-10", "value": 24, "available_at": "2026-11-17T10:00:00-05:00"}]
        rows = h.build_compare({"history": hist}, NOW)["baselines"]
        self.assertEqual(rows[3]["cftc_net"], 23)
        self.assertEqual(rows[4]["cftc_net"], 23)
        self.assertEqual(rows[5]["cftc_net"], 24)

    def test_failed_cftc_source_never_supplies_value(self):
        raw = {"cftc": {"status": "failed", "history": [
            {"date": "2026-11-10", "net": 23, "available_at": "2026-11-13T15:30:00-05:00"}]}}
        self.assertTrue(all(b["cftc_net"] is None for b in h.build_compare(raw, NOW)["baselines"]))

    def test_cftc_after_17_not_same_day(self):
        hist = fixture_history()
        hist["records"]["cftc_net"] = [{"date": "2026-11-10", "value": 23, "available_at": "2026-11-13T17:00:01-05:00"}]
        result = h.build_compare({"history": hist}, NOW)
        self.assertIsNone(result["baselines"][3]["cftc_net"])
        self.assertEqual(result["baselines"][4]["cftc_net"], 23)

    def test_cftc_missing_date_only_or_naive_release_rejected(self):
        for stamp in (None, "2026-11-13", "2026-11-13T15:30:00"):
            raw = {"cftc": {"net": 999, "history": [{"date": "2026-11-10", "net": 23, "available_at": stamp}]}}
            self.assertTrue(all(b["cftc_net"] is None for b in h.build_compare(raw, NOW)["baselines"]))

    def test_cftc_unavailable_future_report(self):
        raw = {"cftc": {"history": [{"date": "2026-11-17", "net": 99, "available_at": "2026-11-20T15:30:00-05:00"}]}}
        self.assertTrue(all(b["cftc_net"] is None for b in h.build_compare(raw, NOW)["baselines"]))

    def test_conflicting_cftc_same_release_rejected(self):
        hist = fixture_history()
        hist["records"]["cftc_net"] = [
            {"date": "2026-11-10", "value": 23, "available_at": "2026-11-13T15:30:00-05:00"},
            {"date": "2026-11-10", "value": 24, "available_at": "2026-11-13T15:30:00-05:00"}]
        self.assertIsNone(h.build_compare({"history": hist}, NOW)["baselines"][-1]["cftc_net"])


class ParserAndCacheTests(unittest.TestCase):
    def test_explicit_table_date_price_reordered_not_positional(self):
        html = '<table><thead><tr><th>Open</th><th>Price</th><th>Date</th></tr></thead><tbody><tr><td>99</td><td>1,234.50</td><td>Nov 17, 2026</td></tr><tr><td>98</td><td>1,233.00</td><td>Nov 16, 2026</td></tr></tbody></table>'
        rows = h.parse_investing(html)
        self.assertEqual([r["date"] for r in rows], ["2026-11-16", "2026-11-17"])
        self.assertEqual(rows[-1]["value"], 1234.5)

    def test_date_format_not_guessed_epoch_or_relative(self):
        html = '<table><tr><th>Date</th><th>Close</th></tr><tr><td>Today</td><td>99</td></tr><tr><td>1794952800</td><td>99</td></tr></table>'
        with self.assertRaises(ValueError):
            h.parse_investing(html)

    def test_next_explicit_column_descriptors(self):
        payload = {"props": {"columns": [{"key": "a", "label": "Date"}, {"key": "b", "label": "Close"}],
                              "data": [{"a": "2026-11-17", "b": "123.45"}]}}
        html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload) + '</script>'
        self.assertEqual(h.parse_investing(html)[0]["value"], 123.45)

    def test_next_undocumented_mapping_rejected(self):
        payload = {"historicalData": [{"rowDate": "Nov 17, 2026", "last_close": "123.45", "timestamp": 1794952800}]}
        html = '<script id="__NEXT_DATA__">' + json.dumps(payload) + '</script>'
        with self.assertRaises(ValueError):
            h.parse_investing(html)

    def test_access_challenge_not_a_price_table(self):
        for html in ("403", "<html><title>Just a moment...</title></html>", "<table><tr><th>Time</th><th>Last</th></tr></table>"):
            with self.assertRaises(ValueError):
                h.parse_investing(html)

    def test_treasury_printed_headers_date_case(self):
        nominal = 'Date,"1 Mo","10 Yr","30 Yr"\n11/17/2026,4.0,5.10,5.46\n11/10/2026,4.0,4.98,5.35\n'
        real = 'Date,"5 YR","10 YR"\n11/17/2026,2.64,2.89\n'
        self.assertEqual(h.parse_treasury_csv(nominal)[-1]["value"], 5.10)
        self.assertEqual(h.parse_treasury_csv(real)[-1]["value"], 2.89)
        with self.assertRaises(ValueError):
            h.parse_treasury_csv('<html>access denied</html>')

    def test_download_403_one_request_no_retry(self):
        response = types.SimpleNamespace(status_code=403, text="403")
        with patch.object(h.requests, "get", return_value=response) as get:
            records, source = h._download(h.URLS["gold"], h.parse_investing, "Investing", h.BASIS["gold"])
        self.assertEqual(records, [])
        self.assertEqual(source["status"], "failed")
        self.assertEqual(source["http_status"], 403)
        get.assert_called_once()

    def test_default_fetch_cache_miss_no_network(self):
        seen = {}
        def cached(key, ttl, fn, force=False, allow_refresh=True):
            seen.update(key=key, ttl=ttl, force=force, allow_refresh=allow_refresh)
            return fn()
        stub = types.SimpleNamespace(cached=cached)
        with patch.dict(sys.modules, {"sources": stub}), \
                patch.object(h.requests, "get", side_effect=AssertionError("request network forbidden")):
            result = h.fetch_history()
        self.assertEqual(seen, {"key": "daily_history", "ttl": 3600, "force": False, "allow_refresh": False})
        self.assertEqual(result["status"], "missing")

    def test_cached_baselines_reproject_after_new_day_cutoff(self):
        cached_value = fixture_history()
        cached_value["baselines"] = [{"date": "2026-10-15", "gold": 999}]
        def cached(*args, **kwargs):
            return cached_value
        with patch.dict(sys.modules, {"sources": types.SimpleNamespace(cached=cached)}), \
                patch.object(h, "_now", return_value=datetime.fromisoformat("2026-11-18T17:00:00-05:00")):
            result = h.fetch_history()
        self.assertEqual(result["dates"][-1], "2026-11-18")
        self.assertEqual(len(result["baselines"]), 6)
        self.assertIsNone(result["baselines"][-1]["gold"])
        self.assertNotIn("2026-10-15", result["dates"])

    def test_background_force_routes_remote_to_project_cache(self):
        expected = fixture_history()
        def cached(key, ttl, fn, force=False, allow_refresh=True):
            self.assertTrue(force)
            self.assertFalse(allow_refresh)
            self.assertEqual(key, "daily_history")
            return fn()
        with patch.dict(sys.modules, {"sources": types.SimpleNamespace(cached=cached)}), \
                patch.object(h, "_fetch_remote", return_value=expected) as remote:
            result = h.fetch_history(force=True)
        self.assertEqual(result["records"], expected["records"])
        remote.assert_called_once()


if __name__ == "__main__":
    unittest.main()
