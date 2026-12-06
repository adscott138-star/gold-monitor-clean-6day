import unittest
import math
import time
import threading
from datetime import datetime, timezone, timedelta
from unittest.mock import patch
import scoring
import monitoring
import sources


class ScoreTests(unittest.TestCase):
    def test_all_missing_is_unknown_not_bear(self):
        s=scoring.compute_score({})
        self.assertIsNone(s['total']); self.assertEqual(s['coverage'],0)
        self.assertEqual(s['verdict'],'数据不足'); self.assertFalse(s['actionable'])

    def test_missing_momentum_not_zero(self):
        result=scoring.score_technical({'gold':4000,'gold_low52':3800,'gold_high52':5000})
        self.assertIsNone(result[0])

    def test_etf_inflow_not_penalized_as_outflow(self):
        a=scoring.score_flows({'spdr':1045,'spdr_chg':10})[0]
        b=scoring.score_flows({'spdr':1045,'spdr_chg':0})[0]
        c=scoring.score_flows({'spdr':1045,'spdr_chg':-10})[0]
        self.assertGreater(a,b);self.assertGreater(b,c)

    def test_zero_rate_is_not_missing(self):
        r=scoring.build_indicators({'usty':{'status':'ok','tips10':0},'fred':{'values':{'DFII10':{'status':'ok','value':3}}}})
        self.assertEqual(r['tips10'],0)

    def test_china_does_not_substitute_global_cb(self):
        self.assertIsNone(scoring.score_centralbank({'cb_monthly_t':23,'cb_reserve_share':8.5})[0])

    def test_sovereign_not_automatic_bull(self):
        v,_=scoring.score_sovereign({'debt_gdp':160,'tips10':3,'tips10_prev5d':2.5})
        self.assertEqual(v,50)

    def test_inflation_changes_direction_with_rate_transmission(self):
        self.assertLess(scoring.score_inflation({'core_pce_yoy':3.3,'tips10':3,'tips10_prev5d':2.5})[0],50)
        self.assertGreater(scoring.score_inflation({'core_pce_yoy':3.3,'tips10':2.5,'tips10_prev5d':3})[0],50)

    def test_levels_roles_follow_current_price(self):
        lv=scoring.build_levels({'gold':4200,'ema20':4100,'recent_low':4300})
        self.assertTrue(any(x['name']=='EMA20' for x in lv['support']))
        self.assertTrue(any(x['name']=='近期盘中低点' for x in lv['resistance']))

    def test_partial_score_marked_non_actionable(self):
        sc=scoring.compute_score({'dxy':100})
        self.assertFalse(sc['actionable']); self.assertIn('覆盖不足',sc['verdict'])


class ProbabilityTests(unittest.TestCase):
    def test_empty_and_partial_normalize_complete_vector(self):
        for p in ({},{'A':100},{'B':10}):
            s=scoring.scenario_weighted(p,4000)
            self.assertAlmostEqual(sum(x['eff_prob'] for x in s['rows']),100,places=3)
            self.assertGreaterEqual(s['target'],3560); self.assertLessEqual(s['target'],4500)

    def test_bad_probabilities_rejected(self):
        cases=[{'X':1},{'A':-1},{'A':101},{'A':float('nan')},{'A':float('inf')},{'A':True},{'A':'4'},{'A':0,'B':0,'C':0},[]]
        for p in cases:
            with self.subTest(p=p),self.assertRaises(ValueError): scoring.scenario_weighted(p,4000)

    def test_missing_spot_no_false_target(self):
        s=scoring.scenario_weighted({})
        self.assertIsNone(s['target']);self.assertTrue(all(r['mid'] is None for r in s['rows']))


