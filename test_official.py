# -*- coding: utf-8 -*-
"""一手源接入回归测试：准入、单位、失效源隔离。"""
import unittest
from datetime import datetime, timezone, timedelta
import scoring, monitoring, source_registry


def d(days):
    """相对今日的 ISO 观察日：夹具不因系统时钟推进而过期（新鲜度测试用）。"""
    return (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()


class OfficialSourceTests(unittest.TestCase):
    def base_raw(self):
        now = datetime.now(timezone.utc)
        ts = now.timestamp()
        return {
            "tv": {"status": "ok", "_ts": ts, "values": {"gold_spot": {"status": "ok", "price": 3742}}},
            "extra": {
                "nyfed_rates": {"status": "ok", "_ts": ts, "source": "NY Fed",
                                "rates": {
                                    "sofr": {"status": "ok", "value": 3.92, "asof": d(2)},
                                    "effr": {"status": "ok", "value": 3.88, "asof": d(2)},
                                    "iorb": {"status": "ok", "value": 3.90, "asof": d(2)},
                                    "fed_funds_target": {"status": "ok", "value": 4.0, "asof": d(2)},
                                    "rrp": {"status": "ok", "value_bn": 0.331, "asof": d(2)},
                                }},
                "eia_wti": {"status": "ok", "_ts": ts, "source": "EIA", "asof": d(2), "wti": 89.53},
                "fiscal": {"status": "ok", "_ts": ts, "source": "Treasury", "asof": d(2),
                           "debt_tn": 40.715, "net_interest_tn": 1.454},
                "wgc": {"status": "ok", "_ts": ts, "source": "WGC",
                        "global_etf": {"status": "ok", "value": 4275.2, "asof": d(8)},
                        "spot": {"status": "ok", "value": 3722.54, "asof": d(1) + " 04:59:25"}},
                "lbma": {"status": "ok", "_ts": ts, "source": "LBMA", "asof": d(2), "am": 3770.25},
                "cboe_vix": {"status": "ok", "_ts": ts, "source": "CBOE", "asof": d(2), "vix": 24.56},
                "ecb_fx": {"status": "ok", "_ts": ts, "source": "ECB", "asof": d(2), "usd_per_eur": 1.0968},
                "bea_core_pce": {"status": "ok", "_ts": ts, "source": "U.S. BEA", "asof": d(20),
                                 "core_pce_yoy": 3.1, "pce_yoy": 3.6},
                "chicago_nfci": {"status": "ok", "_ts": ts, "source": "Chicago Fed", "asof": d(5),
                                 "nfci": -0.478, "credit": -0.013, "risk": -0.527},
                "fed_balance": {"status": "ok", "_ts": ts, "source": "Fed H.4.1", "asof": d(7),
                                "total_assets_mn": 6758867.0, "total_assets_tn": 6.759},
                "wgc_cb_monthly": {"status": "ok", "_ts": ts, "source": "WGC", "asof": d(10),
                                   "value": 61.0, "period": "September 2026"},
                "ff_futures": {"status": "ok", "_ts": ts, "source": "CBOT ZQ", "implied_rate": 4.075,
                               "future_price": 95.925},
                "hy_oas_static": {"status": "ok", "_ts": ts, "source": "ICE BofA/FRED 静态快照",
                                  "asof": d(3), "value": 3.43, "scrape_mode": "static_snapshot"},
                "pce_surprise_static": {"status": "ok", "_ts": ts, "source": "BEA + 媒体共识静态快照",
                                  "asof": d(40), "release_date": d(35), "value": 0.0,
                                  "scrape_mode": "static_snapshot"},
                "fred_static": {"status": "ok", "_ts": ts, "source": "FRED 断连序列静态核录",
                                "PAYEMS": {"status": "ok", "value": 159293.0, "unit": "千人", "asof": "2026-10", "source": "BLS"},
                                "DTWEXBGS": {"status": "ok", "value": 122.6503, "unit": "指数", "asof": d(3), "source": "Fed H.10"},
                                "GFDEGDQ188S": {"status": "ok", "value": 121.18773, "unit": "%GDP", "asof": d(150), "source": "OMB/FRED"}},
            },
            "spdr": {"status": "ok", "_ts": ts, "source": "SPDR 官方档案静态抓取", "asof": d(2),
                     "holding_tonnes": 1044.12, "change_5_sessions": 3.04, "change_basis": "5_sessions"},
            "fred": {"status": "failed", "values": {}},
            "manual": {"values": {"items": {}}},
        }

    def test_primary_fields_admitted_from_official(self):
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        for k in ("fed_funds", "sofr", "iorb", "wti", "debt_tn", "net_interest_tn", "global_etf", "lbma_am"):
            self.assertEqual(q["fields"][k]["status"], "valid", k)
            self.assertIsNotNone(i[k], k)

    def test_observation_only_fields_registered(self):
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        for k in ("effr", "rrp_bn", "usd_per_eur", "obfr", "tgcr"):
            self.assertIn(k, q["fields"])
        self.assertEqual(round(i["rrp_bn"], 3), 0.331)

    def test_failed_primary_falls_back_not_fabricated(self):
        raw = self.base_raw()
        raw["extra"]["nyfed_rates"]["rates"]["sofr"]["status"] = "failed"
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertIsNone(i["sofr"])
        self.assertEqual(q["fields"]["sofr"]["status"], "unknown")

    def test_static_snapshot_hy_oas_admitted(self):
        """HY OAS 静态快照：FRED 失败时仍可从固化快照准入。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertEqual(round(i["hy_oas"], 2), 3.43)
        self.assertEqual(q["fields"]["hy_oas"]["status"], "valid")
        self.assertIn("静态快照", q["fields"]["hy_oas"]["source"])

    def test_hy_oas_unknown_when_static_missing(self):
        """静态快照缺席/失败：HY OAS 必须显式未知，不用伪造值。"""
        raw = self.base_raw()
        raw["extra"]["hy_oas_static"] = {"status": "failed", "error": "snapshot missing"}
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertIsNone(i["hy_oas"])
        self.assertEqual(q["fields"]["hy_oas"]["status"], "unknown")

    def test_spdr_static_snapshot_admitted(self):
        """SPDR 官方档案静态抓取：持仓吨数与5日变化均准入。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertEqual(round(i["spdr"], 2), 1044.12)
        self.assertEqual(q["fields"]["spdr"]["status"], "valid")
        self.assertEqual(q["fields"]["spdr_chg"]["status"], "valid")

    def test_static_snapshot_file_loads(self):
        """静态快照数据文件可读、值有限、带观察日与许可声明。"""
        import json, math, os
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "static_snapshot.json")
        doc = json.load(open(p, encoding="utf-8"))
        item = doc["items"]["hy_oas"]
        self.assertTrue(math.isfinite(item["value"]))
        self.assertTrue(item["asof"])
        self.assertIn("license_note", item)
        self.assertIn("scrape_mode", item)

    def test_removed_sources_not_allowed(self):
        allowed = source_registry.allowed_domains()
        for d in ("fred.stlouisfed.org", "cmegroup.com", "bloomberg.com", "reuters.com", "wsj.com"):
            self.assertNotIn(d, allowed)

    def test_official_sources_registered(self):
        names = [x["name"] for x in source_registry.config().get("official_sources", [])]
        for n in ("NY Fed Markets API", "Fed PRATES", "EIA WTI XLS", "LBMA prices", "WGC fsapi", "CBOE"):
            self.assertIn(n, names)
        for n in ("BEA Personal Income and Outlays", "Chicago Fed NFCI",
                  "Federal Reserve H.4.1", "WGC Central Bank Gold Statistics", "CBOT ZQ"):
            self.assertIn(n, names)

    def test_second_batch_fields_admitted(self):
        """第二批补全源在FRED失败时仍应准入为valid。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        fields = q["fields"]
        self.assertEqual(i["core_pce_yoy"], 3.1)
        self.assertEqual(i["global_cb_monthly_t"], 61.0)
        self.assertEqual(i["nfci"], -0.478)
        for k in ("core_pce_yoy", "pce_yoy", "nfci", "nfci_credit",
                  "fed_balance", "global_cb_monthly_t"):
            self.assertEqual(fields[k]["status"], "valid", k)

    def test_bea_core_pce_value_and_unit(self):
        """核心PCE同比取BEA一手值而非FRED，且为有限数。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        self.assertAlmostEqual(i["core_pce_yoy"], 3.1, places=2)
        self.assertAlmostEqual(i["pce_yoy"], 3.6, places=2)

    def test_global_cb_not_confused_with_pboc(self):
        """全球央行净购金(WGC)与中国央行月度增持(manual)口径分离。"""
        raw = self.base_raw()
        raw["manual"]["values"]["items"]["pboc_gold_reserve"] = {"monthly_add_tonnes": 23.0}
        i = scoring.build_indicators(raw)
        self.assertEqual(i["global_cb_monthly_t"], 61.0)   # WGC全球
        self.assertEqual(i["cb_monthly_t"], 23.0)           # PBOC中国

    def test_ff_implied_rate_is_observation_not_probability(self):
        """ZQ隐含利率是观察项，不能伪建成FedWatch概率。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertAlmostEqual(i["ff_implied_rate"], 4.075, places=3)
        self.assertTrue(q["fields"]["ff_implied_rate"].get("observation_only"))
        self.assertIsNone(i["prob_dec_hike"])  # 概率仍未知，未被ZQ值覆盖

    def test_second_batch_failure_falls_back_to_unknown(self):
        """一手源失败且FRED退出时，这些字段退回未知，不写脏值。"""
        raw = self.base_raw()
        raw["extra"]["bea_core_pce"]["status"] = "failed"
        raw["extra"]["chicago_nfci"]["status"] = "failed"
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertIsNone(i["core_pce_yoy"])
        self.assertIsNone(i["nfci"])
        self.assertEqual(q["fields"]["core_pce_yoy"]["status"], "unknown")
        self.assertEqual(q["fields"]["nfci"]["status"], "unknown")


    def test_pce_surprise_static_snapshot_admitted(self):
        """PCE 通胀意外静态快照：符合预期(0.0pp)可准入，R5 不误判为超预期。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertEqual(i["pce_surprise"], 0.0)
        self.assertEqual(q["fields"]["pce_surprise"]["status"], "valid")
        self.assertIn("静态快照", q["fields"]["pce_surprise"]["source"])

    def test_pce_surprise_unknown_when_snapshot_failed(self):
        """静态快照失效：pce_surprise 必须显式未知，R5 不触发。"""
        raw = self.base_raw()
        raw["extra"]["pce_surprise_static"] = {"status": "failed", "error": "snapshot missing"}
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertIsNone(i["pce_surprise"])
        self.assertEqual(q["fields"]["pce_surprise"]["status"], "unknown")

    def test_pce_surprise_static_file_loads(self):
        """静态快照文件含 pce_surprise 条目，值有限、带共识与观察日。"""
        import json, math, os
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "static_snapshot.json")
        doc = json.load(open(p, encoding="utf-8"))
        item = doc["items"]["pce_surprise"]
        self.assertTrue(math.isfinite(item["value"]))
        self.assertTrue(item["asof"])
        self.assertIn("consensus_yoy", item)
        self.assertIn("scrape_mode", item)

    def test_fred_static_series_admitted(self):
        """FRED 断连序列由静态核录接管：payems/dxy_broad/debt_gdp/rrp 应 valid。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertEqual(i["payems"], 159293.0)
        self.assertEqual(i["dxy_broad"], 122.6503)
        self.assertEqual(i["debt_gdp"], 121.18773)
        self.assertEqual(i["rrp"], 0.331)  # 回退纽约联储 value_bn
        for k in ("payems", "dxy_broad", "debt_gdp", "rrp"):
            self.assertEqual(q["fields"][k]["status"], "valid", k)

    def test_fred_static_failure_keeps_unknown(self):
        """静态快照失效：FRED 字段显式 unknown，不填 0、不用旧缓存洗白。"""
        raw = self.base_raw()
        raw["extra"]["fred_static"] = {"status": "failed", "error": "snapshot missing"}
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        self.assertIsNone(i["payems"])
        self.assertEqual(q["fields"]["payems"]["status"], "unknown")

    def test_transmission_surprise_and_official_ready(self):
        """传导链：已有 pce_surprise 与全球央行/债务数据时，surprise/official 板块接通。"""
        raw = self.base_raw()
        i = scoring.build_indicators(raw)
        q = monitoring.admit_indicators(i, raw)
        al = monitoring.build_alerts(i, q, raw)
        t = monitoring.build_transmission(i, raw, al, {"coverage": 1.0})
        rows = {r["key"]: r for r in t["rows"]}
        self.assertEqual(rows["surprise"]["status"], "ready")
        self.assertEqual(rows["official"]["status"], "ready")


if __name__ == "__main__":
    unittest.main()