class AdmissionTests(unittest.TestCase):
    def raw(self):
        now=datetime.now(timezone.utc)
        stamp=now.timestamp();day=now.astimezone(monitoring.NY).date().isoformat()
        return {'tv':{'status':'ok','_ts':stamp,'source':'TradingView'},
                'usty':{'status':'ok','_ts':stamp,'asof':day,'real_asof':day,'tips10':2,'us10y':4,'bei10':2},
                'cftc':{'status':'ok','_ts':stamp,'asof':day,'caliber':'非商业·仅期货'},'manual':{'values':{'items':{}}}}

    def test_fresh_acquisition_not_rescue_old_observation(self):
        raw=self.raw();raw['usty']['asof']='2020-01-01';raw['usty']['real_asof']='2020-01-01'
        i={'gold':4000,'tips10':2,'us10y':4,'bei10':2};q=monitoring.admit_indicators(i,raw)
        self.assertIsNone(i['tips10']);self.assertEqual(q['fields']['tips10']['status'],'unknown')

    def test_failed_parent_does_not_admit_good_child(self):
        raw=self.raw();raw['tv']['status']='failed';i={'gold':4000}
        monitoring.admit_indicators(i,raw);self.assertIsNone(i['gold'])

    def test_old_unverified_manual_probability_is_unknown(self):
        raw=self.raw();raw['manual']['values']['items']={'fedwatch_dec_hike':{'value':10,'asof':'2020-01-01'}}
        i={'prob_dec_hike':10};monitoring.admit_indicators(i,raw);self.assertIsNone(i['prob_dec_hike'])

    def test_bei_different_dates_rejected(self):
        raw=self.raw();raw['usty']['real_asof']=(datetime.now(monitoring.NY).date()-timedelta(days=1)).isoformat()
        i={'bei10':2};q=monitoring.admit_indicators(i,raw);self.assertIsNone(i['bei10']);self.assertIn('非同日',q['fields']['bei10']['reason'])

    def test_old_cftc_signature_rejected(self):
        raw=self.raw();raw['cftc']['caliber']='含期权';i={'cftc_net':200000}
        q=monitoring.admit_indicators(i,raw);self.assertIsNone(i['cftc_net']);self.assertIn('署名',q['fields']['cftc_net']['reason'])

    def test_nan_not_admitted(self):
        raw=self.raw();i={'gold':float('nan')};monitoring.admit_indicators(i,raw);self.assertIsNone(i['gold'])

    def test_verified_views_require_allowed_domain(self):
        v=[{'verification_status':'verified','date':'2026-11-17','url':'https://www.cs.com.cn/x/1.html'},
           {'verification_status':'verified','date':'2026-11-17','url':'https://example.com/x'},
           {'verification_status':'verified','date':'2026-11-17','url':'https://www.bloomberg.com/news/articles/x'},
           {'verification_status':'verified','date':'2026-11-17','url':'https://www.reuters.com/a'},
           {'verification_status':'legacy_unverified','date':'2026-11-17','url':'https://www.stcn.com/a'}]
        out=monitoring.verified_views({'manual':{'values':{'views':v}}})
        self.assertEqual(len(out),1)
        self.assertIn('cs.com.cn',out[0]['url'])

    def test_curated_institution_views_all_admitted(self):
        import json
        from pathlib import Path
        manual=json.loads((Path(__file__).parent/'data'/'manual.json').read_text(encoding='utf-8'))
        curated=manual.get('views') or []
        self.assertGreaterEqual(len(curated),12)
        out=monitoring.verified_views({'manual':{'values':{'views':curated}}})
        self.assertEqual(len(out),len(curated))
        orgs={v['org'] for v in out}
        # 华尔街7家 + 国内5家，全部允许域名原文核验
        for name in ['高盛','瑞银','花旗','摩根士丹利','蒙特利尔','渣打','荷兰国际',
                     '中信建投','中信证券','国泰海通','世界黄金协会','广发期货']:
            self.assertTrue(any(name in o for o in orgs),f'{name} 未准入')
        regions={v.get('region') for v in out}
        self.assertIn('国际',regions); self.assertIn('国内',regions)

    def test_allowed_domains_expanded_to_eleven(self):
        self.assertEqual(len(monitoring.ALLOWED_DOMAINS),11)
        for d in ['cls.cn','cs.com.cn','yicai.com','stcn.com','jin10.com','tradingview.com',
                  'eastmoney.com','cnstock.com','sina.com.cn','10jqka.com.cn','wallstreetcn.com']:
            self.assertIn(d,monitoring.ALLOWED_DOMAINS)
        for d in ['21jingji.com','jiemian.com']:
            self.assertNotIn(d,monitoring.ALLOWED_DOMAINS)

    def test_wallstreetcn_view_is_admitted(self):
        """华尔街见闻原文域纳入后，带URL/日期/verified的观点应能准入；API域不混入。"""
        v=[{'org':'测试机构','verification_status':'verified','date':'2026-11-21',
            'url':'https://wallstreetcn.com/articles/3786410'}]
        out=monitoring.verified_views({'manual':{'values':{'views':v}}})
        self.assertEqual(len(out),1)
        self.assertIn('wallstreetcn.com',out[0]['url'])
        api_only=[{'org':'测试机构','verification_status':'verified','date':'2026-11-21',
                   'url':'https://api-one.wallstcn.com/apiv1/content/x'}]
        self.assertEqual(monitoring.verified_views({'manual':{'values':{'views':api_only}}}),[])

    def test_term_premium_static_loaded_and_not_scored(self):
        """期限溢价静态快照应进入指标与传导链说明，但不改变评分/未知计数。"""
        import official_extra
        snap=official_extra.fetch_term_premium_static(force=True)
        self.assertEqual(snap['status'],'ok')
        self.assertEqual(snap['value'],0.8)
        self.assertEqual(snap['asof'],'2026-07-31')
        self.assertEqual(snap['risk_neutral_rate'],4.0)
        raw={'extra':{'term_premium_static':snap},
             'usty':{'status':'ok','tips10':2.77,'tips10_prev5d':2.91,'us10y':4.92,'us10y_prev5d':5.15,'asof':'2026-11-20'}}
        i=scoring.build_indicators(raw)
        self.assertEqual(i['term_premium'],0.8)
        self.assertEqual(i['risk_neutral_rate'],4.0)
        q=monitoring.admit_indicators(dict(i),raw)
        al=monitoring.build_alerts(i,q,raw)
        t=monitoring.build_transmission(i,raw,al,{'coverage':0})
        rates=next(r for r in t['rows'] if r['key']=='rates')
        self.assertIn('ACM期限溢价 0.80%',rates['reading'])
        self.assertIn('风险中性利率 4.00%',rates['reading'])
        self.assertIn('不评分',rates['reading'])

    def test_term_premium_absent_leaves_rates_reading_clean(self):
        i={'gold':3538,'tips10':2.77,'tips10_prev5d':2.91,'us10y':4.92,'us10y_prev5d':5.15}
        t=monitoring.build_transmission(i,{},monitoring.build_alerts(i,{},{}),{'coverage':0})
        rates=next(r for r in t['rows'] if r['key']=='rates')
        self.assertNotIn('ACM期限溢价',rates['reading'])

    def test_cross_market_ratios_derived_from_existing_prices(self):
        """金银比/金油比由已核验价格派生，零新增数据源；分母缺失或非正保持 None。"""
        now=datetime.now(timezone.utc);ts=now.timestamp()
        raw={'tv':{'status':'ok','values':{
                'gold_spot':{'status':'ok','price':3538,'_ts':ts},
                'silver':{'status':'ok','price':41.2,'_ts':ts}}},
             'extra':{'eia_wti':{'status':'ok','wti':89.5}}}
        i=scoring.build_indicators(raw)
        self.assertAlmostEqual(i['gold_silver_ratio'],85.87,places=2)
        self.assertAlmostEqual(i['gold_oil_ratio'],39.53,places=2)
        # 分母缺失/非正不产生脏值
        raw['tv']['values']['silver']={'status':'ok','price':0,'_ts':ts}
        self.assertIsNone(scoring.build_indicators(raw)['gold_silver_ratio'])

    def test_cross_market_ratios_missing_price_is_none(self):
        raw={'tv':{'status':'ok','values':{}}}
        i=scoring.build_indicators(raw)
        self.assertIsNone(i['gold_silver_ratio']);self.assertIsNone(i['gold_oil_ratio'])

    def test_cross_market_ratio_helper_rejects_bad(self):
        for a,b in [(100,0),(100,-1),(float('nan'),2),(100,float('inf')),(None,2),('100',2)]:
            self.assertIsNone(scoring._safe_ratio(a,b))
        self.assertEqual(scoring._safe_ratio(100,4),25.0)

    def test_tech_ratings_independent_snapshot(self):
        import json
        from pathlib import Path
        snap=json.loads((Path(__file__).parent/'data'/'tech_ratings.json').read_text(encoding='utf-8'))
        self.assertEqual(snap.get('count'),10)
        self.assertGreaterEqual(len(snap.get('ratings',[])),10)
        for r in snap['ratings']:
            self.assertTrue(r.get('platform') and r.get('target') and r.get('url') and r.get('rating'))

    def test_removed_domains_not_in_allowed(self):
        for d in ['investing.com','bloomberg.com','reuters.com','wsj.com','spdrgoldshares.com',
                  '21jingji.com','jiemian.com']:
            self.assertNotIn(d,monitoring.ALLOWED_DOMAINS)
        for d in ['cs.com.cn','stcn.com','yicai.com','cls.cn','jin10.com','tradingview.com']:
            self.assertIn(d,monitoring.ALLOWED_DOMAINS)


class ComeliveSourceTests(unittest.TestCase):
    """comexlive.org COMEX 期货动态历史源（离线解析，不依赖网络）。"""

    def _html(self, hist, feed_last=None):
        import json
        feed = {"symbol": "Gold", "name": "COMEX Gold", "last": feed_last or 3650,
                "c_percent": 3.23, "status": "Close", "c_datetime": "2026-11-28 09:21:06"}
        return ("<html><script>window.FD_FEED=" + json.dumps(feed) + ";"
                "window.FD_DATA=" + json.dumps({"hist": hist}) + ";</script></html>")

    def test_parse_hist_days_and_futures_basis(self):
        import comexlive
        from datetime import datetime, timezone, timedelta
        # 时间戳为 UTC 00:00 的日线；末根为今日（盘中）应被排除。
        # 用相对今天的日期生成，避免系统时钟推进后夹具失效。
        today = datetime.now(timezone.utc).date()
        ts = lambda d: int(datetime.combine(d, datetime.min.time(), timezone.utc).timestamp())
        d2, d1, d0 = today - timedelta(days=2), today - timedelta(days=1), today  # d0=今日盘中
        hist = [[ts(d2), 3604.1], [ts(d1), 3621.8], [ts(d0), 3650.0]]
        recs, rt = comexlive.parse_page(self._html(hist), "comex")
        self.assertEqual(len(recs), 2)  # 今日盘中根被排除
        self.assertEqual(recs[-1]["value"], 3621.8)
        self.assertTrue(recs[0]["completed"] is True)
        self.assertIn("期货", recs[0]["close_basis"])
        self.assertIn("comexlive.org", recs[0]["url"])
        self.assertEqual(rt["price"], 3650.0)

    def test_merge_only_new_dates_no_conflict(self):
        import historical
        # 核录已覆盖 11-19（值 3608.62）；comexlive 同日 3604.1 不得覆盖
        hist = {"records": {"comex": [{"date": "2026-11-19", "value": 3608.62,
                                       "status": "ok", "completed": True, "asof": "2026-11-19"}]},
                "sources": {}}
        class FakeMod:
            @staticmethod
            def fetch_comexlive(force=False):
                return {"status": "ok", "asof": "2026-11-27", "records": {
                    "comex": [
                        {"date": "2026-11-19", "value": 3604.1, "status": "ok", "completed": True, "asof": "2026-11-19"},
                        {"date": "2026-11-27", "value": 3650.0, "status": "ok", "completed": True, "asof": "2026-11-27"},
                    ]}, "note": "test", "url": "https://comexlive.org"}
        import sys
        original = sys.modules.get("comexlive")
        sys.modules["comexlive"] = FakeMod
        try:
            merged = historical._merge_comexlive(hist)
        finally:
            if original is not None:
                sys.modules["comexlive"] = original
            else:
                sys.modules.pop("comexlive", None)
        by_date = {r["date"]: r["value"] for r in merged["records"]["comex"]}
        self.assertEqual(by_date["2026-11-19"], 3608.62)  # 核录保留
        self.assertEqual(by_date["2026-11-27"], 3650.0)    # 新日期补齐
        self.assertEqual(merged["sources"]["comexlive"]["status"], "ok")

    def test_extended_products_cover_investing_futures(self):
        """comexlive 扩展覆盖 Investing 禁用接口的期货品种，前三进六天表。"""
        import comexlive
        self.assertGreaterEqual(len(comexlive.PRODUCTS), 9)
        for key in ("comex", "wti_fut", "brent_fut"):
            self.assertIn(key, comexlive.TABLE_KEYS)
            self.assertIn(key, comexlive.PRODUCTS)
        for key in ("silver_fut", "copper_fut", "platinum_fut",
                    "palladium_fut", "natgas_fut", "gasoline_fut"):
            self.assertIn(key, comexlive.PRODUCTS)
            self.assertNotIn(key, comexlive.TABLE_KEYS)  # 扩展品种不混入六天表列

    def test_realtime_indicators_crosscheck_only(self):
        extra = {"comexlive": {"status": "ok", "realtime": {
            "comex": {"status": "Close", "price": 3650.0, "change_pct": 3.23},
            "wti_fut": {"price": 83.33}, "brent_fut": {"price": 95.44}}}}
        i = scoring.build_indicators({"extra": extra})
        self.assertEqual(i["cl_comex"], 3650.0)
        self.assertEqual(i["cl_wti_fut"], 83.33)
        self.assertEqual(i["cl_brent_fut"], 95.44)
        # 交叉核对项不改变评分维度
        self.assertNotIn("cl_comex", i.get("score", {}) if isinstance(i.get("score"), dict) else {})


class TradingviewMarketsSourceTests(unittest.TestCase):
    """TradingView /markets/ 官方板块品种目录源（离线解析，不依赖网络）。"""

    def _html(self, with_data=True):
        import json
        if not with_data:
            return "<html><script>window.initData={};</script></html>"
        cat = {"mainMenuCategories": [
            {"url": "/markets/futures/", "watchlists": [
                {"title": "Gold", "proName": "COMEX:GC1!", "url": "/symbols/GC1!/"},
                {"title": "Silver", "proName": "COMEX:SI1!", "url": "/symbols/SI1!/"},
                {"title": "Gold", "proName": "COMEX:GC1!", "url": "/symbols/GC1!/"},
            ]},
            {"url": "/markets/bonds/", "watchlists": [
                {"title": "US 10Y yield", "proName": "TVC:US10Y", "url": "/symbols/US10Y/"},
            ]},
        ]}
        return "<html><script>" + json.dumps(cat) + "</script></html>"

    def test_parse_sectors_and_crosscheck(self):
        import tradingview_markets
        d = tradingview_markets.parse_markets_page(self._html())
        self.assertEqual(d["status"], "ok")
        self.assertEqual(d["sector_count"], 2)
        self.assertEqual(d["symbol_count"], 3)  # 重复 proName 去重
        self.assertEqual(d["sectors"]["futures"]["sector_cn"], "期货")
        golds = [s for s in d["sectors"]["futures"]["symbols"] if s["proName"] == "COMEX:GC1!"]
        self.assertEqual(len(golds), 1)
        self.assertIn("tradingview.com/symbols", golds[0]["url"])
        self.assertEqual(d["crosscheck"]["COMEX:GC1!"], "gold_fut")
        self.assertEqual(d["crosscheck"]["TVC:US10Y"], "us10y")
        # 目录源不含报价字段、不写脏值
        self.assertNotIn("price", d)
        self.assertIn("非报价", d["note"])

    def test_parse_missing_data_raises(self):
        import tradingview_markets
        with self.assertRaises(ValueError):
            tradingview_markets.parse_markets_page(self._html(with_data=False))

    def test_sources_registered(self):
        import source_registry
        names = [x["name"] for x in source_registry.config().get("official_sources", [])]
        self.assertTrue(any("comexlive.org" in n for n in names))
        self.assertTrue(any("TradingView 市场概览" in n for n in names))


class SpotHistorySourceTests(unittest.TestCase):
    """现货金 XAU/USD(新浪) 与美元指数 DXY(东财) 日线源（离线解析）。"""

    def test_parse_sina_xau(self):
        import spot_history, json
        today = "2099-01-01"
        rows = [
            {"date": "2026-11-19", "open": "3620.0", "high": "3650.0", "low": "3600.0", "close": "3640.0"},
            {"date": "2026-11-20", "open": "3640.0", "high": "3670.0", "low": "3620.0", "close": "3660.0"},
        ]
        text = "/*x*/ var t=(" + json.dumps(rows) + ");"
        recs = spot_history.parse_sina_xau(text)
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[-1]["value"], 3660.0)
        self.assertEqual(recs[-1]["open"], 3640.0)
        self.assertTrue(recs[-1]["completed"])

    def test_parse_em_udi(self):
        import spot_history
        payload = {"data": {"klines": [
            "2026-11-19,103.0,103.5,103.8,102.9,0",
            "2026-11-20,103.5,104.0,104.2,103.4,0",
        ]}}
        recs = spot_history.parse_em_udi(payload)
        self.assertEqual(len(recs), 2)
        # 字段序：日期,开,收,高,低,量 -> close 是第3列
        self.assertEqual(recs[-1]["value"], 104.0)
        self.assertEqual(recs[-1]["open"], 103.5)
        self.assertEqual(recs[-1]["high"], 104.2)

    def test_parse_wgc_price(self):
        """WGC chart/main：毫秒时间戳 + lbma_pm_usd 两列，只保留已完成日并按日去重。"""
        import spot_history, datetime
        def ms(day):
            return int(datetime.datetime.strptime(day, "%Y-%m-%d")
                       .replace(tzinfo=datetime.timezone.utc).timestamp() * 1000)
        payload = {"chartData": {"period": "1y", "lbma_pm_usd": [
            [ms("2026-11-19"), 3620.5],
            [ms("2026-11-20"), 3661.25],
            [ms("2026-11-20"), 3662.0],   # 同日重复 -> 后者为准
            [ms("2099-01-01"), 9999.0],   # 未完成日/未来日 -> 排除
            [ms("2026-11-21"), None],     # 非数值 -> 排除
        ]}}
        recs = spot_history.parse_wgc_price(payload)
        self.assertEqual([r["date"] for r in recs], ["2026-11-19", "2026-11-20"])
        self.assertEqual(recs[-1]["value"], 3662.0)
        self.assertTrue(recs[-1]["completed"])

    def test_parse_wgc_price_empty_raises(self):
        import spot_history
        with self.assertRaises(ValueError):
            spot_history.parse_wgc_price({"chartData": {}})

    def test_parse_spdr_archive_xlsx(self):
        """官方档案 XLSX：按 `Date` / `Tonnes of Gold` 定位列，排除未完成日与坏行。"""
        import spdr_hist, io
        from openpyxl import Workbook
        wb = Workbook(); ws = wb.active; ws.title = "US GLD Historical Archive"
        ws.append(["Date", "Closing Price", "Total Ounces of Gold in the Trust", "Tonnes of Gold"])
        ws.append(["19-Nov-2026", 334.0, 33380000.0, 1038.14])
        ws.append(["20-Nov-2026", 335.0, 33250000.0, 1034.44])
        ws.append(["21-Nov-2026", "US Holiday", "US Holiday", "US Holiday"])
        ws.append(["2099-01-01", 1.0, 1.0, 1.0])
        buf = io.BytesIO(); wb.save(buf)
        recs = spdr_hist.parse_archive(buf.getvalue())
        self.assertEqual([r["date"] for r in recs], ["2026-11-19", "2026-11-20"])
        self.assertEqual(recs[-1]["value"], 1034.44)

    def test_parse_spdr_archive_rejects_non_xlsx(self):
        import spdr_hist
        with self.assertRaises(ValueError):
            spdr_hist.parse_archive(b"<html>403</html>")

    def test_parse_onetrader_table(self):
        import spdr_hist
        html = ('<table><tbody>'
                '<tr><th scope="row">4 Dec 2026</th><td>1,034.43</td><td>+1.71</td><td>Bought</td></tr>'
                '<tr><th scope="row">3 Dec 2026</th><td>1,032.72</td><td>+2.85</td><td>Bought</td></tr>'
                '</tbody></table>')
        recs = spdr_hist.parse_onetrader(html)
        self.assertEqual([r["date"] for r in recs], ["2026-12-03", "2026-12-04"])
        self.assertEqual(recs[-1]["value"], 1034.43)

    def test_spdr_crosscheck_rejects_mismatch(self):
        """第三方聚合与官方重叠日不一致时整段拒绝，只用官方值（宁缺不脏）。"""
        import spdr_hist
        official = [{"date": "2026-12-03", "value": 1032.72}]
        third = [{"date": "2026-12-03", "value": 1040.0}, {"date": "2026-12-04", "value": 1041.0}]
        out = spdr_hist.crosscheck_third_party(official, third)
        self.assertEqual(out["accepted"], [])
        self.assertEqual(out["info"]["status"], "mismatch")

    def test_spdr_crosscheck_accepts_new_day_only(self):
        import spdr_hist
        official = [{"date": "2026-12-03", "value": 1032.72}]
        third = [{"date": "2026-12-03", "value": 1032.72}, {"date": "2026-12-04", "value": 1034.43}]
        out = spdr_hist.crosscheck_third_party(official, third)
        self.assertEqual([x["date"] for x in out["accepted"]], ["2026-12-04"])

    def test_merge_spot_fills_only_new_dates(self):
        import historical
        hist = {"records": {"gold": [
            {"date": "2026-11-19", "value": 3622.90, "status": "ok", "completed": True, "asof": "2026-11-19"}
        ]}, "sources": {}}
        class FakeMod:
            @staticmethod
            def fetch_spot_history(force=False):
                return {"status": "ok", "asof": "2026-11-20", "records": {"gold": [
                    {"date": "2026-11-19", "value": 3640.0, "status": "ok", "completed": True, "asof": "2026-11-19"},
                    {"date": "2026-11-20", "value": 3660.0, "status": "ok", "completed": True, "asof": "2026-11-20"},
                ]}, "url": "test", "note": "test"}
        import sys
        original = sys.modules.get("spot_history")
        sys.modules["spot_history"] = FakeMod
        try:
            merged = historical._merge_spot_history(hist)
        finally:
            if original is not None:
                sys.modules["spot_history"] = original
            else:
                sys.modules.pop("spot_history", None)
        by_date = {r["date"]: r["value"] for r in merged["records"]["gold"]}
        self.assertEqual(by_date["2026-11-19"], 3622.90)  # 核录保留
        self.assertEqual(by_date["2026-11-20"], 3660.0)    # 新日期补齐
        self.assertEqual(merged["sources"]["spot_history"]["added"]["gold"], 1)


class TreasuryCurveTests(unittest.TestCase):
    """U.S. Treasury 官方日度曲线：多期限列解析与 2Y/30Y 投影（离线）。"""

    CSV = ('Date,"1 Mo","2 Yr","10 Yr","30 Yr"\n'
           '12/03/2026,4.29,4.86,5.08,5.42\n'
           '12/02/2026,4.29,4.86,5.07,5.42\n'
           '12/01/2026,4.30,4.84,5.06,5.41\n')

    def test_parse_treasury_csv_column_selectable(self):
        import historical
        self.assertEqual(historical.parse_treasury_csv(self.CSV, "2 yr")[-1]["value"], 4.86)
        self.assertEqual(historical.parse_treasury_csv(self.CSV, "10 yr")[-1]["value"], 5.08)
        self.assertEqual(historical.parse_treasury_csv(self.CSV, "30 yr")[-1]["value"], 5.42)

    def test_parse_treasury_csv_missing_column_raises(self):
        import historical
        with self.assertRaises(ValueError):
            historical.parse_treasury_csv(self.CSV, "20 yr")

    def test_parse_treasury_csv_rejects_html(self):
        import historical
        with self.assertRaises(ValueError):
            historical.parse_treasury_csv("<html>404</html>", "10 yr")

    def test_parse_treasury_curves_multi_column(self):
        """一次解析投影多个期限键，共用同一份 CSV 文本。"""
        import historical
        out = historical.parse_treasury_curves(self.CSV, {"us02y": "2 yr", "us30y": "30 yr"})
        self.assertEqual(sorted(out), ["us02y", "us30y"])
        self.assertEqual([r["date"] for r in out["us02y"]],
                         ["2026-12-01", "2026-12-02", "2026-12-03"])

    def test_treasury_columns_cover_four_keys(self):
        """官方名义曲线投影 2Y/10Y/30Y，实际曲线投影 TIPS 10Y。"""
        import historical
        nominal = historical.TREASURY_COLUMNS["daily_treasury_yield_curve"]
        real = historical.TREASURY_COLUMNS["daily_treasury_real_yield_curve"]
        self.assertEqual(sorted(nominal), ["us02y", "us10y", "us30y"])
        self.assertEqual(real, {"tips10": "10 yr"})


class TeHistSourceTests(unittest.TestCase):
    """Trading Economics 图表数据：解密、日线解析、口径边界与同日核对（离线）。"""

    @staticmethod
    def _encode(obj, key=None):
        import base64, json, zlib
        key = (key or "tradingeconomics-charts-core-api-key").encode()
        raw = zlib.compress(json.dumps(obj).encode("utf-8"))
        xored = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
        return json.dumps(base64.b64encode(xored).decode("ascii"))

    def test_decode_payload_roundtrip(self):
        import te_hist
        payload = {"series": [{"symbol": "CL1:COM", "data": [[1796342400, 83.15, -1.4, -1.21]]}]}
        self.assertEqual(te_hist.decode_payload(self._encode(payload)), payload)

    def test_decode_payload_rejects_plain_json(self):
        import te_hist
        with self.assertRaises(ValueError):
            te_hist.decode_payload('{"series": []}')

    def test_parse_series_uses_seconds_timestamp(self):
        """实测时间戳是秒级（1796342400=2026-12-04Z），不能按毫秒除以 1000。"""
        import te_hist, datetime
        payload = {"series": [{"data": [[1796342400, 83.15, -1.4, -1.21],
                                        [1796256000, 84.36, -0.01, -0.01]]}]}
        today = datetime.date(2026, 12, 6)
        recs = te_hist.parse_series(payload, today=today)
        self.assertEqual([r["date"] for r in recs], ["2026-12-03", "2026-12-04"])
        self.assertEqual(recs[-1]["value"], 83.15)

    def test_parse_series_drops_today_future_and_bad_rows(self):
        """当日 bar 未完成、未来日不可用、非数值丢弃、同日取后者。"""
        import te_hist, datetime
        payload = {"series": [{"data": [
            [1796342400, 83.15, 0, 0],
            [1796342400, 83.99, 0, 0],          # 同日重复 -> 后者为准
            [1796428800, 999.0, 0, 0],          # 2026-12-05 为当日 -> 排除
            [1796515200, 999.0, 0, 0],          # 未来日 -> 排除
            [1796256000, None, 0, 0],           # 非数值 -> 排除
            ["bad", 1.0, 0, 0],                 # 坏行 -> 排除
        ]}]}
        today = datetime.date(2026, 12, 5)
        recs = te_hist.parse_series(payload, today=today)
        self.assertEqual([r["date"] for r in recs], ["2026-12-04"])
        self.assertEqual(recs[0]["value"], 83.99)

    def test_parse_series_empty_raises(self):
        import te_hist
        with self.assertRaises(ValueError):
            te_hist.parse_series({"series": []})

    def test_parse_series_window_limit(self):
        import te_hist, datetime
        rows = [[1796342400 - i * 86400, 80.0 + i, 0, 0] for i in range(60)]
        recs = te_hist.parse_series({"series": [{"data": rows}]}, today=datetime.date(2026, 12, 6), window=10)
        self.assertEqual(len(recs), 10)

    def test_compare_same_day_tolerance(self):
        import te_hist
        spec = te_hist.SPECS["wti_fut"]
        self.assertTrue(te_hist.compare_same_day(spec, 83.15, 83.07)[0])
        self.assertFalse(te_hist.compare_same_day(spec, 90.0, 83.07)[0])
        idx = te_hist.SPECS["dxy"]
        self.assertTrue(te_hist.compare_same_day(idx, 104.898, 104.945)[0])
        self.assertFalse(te_hist.compare_same_day(idx, 110.0, 104.945)[0])

    def test_specs_never_target_spot_columns(self):
        """TE 只有期货口径：SPECS 不得出现 wti/brent 现货键，且现货列必须列在 NOT_COVERED。"""
        import te_hist
        self.assertNotIn("wti", te_hist.SPECS)
        self.assertNotIn("brent", te_hist.SPECS)
        self.assertIn("wti", te_hist.NOT_COVERED)
        self.assertIn("brent", te_hist.NOT_COVERED)
        # silver 是现货白银（XAGUSD:CUR），只作金银比分母派生、不单列为表内一列，
        # 与 EIA 的 wti/brent 现货列无关；原油现货仍必须走 NOT_COVERED。
        self.assertEqual(sorted(te_hist.SPECS), ["brent_fut", "dxy", "silver", "wti_fut"])
        self.assertEqual(te_hist.SPECS["silver"]["symbol"], "XAGUSD:CUR")
        self.assertEqual(te_hist.SPECS["silver"]["kind"], "spot")

    def test_merge_te_hist_skips_spot_and_deep_history(self):
        """合并：只写期货/指数列；不往核录区间深处插值；只补新日期。"""
        import historical
        from unittest.mock import patch
        fake = {"status": "ok", "asof": "2026-12-04", "url": "u", "note": "n", "window": 40,
                "records": {
                    "wti_fut": [{"date": "2026-12-04", "value": 83.15, "status": "ok", "completed": True}],
                    "dxy": [{"date": "2026-10-12", "value": 99.0, "status": "ok", "completed": True},
                            {"date": "2026-12-04", "value": 104.898, "status": "ok", "completed": True}],
                    "wti": [{"date": "2026-12-04", "value": 1.0, "status": "ok", "completed": True}],
                },
                "sources": {}, "conflicts": {}, "not_covered": {}}
        hist = {"records": {"wti_fut": [{"date": "2026-12-03", "value": 84.37, "status": "ok"}],
                            "dxy": [{"date": "2026-12-02", "value": 104.85, "status": "ok"}],
                            "wti": []},
                "sources": {}}
        fake_mod = type("M", (), {"fetch_te_hist": staticmethod(lambda force=False: fake)})
        with patch.dict("sys.modules", {"te_hist": fake_mod}):
            out = historical._merge_te_hist(hist)
        self.assertEqual([r["date"] for r in out["records"]["wti_fut"]], ["2026-12-03", "2026-12-04"])
        # 10-12 距最后一个已有日 12-02 超过 10 天，不插值
        self.assertEqual([r["date"] for r in out["records"]["dxy"]], ["2026-12-02", "2026-12-04"])
        # 现货列永不被写入
        self.assertEqual(out["records"]["wti"], [])


class RatioColumnTests(unittest.TestCase):
    """六天表金银比/金油比：同日期派生、缺任一侧即缺失、不跨日借用。"""

    @staticmethod
    def _hist(silver=True, wti=True, silver_date="2026-12-04"):
        recs = {"gold": [{"date": "2026-12-04", "asof": "2026-12-04", "value": 3794.92,
                          "status": "ok", "completed": True}]}
        if silver:
            recs["silver"] = [{"date": silver_date, "asof": silver_date, "value": 46.2329,
                               "status": "ok", "completed": True, "source": "TE XAGUSD:CUR",
                               "url": "https://tradingeconomics.com/commodity/silver"}]
        if wti:
            recs["wti_fut"] = [{"date": "2026-12-04", "asof": "2026-12-04", "value": 83.07,
                                "status": "ok", "completed": True}]
        return {"records": recs, "sources": {},
                "calendar": {"status": "verified", "kind": "downloaded_gold_dates",
                             "dates": ["2026-12-04"], "by_date": {"2026-12-04": "verified"}}}

    def _row(self, **kw):
        import historical
        out = historical.build_compare({"history": self._hist(**kw)},
                                       now="2026-12-05T10:00:00+08:00")
        return [b for b in out["baselines"] if b["date"] == "2026-12-04"][0]

    def test_ratios_derived_same_day(self):
        """同日现货金÷现货银、同日现货金÷WTI期货。"""
        r = self._row()
        self.assertAlmostEqual(r["gold_silver_ratio"], round(3794.92 / 46.2329, 3), places=3)
        self.assertAlmostEqual(r["gold_oil_ratio"], round(3794.92 / 83.07, 3), places=3)
        self.assertEqual(r["metadata"]["gold_silver_ratio"]["status"], "ok")
        self.assertEqual(r["metadata"]["gold_oil_ratio"]["status"], "ok")
        # 派生列必须记录两侧输入，便于逐日核验
        self.assertEqual(len(r["metadata"]["gold_silver_ratio"]["inputs"]), 2)

    def test_silver_missing_blocks_only_silver_ratio(self):
        """缺现货银只影响金银比，金油比照常。"""
        r = self._row(silver=False)
        self.assertIsNone(r["gold_silver_ratio"])
        self.assertEqual(r["metadata"]["gold_silver_ratio"]["status"], "missing")
        self.assertAlmostEqual(r["gold_oil_ratio"], round(3794.92 / 83.07, 3), places=3)

    def test_silver_other_day_not_borrowed(self):
        """白银只有前一日值时不得跨日借用。"""
        self.assertIsNone(self._row(silver_date="2026-12-03")["gold_silver_ratio"])

    def test_oil_missing_blocks_oil_ratio(self):
        r = self._row(wti=False)
        self.assertIsNone(r["gold_oil_ratio"])
        self.assertEqual(r["metadata"]["gold_oil_ratio"]["status"], "missing")

    def test_rows_include_new_columns_in_order(self):
        """两列必须出现在原油期货之后、评分之前。"""
        import historical
        keys = [k for k, _, _, _ in historical.ROW_DEFS]
        self.assertIn("gold_silver_ratio", keys)
        self.assertIn("gold_oil_ratio", keys)
        self.assertLess(keys.index("brent_fut"), keys.index("gold_silver_ratio"))
        self.assertLess(keys.index("gold_oil_ratio"), keys.index("score"))


class TvHistSourceTests(unittest.TestCase):
    """TradingView Scanner 最近 3 根日线的日期锚定与同日核对（离线）。"""

    GOLD = [("2026-12-02", 3660.58), ("2026-12-03", 3733.27), ("2026-12-04", 3794.92)]

    def test_parse_scan_keeps_none_offsets(self):
        import tv_hist
        payload = {"data": [
            {"s": "TVC:DXY", "d": [104.945, 105.052, None, "U.S. Dollar Currency Index", "streaming"]},
            {"s": "TVC:US30Y", "d": [5.373, 5.428, 5.411, "30Y", "streaming"]},
        ]}
        out = tv_hist.parse_scan(payload)
        self.assertEqual(out["TVC:DXY"], [104.945, 105.052, None])
        self.assertEqual(out["TVC:US30Y"], [5.373, 5.428, 5.411])

    def test_parse_scan_empty_raises(self):
        import tv_hist
        with self.assertRaises(ValueError):
            tv_hist.parse_scan({"data": []})

    def test_align_offsets_closed_market(self):
        """收盘后：偏移 0 就是本地最后一个已完成交易日。"""
        import tv_hist
        out = tv_hist.align_offsets([3795.04, 3733.64, 3660.5], self.GOLD)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["shift"], 0)

    def test_align_offsets_intraday_shifts_by_one(self):
        """盘中：偏移 0 是未完成 bar，必须整体前移一位（防前视）。"""
        import tv_hist
        out = tv_hist.align_offsets([3810.0, 3795.04, 3733.64], self.GOLD)
        self.assertEqual(out["status"], "ok")
        self.assertEqual(out["shift"], 1)

    def test_align_offsets_misaligned_rejects(self):
        import tv_hist
        out = tv_hist.align_offsets([100.0, 200.0, 300.0], self.GOLD)
        self.assertEqual(out["status"], "misaligned")
        self.assertNotIn("shift", out)

    def test_align_offsets_insufficient_local_history(self):
        import tv_hist
        out = tv_hist.align_offsets([3795.04, 3733.64], self.GOLD[-1:])
        self.assertEqual(out["status"], "insufficient_anchor")

    def test_offset_dates_drops_intraday_bar(self):
        import tv_hist
        dates = [d for d, _ in self.GOLD]
        self.assertEqual(tv_hist.offset_dates(0, dates), {0: "2026-12-04", 1: "2026-12-03", 2: "2026-12-02"})
        # shift=1（盘中）：偏移 0 是未完成 bar，直接丢弃；偏移 1/2 才映射到已完成日
        self.assertEqual(tv_hist.offset_dates(1, dates), {1: "2026-12-04", 2: "2026-12-03"})

    def test_same_day_tolerance_by_kind(self):
        import tv_hist
        yield_spec = tv_hist.SPECS["us30y"]
        self.assertTrue(tv_hist.compare_same_day(yield_spec, 5.411, 5.4076)[0])
        self.assertFalse(tv_hist.compare_same_day(yield_spec, 5.50, 5.4076)[0])
        index_spec = tv_hist.SPECS["dxy"]
        self.assertTrue(tv_hist.compare_same_day(index_spec, 104.842, 104.85)[0])
        self.assertFalse(tv_hist.compare_same_day(index_spec, 106.0, 104.85)[0])

    def test_build_records_marks_new_and_conflict(self):
        import tv_hist
        spec = tv_hist.SPECS["us30y"]
        dates = [d for d, _ in self.GOLD]
        existing = {"2026-12-02": 5.4076, "2026-12-03": 5.50}   # 12-03 与 TV 冲突
        recs, conflicts, skipped = tv_hist.build_records(
            spec, [5.373, 5.428, 5.411], 0, dates, existing)
        # 12-04 为新增；12-02 同日一致（保留但不覆盖）；12-03 冲突被剔除
        self.assertEqual([r["date"] for r in recs], ["2026-12-04", "2026-12-02"])
        self.assertTrue(recs[0]["is_new"])
        self.assertFalse(recs[1]["is_new"])
        self.assertEqual([c["date"] for c in conflicts], ["2026-12-03"])
        self.assertEqual(skipped, [])

    def test_not_covered_documents_gaps(self):
        """结构性无法覆盖的列必须显式披露，不能静默留空。"""
        import tv_hist
        for key in ("wti", "brent", "tips10", "bei10"):
            self.assertIn(key, tv_hist.NOT_COVERED)
        # 期货标的只作交叉核对，绝不进现货列
        self.assertTrue(tv_hist.SPECS["wti_fut"].get("crosscheck_only"))
        self.assertTrue(tv_hist.SPECS["brent_fut"].get("crosscheck_only"))


class TvDailySnapshotSourceTests(unittest.TestCase):
    """TradingView 当日快照按 UTC 日归档（国外主流平台，离线解析）。"""

    def test_one_parses_snapshot_with_basis(self):
        import tv_daily_snapshot as t
        snap = {"close": 3669.99, "change": 0.296, "open": 3659.5, "high": 3679.0,
                "low": 3637.8, "time": 1796248800, "update_mode": "streaming"}
        import unittest.mock as mock
        with mock.patch.object(t.requests, "get") as g:
            g.return_value.status_code = 200
            g.return_value.json.return_value = snap
            g.return_value.raise_for_status.return_value = None
            v = t._one("OANDA:XAUUSD", 2)
        self.assertEqual(v["price"], 3669.99)
        self.assertEqual(v["chg_pct"], 0.296)
        self.assertEqual(v["update_mode"], "streaming")
        self.assertTrue(v["tv_time_iso"].startswith("2026-"))

    def test_one_rejects_nonfinite(self):
        import tv_daily_snapshot as t
        import unittest.mock as mock
        with mock.patch.object(t.requests, "get") as g:
            g.return_value.json.return_value = {"close": "bad"}
            g.return_value.raise_for_status.return_value = None
            with self.assertRaises(ValueError):
                t._one("OANDA:XAUUSD", 2)

    def test_watch_covers_six_day_columns_and_source_registered(self):
        import tv_daily_snapshot as t
        import source_registry
        cols = {w[4] for w in t.WATCH.values()}
        self.assertTrue({"gold", "comex", "dxy", "us10y", "wti_fut", "brent_fut"}.issubset(cols))
        names = [x["name"] for x in source_registry.config().get("official_sources", [])]
        self.assertTrue(any("TradingView 当日快照" in n for n in names))


class AlertTests(unittest.TestCase):
    def test_unknown_not_clear(self):
        a=monitoring.build_alerts({}, {}, {})
        self.assertEqual(a['level'],'数据不足');self.assertEqual(a['unknown_count'],13)
        self.assertTrue(all(s['fired'] is None for s in a['signals']))

    def test_two_weeks_really_requires_two_increases(self):
        for up,fired in [(0,False),(1,False),(2,True)]:
            a=monitoring.build_alerts({'cftc_up_weeks':up},{},{})
            self.assertEqual(next(s for s in a['signals'] if s['id']=='B2')['fired'],fired)

    def test_cftc_gap_not_consecutive(self):
        h=[{'asof':'2026-10-20','net':1},{'asof':'2026-11-03','net':2},{'asof':'2026-11-10','net':3}]
        self.assertEqual(sources.consecutive_up(h),1)

    def test_only_rsi_is_observe_never_bull_confirmation(self):
        a=monitoring.build_alerts({'gold':4000,'tips10':2.4,'dxy':100,'rsi':10},{},{})
        self.assertEqual(a['bull_count'],0)
        s=next(x for x in a['signals'] if x['id']=='B7')
        self.assertTrue(s['fired']);self.assertFalse(s['counts'])

    def test_simultaneous_bull_bear_never_accelerates(self):
        i={'gold':4000,'tips10':3.1,'tips10_prev5d':2.7,'dxy':105,'cftc_up_weeks':2,'rsi':10}
        a=monitoring.build_alerts(i,{},{})
        self.assertTrue(a['conflict']);self.assertEqual(a['level'],'多空冲突')
        self.assertNotIn('加速',a['action']);self.assertNotIn('提前',a['action'])

    def test_correlated_rates_count_one_group(self):
        i={'gold':4000,'tips10':3.1,'tips10_prev5d':2.7,'dxy':102,'prob_dec_hike':90,'pce_surprise':.2}
        a=monitoring.build_alerts(i,{},{})
        self.assertGreaterEqual(a['bear_count'],3);self.assertEqual(a['bear_groups'],['rates'])
        self.assertNotEqual(a['level'],'下行警戒')

    def test_pce_level_not_actual_surprise(self):
        a=monitoring.build_alerts({'core_pce_yoy':4,'tips10':3,'tips10_prev5d':2.8},{},{})
        self.assertIsNone(next(x for x in a['signals'] if x['id']=='R5')['fired'])

    def test_intraday_ema_not_close_confirmation(self):
        a=monitoring.build_alerts({'gold':4500,'ema20':4000},{},{})
        self.assertIsNone(next(x for x in a['signals'] if x['id']=='B4')['fired'])

    def test_b4_adaptive_warmth_with_23_real_days(self):
        """23个已核录日足以预热EMA20(20日周期)：B4 应有明确判定并标注预热深度。"""
        # 构造一段下降序列（价格持续低于EMA20），末两日不站上
        n=23
        g=[{"date":f"2026-11-{1+i:02d}","asof":f"2026-11-{1+i:02d}",
            "value":4200-i*20,"low":4180-i*20,"status":"ok"} for i in range(n)]
        with patch.object(monitoring,'history_series',return_value=g):
            a=monitoring.build_alerts({'gold':3723,'ema20':3950},{},{})
        s=next(x for x in a['signals'] if x['id']=='B4')
        self.assertIsNotNone(s['fired'])
        self.assertIn('23',s['reason'])  # 标注以23日预热
        self.assertIn('观察级',s['reason'])

    def test_r7_adaptive_weeks_with_four_fridays(self):
        """4个已核录周五可用前3周做周线趋势比较并标注；不把盘中当周线。"""
        fridays=["2026-10-23","2026-10-30","2026-11-06","2026-11-13"]
        vals=[4000,4050,4100,3990]
        g=[{"date":d,"asof":d,"value":v,"low":v-10,"status":"ok"} for d,v in zip(fridays,vals)]
        with patch.object(monitoring,'history_series',return_value=g):
            a=monitoring.build_alerts({'gold':3990},{},{})
        s=next(x for x in a['signals'] if x['id']=='R7')
        self.assertIsNotNone(s['fired'])
        self.assertIn('前3周',s['desc'])

    def test_dxy_history_uses_dxy_key(self):
        """B5/R3 动量：历史键 dxy 直接可用（USDIDX 衍生行已删除，不再回退死键）。"""
        seq=[{"date":f"2026-11-{1+i:02d}","asof":f"2026-11-{1+i:02d}",
              "value":100.0+i*0.5,"status":"ok"} for i in range(6)]
        def fake(raw,key):
            return seq if key=="dxy" else []
        with patch.object(monitoring,'history_series',side_effect=fake):
            a=monitoring.build_alerts({'dxy':103.0},{},{})
        self.assertNotEqual(next(x for x in a['signals'] if x['id']=='B5')['status'],'unknown')
        self.assertNotEqual(next(x for x in a['signals'] if x['id']=='R3')['status'],'unknown')

    def test_usdidx_row_removed_and_wgc_row_present(self):
        """六天表：删除 USDIDX 衍生指数行，新增 WGC 官方 LBMA PM 定盘价行。"""
        import historical
        keys=[k for k,_,_,_ in historical.ROW_DEFS]
        self.assertNotIn('usdidx',keys)
        self.assertIn('wgc_gold',keys)
        self.assertIn('wgc_gold',historical.BASIS)
        self.assertNotIn('usdidx',historical.BASIS)


class CacheTests(unittest.TestCase):
    def test_allow_refresh_false_cold_does_not_call_network(self):
        with patch.object(sources,'_cache_get',return_value=None):
            called=[];v=sources.cached('test',30,lambda:called.append(1),allow_refresh=False)
        self.assertFalse(called);self.assertEqual(v['status'],'pending')




class RevisionRegressionTests(unittest.TestCase):
    def test_legacy_high_low_not_laundered_to_tv(self):
        raw={"tv":{"values":{"gold_spot":{"status":"ok","price":4000,"tech":{"perf_w":1}}}},
             "manual":{"values":{"items":{"gold_high52_ref":{"value":5602,"verification_status":"legacy_unverified"},
                                           "gold_low52_ref":{"value":3907,"verification_status":"legacy_unverified"}}}}}
        i=scoring.build_indicators(raw)
        self.assertIsNone(i['gold_high52']);self.assertIsNone(i['gold_low52'])

    def test_sofr_iorb_different_dates_unknown(self):
        i={'sofr':4.33,'iorb':4.1}
        raw={'fred':{'values':{'SOFR':{'asof':'2026-11-16'},'IORB':{'asof':'2026-11-17'}}}}
        al=monitoring.build_alerts(i,{},{})
        t=monitoring.build_transmission(i,raw,al,{'coverage':0})
        self.assertIsNone(t['funding_spread_bp'])

    def test_sofr_iorb_step_rate_aligned_effective_window(self):
        """IORB 是阶梯政策利率：SOFR 观察日落在 [生效日, 前瞻计息日] 内时，
        现值即 SOFR 当日在效利率，应对齐到 SOFR 观察日相减，而非两个不同日快照硬凑。"""
        i={'sofr':3.91,'iorb':3.9}
        raw={'extra':{'nyfed_rates':{'status':'ok','rates':{
            'sofr':{'status':'ok','asof':'2026-11-19'},
            'iorb':{'status':'ok','asof':'11/20/2026','effective_date':'09/17/2026','for_date':'11/23/2026'}}}}}
        t=monitoring.build_transmission(i,raw,monitoring.build_alerts(i,{},{}),{'coverage':0})
        self.assertEqual(t['funding_spread_bp'],1.0)
        self.assertEqual(t['funding_asof'],'2026-11-19')

    def test_sofr_iorb_step_rate_before_effective_stays_unknown(self):
        """SOFR 观察日早于 IORB 生效日：当时该利率尚未生效，保持 unknown 不伪造同日口径。"""
        i={'sofr':3.91,'iorb':3.9}
        raw={'extra':{'nyfed_rates':{'status':'ok','rates':{
            'sofr':{'status':'ok','asof':'2026-08-01'},
            'iorb':{'status':'ok','asof':'11/20/2026','effective_date':'09/17/2026','for_date':'11/23/2026'}}}}}
        t=monitoring.build_transmission(i,raw,monitoring.build_alerts(i,{},{}),{'coverage':0})
        self.assertIsNone(t['funding_spread_bp'])

    def test_sofr_iorb_match_historical_observation(self):
        i={'sofr':4.33,'iorb':4.1}
        raw={'fred':{'values':{'SOFR':{'asof':'2026-11-16'},'IORB':{'asof':'2026-11-17','history':[{'date':'2026-11-16','value':4.3}]}}}}
        t=monitoring.build_transmission(i,raw,monitoring.build_alerts(i,{},{}),{'coverage':0})
        self.assertEqual(t['funding_spread_bp'],3);self.assertEqual(t['funding_asof'],'2026-11-16')

    def test_probability_event_and_range(self):
        now=datetime.now(timezone.utc);day=now.astimezone(monitoring.NY).date().isoformat()
        next_day=(now.date()+timedelta(days=30)).isoformat()
        for val,meeting in [(-5,next_day),(101,next_day),(25,(now.date()+timedelta(days=900)).isoformat())]:
            raw={'policy':{'next_meeting_end':next_day},'manual':{'values':{'items':{'fedwatch_dec_hike':{
                'value':val,'asof':day,'meeting_end':meeting,'unit':'%','verification_status':'verified',
                'url':'https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html','verified_at':now.isoformat()}}}}}
            i={'prob_dec_hike':val};monitoring.admit_indicators(i,raw)
            self.assertIsNone(i['prob_dec_hike'])

    def test_bls_missing_accepts_fred_actual_backup(self):
        now=datetime.now(timezone.utc);day=now.astimezone(monitoring.NY).date().isoformat()
        raw={'bls':{'status':'pending'},'fred':{'status':'ok','_ts':now.timestamp(),'values':{
            'CPIAUCSL':{'status':'ok','value':3,'asof':day},'UNRATE':{'status':'ok','value':4,'asof':day}}}}
        i=scoring.build_indicators(raw);q=monitoring.admit_indicators(i,raw)
        self.assertEqual(i['cpi_yoy'],3);self.assertEqual(i['unrate'],4)
        self.assertIn('FRED',q['fields']['cpi_yoy']['source'])

    def test_history_alerts_reject_incomplete_late_or_failed(self):
        from datetime import timedelta
        import historical
        now=datetime.now(timezone.utc).astimezone(monitoring.NY)
        days,_=historical._calendar_dates({},now)
        recs=[{'date':d,'asof':d,'value':4000,'low':3900,'status':'ok'} for d in days]
        for mode in ('incomplete','late','failed'):
            records=[dict(r) for r in recs]
            sources_map={}
            if mode=='incomplete':records[-1]['completed']=False
            elif mode=='late':records[-1]['available_at']=(now+timedelta(days=1)).isoformat()
            else:sources_map={'gold':{'status':'failed'}}
            raw={'history':{'records':{'gold':records},'sources':sources_map}}
            self.assertEqual(monitoring.history_series(raw,'gold'),[])
            alert=monitoring.build_alerts({'gold':3800},{},raw)
            self.assertIsNone(next(x for x in alert['signals'] if x['id']=='O1')['fired'])

    def test_static_snapshot_lag_is_tolerated_with_asof_note(self):
        """静态快照自然截止早于系统交易日（周末/更新间隙）时仍可用，并标注截止日。"""
        import historical
        fake=['2026-11-15','2026-11-16','2026-11-17','2026-11-18','2026-11-19','2026-11-20']
        d=datetime.strptime('2026-11-19',"%Y-%m-%d").date()
        recs=[{'date':(d-timedelta(days=k)).isoformat(),'asof':(d-timedelta(days=k)).isoformat(),
               'value':4000-k,'low':3990-k,'status':'ok','completed':True} for k in range(24)]
        with patch.object(historical,'_calendar_dates',return_value=(fake,{})):
            out=monitoring.history_series({'history':{'records':{'gold':recs},'sources':{}}},'gold')
        self.assertTrue(out)
        self.assertEqual(out[-1]['date'],'2026-11-19')
        self.assertEqual(out[-1].get('_lag_days'),1)
        self.assertIn('2026-11-19',monitoring.history_lag_note(out))

    def test_stale_snapshot_beyond_window_stays_unknown(self):
        """数据自然截止过于陈旧（超窗口）时必须返回空，保持 unknown。"""
        import historical
        far=['2027-01-01','2027-01-02','2027-01-03','2027-01-04','2027-01-05','2027-01-06']
        d=datetime.strptime('2026-11-19',"%Y-%m-%d").date()
        recs=[{'date':(d-timedelta(days=k)).isoformat(),'asof':(d-timedelta(days=k)).isoformat(),
               'value':4000-k,'low':3990-k,'status':'ok','completed':True} for k in range(24)]
        with patch.object(historical,'_calendar_dates',return_value=(far,{})):
            self.assertEqual(monitoring.history_series({'history':{'records':{'gold':recs},'sources':{}}},'gold'),[])

if __name__=='__main__': unittest.main()
