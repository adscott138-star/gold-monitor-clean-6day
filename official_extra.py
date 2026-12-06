# -*- coding: utf-8 -*-
"""补充一手数据源汇总（国外官方机构为主）。

只接入实测可达、无需授权、无需绕过访问控制的端点：
  - CBOE 官方 VIX 历史 CSV（现货波动率一手发布方）
  - ECB SDW API 美元/欧元参考汇率（交叉核对，不冒充 DXY）
  - US Treasury Fiscal Data（债务/GDP派生、净利息，来自现有 treasury 缓存）

设计原则：每项携带来源、观察期、口径；失败返回 failed，不写脏值。
"""
import csv
import io
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

import requests
import xlrd

import sources
import fed_prob

CACHE_DIR = sources.CACHE_DIR
UA = sources.UA

CBOE_VIX_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
ECB_USD_URL = ("https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A"
               "?format=csvdata&lastNObservations=5")
NYFED_BASE = "https://markets.newyorkfed.org/api/rates/"
NYFED_RRP_URL = "https://markets.newyorkfed.org/api/rp/reverserepo/all/results/last/5.json"
FED_IORB_URL = "https://www.federalreserve.gov/monetarypolicy/prates/PRATES.json"
NYFED_PATHS = {
    "sofr": "secured/sofr/last/5.json",
    "effr": "unsecured/effr/last/5.json",
    "obfr": "unsecured/obfr/last/5.json",
    "tgcr": "secured/tgcr/last/5.json",
}
EIA_WTI_XLS = "https://www.eia.gov/dnav/pet/hist_xls/RWTCd.xls"
EIA_BRENT_XLS = "https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls"
WGC_ETF_URL = "https://fsapi.gold.org/api/v11/charts/etfv2/revised/archive-tablegroup/all?break-cache=16Nov26"
WGC_SPOT_URL = "https://fsapi.gold.org/api/goldprice/v13/charts/spotprice"
LBMA_URL = "https://prices.lbma.org.uk/json/today.json"
LBMA_HEADERS = {"User-Agent": UA, "Accept": "application/json,text/plain,*/*",
                "Origin": "https://www.lbma.org.uk", "Referer": "https://www.lbma.org.uk/"}

# —— 第二批补全：核心PCE(BEA) / NFCI(芝加哥联储) / 美联储资产负债表(H.4.1) / 央行月度净购金(WGC) ——
BEA_PI_URL = "https://www.bea.gov/data/income-saving/personal-income"
BEA_HOST = "https://www.bea.gov"
NFCI_CSV_URL = "https://api.data.chicagofed.org/NFCI/nfci-data-series-csv.csv"
FED_H41_URL = "https://www.federalreserve.gov/releases/h41/current/h41.htm"
WGC_CB_URL = "https://www.gold.org/goldhub/research/central-banks"
CBOT_ZQ_SYMBOL = "CBOT:ZQ1!"

_LOCK = threading.RLock()


def _cache_get(key):
    return sources._cache_get(key)


def _cache_set(key, val):
    sources._cache_set(key, val)


def cached(key, ttl, fn, force=False):
    hit = _cache_get(key)
    now = time.time()
    if not force and hit and hit.get("status") == "ok" and now - hit.get("_ts", 0) < ttl:
        return dict(hit, _from_cache=True)
    try:
        val = dict(fn(), _ts=now, _from_cache=False)
        if val.get("status") == "ok":
            _cache_set(key, val)
        elif hit:
            return dict(hit, status="stale", _stale=True,
                        error=val.get("error", "刷新失败，保留上次观测"))
        return val
    except Exception as exc:
        if hit:
            return dict(hit, status="stale", _stale=True, error=str(exc)[:180])
        return {"status": "failed", "error": str(exc)[:180], "_ts": now}


def fetch_cboe_vix(force=False):
    def run():
        r = requests.get(CBOE_VIX_URL, headers={"User-Agent": UA}, timeout=20)
        r.raise_for_status()
        rows = list(csv.DictReader(io.StringIO(r.text)))
        pts = []
        for row in rows:
            try:
                d = datetime.strptime(row["DATE"], "%m/%d/%Y").date().isoformat()
                v = float(row["CLOSE"])
                if math.isfinite(v):
                    pts.append((d, v))
            except (ValueError, TypeError, KeyError):
                continue
        if not pts:
            raise ValueError("CBOE VIX CSV 无有效数据")
        pts.sort()
        d, v = pts[-1]
        prev = pts[-2][1] if len(pts) >= 2 else None
        return {"status": "ok", "source": "CBOE 官方 VIX 历史数据", "url": CBOE_VIX_URL,
                "tier": "A-交易所一手", "asof": d, "vix": round(v, 2),
                "vix_prev": round(prev, 2) if prev is not None else None,
                "history": [{"date": a, "value": b} for a, b in pts[-40:]],
                "note": "CBOE 官方日线收盘；与实时TradingView口径不同，分别标注"}
    return cached("cboe_vix", 21600, run, force=force)


def fetch_ecb_fx(force=False):
    def run():
        r = requests.get(ECB_USD_URL, headers={"User-Agent": UA}, timeout=20)
        r.raise_for_status()
        rows = list(csv.DictReader(io.StringIO(r.text)))
        pts = []
        for row in rows:
            try:
                v = float(row["OBS_VALUE"])
                if math.isfinite(v):
                    pts.append((row["TIME_PERIOD"], v))
            except (ValueError, TypeError, KeyError):
                continue
        if not pts:
            raise ValueError("ECB SDW 无有效数据")
        pts.sort()
        d, v = pts[-1]
        return {"status": "ok", "source": "ECB SDW 官方美元参考汇率", "url": ECB_USD_URL,
                "tier": "A-央行一手", "asof": d, "usd_per_eur": round(v, 4),
                "history": [{"date": a, "value": b} for a, b in pts[-20:]],
                "note": "EUR每1美元报价口径为USD per EUR；仅作美元强弱交叉核对，不冒充ICE DXY"}
    return cached("ecb_fx", 21600, run, force=force)


def derive_fiscal(force=False):
    """从已缓存的财政部一手债务数据派生 debt_gdp / net_interest_tn。"""
    ust = sources._cache_get("treasury") or {}
    out = {"status": "ok", "source": "US Treasury Fiscal Data（派生）",
           "url": "https://fiscaldata.treasury.gov/", "tier": "A-官方派生",
           "_ts": ust.get("_ts", time.time())}
    if ust.get("status") != "ok":
        return {"status": "failed", "error": "财政部债务缓存不可用，派生项保持未知"}
    debt = ust.get("debt_total_tn")
    implied = ust.get("implied_interest_tn")
    out.update(asof=ust.get("asof"), debt_tn=debt, net_interest_tn=implied,
               avg_rate=ust.get("avg_interest_rate"),
               note="debt_tn与利息来自财政部债务总额×平均利率毛估；debt/GDP需GDP一手值，缺则未知")
    return out


def fetch_nyfed_rates(force=False):
    """纽约联储官方 Markets Data API：SOFR/EFFR/OBFR/TGCR，无需授权。"""
    def run():
        out = {}
        for key, path in NYFED_PATHS.items():
            try:
                r = requests.get(NYFED_BASE + path, headers={"User-Agent": UA}, timeout=20)
                r.raise_for_status()
                rates = (r.json().get("refRates") or [])
                if not rates:
                    out[key] = {"status": "failed", "error": "空结果"}
                    continue
                latest = rates[0]
                out[key] = {
                    "status": "ok", "value": round(float(latest["percentRate"]), 2),
                    "asof": latest.get("effectiveDate"),
                    "target_from": latest.get("targetRateFrom"),
                    "target_to": latest.get("targetRateTo"),
                }
                if key == "effr" and latest.get("targetRateFrom") is not None:
                    out["fed_funds_target"] = {
                        "status": "ok", "value": float(latest["targetRateTo"]),
                        "asof": latest.get("effectiveDate"),
                    }
            except Exception as exc:
                out[key] = {"status": "failed", "error": str(exc)[:140]}
        # IORB：美联储理事会 PRATES.json（前瞻ForDate）
        try:
            ri = requests.get(FED_IORB_URL, headers={"User-Agent": UA}, timeout=20)
            ri.raise_for_status()
            pj = ri.json()
            iv = pj.get("Value")
            if iv is not None:
                out["iorb"] = {"status": "ok", "value": round(float(str(iv).replace(",", "")), 2),
                               "asof": pj.get("LastUpdated"), "for_date": pj.get("ForDate"),
                               "effective_date": pj.get("EffectiveDate")}
        except Exception as exc:
            out["iorb"] = {"status": "failed", "error": str(exc)[:140]}
        # RRP：NY Fed 逆回购操作结果
        try:
            rr = requests.get(NYFED_RRP_URL, headers={"User-Agent": UA}, timeout=20)
            rr.raise_for_status()
            ops = (rr.json().get("repo") or {}).get("operations") or []
            if ops:
                latest = ops[0]
                amt = latest.get("totalAmtAccepted")
                if amt is not None:
                    out["rrp"] = {"status": "ok", "value_usd": float(amt),
                                  "value_bn": round(float(amt) / 1e9, 3),
                                  "asof": latest.get("operationDate")}
        except Exception as exc:
            out["rrp"] = {"status": "failed", "error": str(exc)[:140]}
        ok = [v for v in out.values() if isinstance(v, dict) and v.get("status") == "ok"]
        if not ok:
            raise ValueError("NY Fed 全部利率端点失败")
        return {"status": "ok", "source": "Federal Reserve Bank of New York · Markets Data API",
                "url": NYFED_BASE, "tier": "A-央行一手", "rates": out,
                "asof": out.get("sofr", {}).get("asof"),
                "note": "SOFR/EFFR等为央行官方参考利率；EFFR响应含联邦基金目标区间上限"}
    return cached("nyfed_rates", 21600, run, force=force)


def _eia_next_release(book):
    """从 EIA XLS 的 Contents 表读 "Next Release Date"（官方下次发布日，ISO 字符串）。

    EIA 日度现货序列按周更新，页面只给"下次发布日"而不给待发布日期列表；
    六天表缺失格的说明据此从"未发布"升级为"官方下次发布 YYYY-MM-DD"。
    """
    try:
        sh = book.sheet_by_name("Contents")
    except Exception:
        return None
    for i in range(sh.nrows):
        for j in range(sh.ncols):
            cell = str(sh.cell_value(i, j) or "").strip().rstrip(":").lower()
            if cell.startswith("next release date"):
                for k in range(j + 1, sh.ncols):
                    raw = str(sh.cell_value(i, k) or "").strip()
                    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y"):
                        try:
                            return datetime.strptime(raw, fmt).date().isoformat()
                        except ValueError:
                            continue
    return None


def fetch_eia_wti(force=False):
    """EIA 官方 WTI 现货日度 XLS（Cushing, OK WTI Spot Price FOB）。"""
    def run():
        r = requests.get(EIA_WTI_XLS, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        book = xlrd.open_workbook(file_contents=r.content)
        sh = book.sheet_by_name("Data 1")
        pts = []
        for i in range(3, sh.nrows):
            try:
                d = xlrd.xldate_as_datetime(sh.cell_value(i, 0), book.datemode).date().isoformat()
                v = float(sh.cell_value(i, 1))
                if math.isfinite(v):
                    pts.append((d, v))
            except (ValueError, TypeError, xlrd.XLRDError):
                continue
        if not pts:
            raise ValueError("EIA WTI XLS 无有效数据")
        pts.sort()
        d, v = pts[-1]
        prev = pts[-2][1] if len(pts) >= 2 else None
        return {"status": "ok", "source": "U.S. EIA · WTI Spot Price FOB", "url": EIA_WTI_XLS,
                "tier": "A-官方一手", "asof": d, "next_release": _eia_next_release(book),
                "wti": round(v, 2),
                "wti_prev": round(prev, 2) if prev is not None else None,
                "history": [{"date": a, "value": b} for a, b in pts[-30:]],
                "note": "Cushing WTI现货，日度；与黄金反向关系为研究假设，非确定性"}
    return cached("eia_wti", 21600, run, force=force)


def fetch_eia_brent(force=False):
    """EIA 官方 Brent 现货日度 XLS（Europe Brent Spot Price FOB）。

    补齐六天表 brent 现货列；未发布日保持缺失，不用期货或盘中价冒充。
    """
    def run():
        r = requests.get(EIA_BRENT_XLS, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        book = xlrd.open_workbook(file_contents=r.content)
        sh = book.sheet_by_name("Data 1")
        pts = []
        for i in range(3, sh.nrows):
            try:
                d = xlrd.xldate_as_datetime(sh.cell_value(i, 0), book.datemode).date().isoformat()
                v = float(sh.cell_value(i, 1))
                if math.isfinite(v):
                    pts.append((d, v))
            except (ValueError, TypeError, xlrd.XLRDError):
                continue
        if not pts:
            raise ValueError("EIA Brent XLS 无有效数据")
        pts.sort()
        d, v = pts[-1]
        prev = pts[-2][1] if len(pts) >= 2 else None
        return {"status": "ok", "source": "U.S. EIA · Europe Brent Spot Price FOB", "url": EIA_BRENT_XLS,
                "tier": "A-官方一手", "asof": d, "next_release": _eia_next_release(book),
                "brent": round(v, 2),
                "brent_prev": round(prev, 2) if prev is not None else None,
                "history": [{"date": a, "value": b} for a, b in pts[-30:]],
                "note": "Europe Brent 现货FOB，日度；未发布日保持缺失，非期货/盘中价"}
    return cached("eia_brent", 21600, run, force=force)


def _wgc_total(j):
    """从 WGC archive-tablegroup 提取官方 Total 行的 Holdings(tonnes)。"""
    data = ((j.get("chartData") or {}).get("data") or {}).get("regional") or {}
    for period in ("Monthly", "Year to date", "Weekly"):
        node = data.get(period) or {}
        table = node.get("data") or {}
        cols = table.get("columns") or []
        # 找 Holdings (tonnes) 列索引
        hidx = next((n for n, c in enumerate(cols) if "holding" in str(c).lower()), None)
        if hidx is None: continue
        for k in sorted([x for x in table.keys() if x != "columns"], key=lambda x: str(x)):
            row = table.get(k) or []
            if row and str(row[0]).strip().lower() == "total":
                try:
                    v = float(row[hidx])
                    if math.isfinite(v):
                        return round(v, 2), period, node.get("asOfDate")
                except (ValueError, IndexError):
                    continue
    return None, None, None

def fetch_wgc(force=False):
    """世界黄金协会官方 API：ETF 总持仓 + 现货金交叉核对。"""
    def run():
        out = {"status": "ok", "source": "World Gold Council · fsapi.gold.org",
               "tier": "A-行业一手机构", "url": WGC_ETF_URL}
        # ETF 总持仓
        try:
            r = requests.get(WGC_ETF_URL, headers={"User-Agent": UA}, timeout=25)
            r.raise_for_status()
            total, period, asof = _wgc_total(r.json())
            if total is not None:
                out["global_etf"] = {"status": "ok", "value": total, "asof": asof, "period": period}
        except Exception as exc:
            out["global_etf"] = {"status": "failed", "error": str(exc)[:140]}
        # 现货金（交叉核对，不覆盖 TradingView 主报价）
        try:
            r2 = requests.get(WGC_SPOT_URL, headers={"User-Agent": UA}, timeout=20)
            r2.raise_for_status()
            cd = (r2.json().get("chartData") or {})
            usd = cd.get("usd") or {}
            mid = usd.get("mid")
            if isinstance(mid, dict): mid = mid.get("price")
            if isinstance(mid, str): mid = float(mid.replace(",", ""))
            if mid is not None and math.isfinite(float(mid)):
                out["spot"] = {"status": "ok", "value": round(float(mid), 2),
                               "asof": usd.get("timestamp") or cd.get("asOfDate")}
        except Exception as exc:
            out["spot"] = {"status": "failed", "error": str(exc)[:140]}
        if out.get("global_etf", {}).get("status") != "ok" and out.get("spot", {}).get("status") != "ok":
            raise ValueError("WGC 无可用数据")
        out["note"] = "ETF持仓为WGC官方Total行；现货金仅交叉核对，不覆盖主报价；央行购金仅季度公开，不伪造月度"
        return out
    return cached("wgc", 21600, run, force=force)


def fetch_lbma(force=False):
    """LBMA 官方最新定盘价（历史需授权，仅取最新）。"""
    def run():
        r = requests.get(LBMA_URL, headers=LBMA_HEADERS, timeout=20)
        r.raise_for_status()
        g = (r.json().get("gold") or {})
        am, pm = g.get("am") or {}, g.get("pm") or {}
        amv = am.get("usd"); pmv = pm.get("usd")
        def clean(v):
            if v is None: return None
            try: return round(float(str(v).replace(",", "")), 2)
            except ValueError: return None
        amv, pmv = clean(amv), clean(pmv)
        if amv is None and pmv is None:
            raise ValueError("LBMA 无有效定盘价")
        # LBMA timestamp 为 DD/MM HH:MM:SS，转换为 ISO 观察日
        raw_ts = am.get("timestamp") or pm.get("timestamp") or ""
        iso_asof = None
        try:
            from datetime import datetime as _dt
            iso_asof = _dt.strptime(raw_ts.split()[0], "%d/%m").replace(year=_dt.now().year).date().isoformat()
        except (ValueError, IndexError):
            iso_asof = None
        return {"status": "ok", "source": "LBMA Gold Price (ICE Benchmark Administration)",
                "url": LBMA_URL, "tier": "A-官方定盘价", "asof": iso_asof,
                "asof_raw": raw_ts, "am": amv, "pm": pmv,
                "note": "仅最新定盘价，历史需MyLBMA授权；AM约伦敦10:00、PM约15:00发布"}
    return cached("lbma", 21600, run, force=force)


def _num(v, dp=2):
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", ""))
        return round(f, dp) if math.isfinite(f) else None
    except (ValueError, TypeError):
        return None


def fetch_bea_core_pce(force=False):
    """BEA 官方 Personal Income and Outlays 历史对比表：PCE/核心PCE 同比。

    链接由发布页动态发现（月份路径每月变化），不硬编码；解析 BEA 官方 xlsx。
    """
    def run():
        import openpyxl
        h = requests.get(BEA_PI_URL, headers={"User-Agent": UA}, timeout=25).text
        links = re.findall(r'href="([^"]*hist\.xlsx)"', h, flags=re.I)
        if not links:
            raise ValueError("BEA 发布页未发现 hist.xlsx 链接")
        href = links[0]
        url = href if href.startswith("http") else BEA_HOST + href
        r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        if not r.content.startswith(b"PK"):
            raise ValueError("BEA 未返回 xlsx，禁止解析 HTML")
        wb = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)
        ws = wb.active
        rows = [[c for c in row] for row in ws.iter_rows(values_only=True)]
        title = str(rows[1][0]) if len(rows) > 1 and rows[1] and rows[1][0] else ""
        release = title or None
        observe = None
        # 观察月：优先从标题 "September 2026 ..." 解析；否则取表内 datetime（跳过发布日时间戳行）
        mt = re.search(r"([A-Z][a-z]+ \d{4})", title)
        if mt:
            for fmt in ("%B %Y", "%b %Y"):
                try:
                    observe = datetime.strptime(mt.group(1), fmt).date().replace(day=1).isoformat()
                    break
                except ValueError:
                    pass
        if observe is None:
            for row in rows[3:6]:
                for c in row:
                    if isinstance(c, datetime) and c.month and c.day == 1:
                        observe = c.date().isoformat()
                        break
                if observe:
                    break
        core = headline = None
        for idx, row in enumerate(rows):
            if row and str(row[0]).strip().startswith("Percent change from month one year ago"):
                for rr in rows[idx + 1:]:
                    lab = str(rr[0]).strip() if rr and rr[0] is not None else ""
                    if lab == "PCE":
                        headline = _num(rr[1]) if len(rr) > 1 else None
                    elif lab == "PCE, excluding food and energy":
                        core = _num(rr[1]) if len(rr) > 1 else None
                        break
                break
        if core is None:
            raise ValueError("BEA 表未找到核心PCE同比行")
        return {"status": "ok", "source": "U.S. BEA · Personal Income and Outlays", "url": url,
                "tier": "A-官方一手", "core_pce_yoy": core, "pce_yoy": headline,
                "asof": observe, "release": release,
                "note": "核心PCE=剔除食品与能源的PCE物价指数同比；BEA一手发布，链接由发布页动态发现"}
    return cached("bea_core_pce", 21600, run, force=force)


def fetch_chicago_nfci(force=False):
    """芝加哥联储官方 NFCI 周度 CSV（含 Credit/Risk/Leverage 分项）。"""
    def run():
        r = requests.get(NFCI_CSV_URL, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        rows = [x for x in csv.DictReader(io.StringIO(r.text)) if x.get("Friday_of_Week")]
        if not rows:
            raise ValueError("NFCI CSV 无有效数据")
        def pdate(s):
            return datetime.strptime(s, "%m/%d/%Y").date().isoformat()
        rows.sort(key=lambda x: datetime.strptime(x["Friday_of_Week"], "%m/%d/%Y"))
        last = rows[-1]
        return {"status": "ok", "source": "Federal Reserve Bank of Chicago · NFCI",
                "url": NFCI_CSV_URL, "tier": "A-央行一手", "asof": pdate(last["Friday_of_Week"]),
                "nfci": _num(last.get("NFCI"), 3), "credit": _num(last.get("Credit"), 3),
                "risk": _num(last.get("Risk"), 3), "leverage": _num(last.get("Leverage"), 3),
                "history": [{"date": pdate(x["Friday_of_Week"]), "value": _num(x.get("NFCI"), 3)}
                            for x in rows[-30:]],
                "note": "周频，周五截止；负值=金融条件宽松，正值=收紧；Credit分项衡量信用松紧"}
    return cached("chicago_nfci", 21600, run, force=force)


def fetch_fed_balance(force=False):
    """美联储理事会 H.4.1 合并资产负债表：总资产（周度，官方 HTML 表）。"""
    def run():
        from bs4 import BeautifulSoup
        r = requests.get(FED_H41_URL, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        txt = soup.get_text(" ", strip=True)
        m = re.search(r"Total assets\s*\(0\)\s+([\d,]+)", txt)
        if not m:
            raise ValueError("H.4.1 页面未找到 Total assets 行")
        total_mn = _num(m.group(1), 0)
        d = re.search(r"H\.4\.1\s*-\s*([A-Z][a-z]+ \d+, \d{4})", txt)
        asof = None
        if d:
            try:
                asof = datetime.strptime(d.group(1), "%B %d, %Y").date().isoformat()
            except ValueError:
                asof = d.group(1)
        return {"status": "ok", "source": "Federal Reserve Board · H.4.1", "url": FED_H41_URL,
                "tier": "A-央行一手", "asof": asof,
                "total_assets_mn": total_mn,
                "total_assets_tn": round(total_mn / 1e6, 3) if total_mn else None,
                "note": "H.4.1 合并资产负债表总资产，周频(周三止)；原表单位百万美元"}
    return cached("fed_balance", 21600, run, force=force)


def fetch_wgc_cb_monthly(force=False):
    """世界黄金协会央行黄金统计月报：全球央行月度净购金（吨）。"""
    def run():
        from bs4 import BeautifulSoup
        r = requests.get(WGC_CB_URL, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        txt = BeautifulSoup(r.text, "html.parser").get_text(" ", strip=True)
        m = re.search(r"reporting\s+([\d.]+)\s*t\s+of\s+net\s+purchases", txt, flags=re.I)
        if not m:
            raise ValueError("WGC 页面未找到月度净购金数值")
        val = _num(m.group(1), 1)
        mt = re.search(r"Central Bank Gold Statistics:\s*([A-Z][a-z]+ \d{4})", txt)
        dt = re.search(r"(\d{1,2} [A-Z][a-z]+, \d{4})", txt)
        period = mt.group(1) if mt else None
        published = dt.group(1) if dt else None
        asof = None
        try:
            asof = datetime.strptime(published, "%d %B, %Y").date().isoformat()
        except (ValueError, TypeError):
            pass
        return {"status": "ok", "source": "World Gold Council · Central Bank Gold Statistics",
                "url": WGC_CB_URL, "tier": "A-行业一手机构", "value": val,
                "period": period, "published": published, "asof": asof,
                "note": "全球央行月度净购金(吨)；WGC依据IMF IFS及各央行披露编制，取最新一期月报"}
    return cached("wgc_cb_monthly", 21600, run, force=force)


# ---------------------------------------------------------------------------
# 中国央行黄金储备（国家外汇管理局「官方储备资产」官方 XLSX）
# ---------------------------------------------------------------------------
SAFE_LIST_URL = "https://www.safe.gov.cn/safe/whcb/index.html"
SAFE_BASE = "https://www.safe.gov.cn"
OZ_TONNE = 0.0000311034768          # 1 金衡盎司 = 31.1034768 克
WAN_OZ_TONNE = OZ_TONNE * 10000     # 1 万盎司 ≈ 0.31103 吨


def fetch_pboc_gold(force=False):
    """中国央行黄金储备月度变化，取外汇管理局官方「官方储备资产」XLSX 的万盎司序列。

    为什么用外汇局而不是国外源：该数据只有中国官方按月首发，WGC/TE/IMF 均为转引且滞后，
    外汇局是官方机构（非自媒体），且提供可直接解析的 XLSX，符合「不用国内自媒体」的底线。
    月增持 = 本期万盎司 - 上期万盎司，换算成吨。
    """
    def run():
        from bs4 import BeautifulSoup
        import urllib.parse
        import openpyxl

        # 1) 栏目页找最新的「官方储备资产（20XX年）」条目
        # 外汇局页面实际是 UTF-8，但响应头声明 ISO-8859-1，必须显式指定编码否则中文全乱码
        r = requests.get(SAFE_LIST_URL, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        r.encoding = "utf-8"
        soup = BeautifulSoup(r.text, "html.parser")
        cands = []
        for a in soup.select("a[href]"):
            txt = a.get_text(" ", strip=True)
            m = re.search(r"官方储备资产[（(]\s*(20\d{2})\s*年\s*[）)]", txt)
            if m:
                href = urllib.parse.urljoin(SAFE_BASE, a["href"])
                if "/safe/" in href:
                    cands.append((int(m.group(1)), href))
        if not cands:
            raise ValueError("外汇局栏目页未找到「官方储备资产」条目")
        year, detail_url = max(cands)

        # 2) 详情页取 XLSX 直链（文件名带哈希，随月份变化，必须动态提取）
        r2 = requests.get(detail_url, headers={"User-Agent": UA}, timeout=25)
        r2.raise_for_status()
        r2.encoding = "utf-8"
        s2 = BeautifulSoup(r2.text, "html.parser")
        xlsx_url = None
        for a in s2.select("a[href]"):
            href = a["href"]
            if href.lower().split("?")[0].endswith(".xlsx") and "/file/file/" in href:
                xlsx_url = urllib.parse.urljoin(SAFE_BASE, href)
                break
        if not xlsx_url:
            raise ValueError("详情页未找到 XLSX 附件：%s" % detail_url)

        # 3) 下载并解析
        r3 = requests.get(xlsx_url, headers={"User-Agent": UA, "Referer": detail_url}, timeout=30)
        r3.raise_for_status()
        if not r3.content[:2] == b"PK":
            raise ValueError("附件不是有效 XLSX（可能被重定向到登录页）")
        wb = openpyxl.load_workbook(io.BytesIO(r3.content), data_only=True)
        ws = wb[wb.sheetnames[0]]

        # 表头行：含 20XX.MM 的月份标记，用于确定每个数据列属于哪个月
        month_cols = {}
        for row in ws.iter_rows(min_row=1, max_row=8):
            for cell in row:
                v = str(cell.value or "").replace("\xa0", "").strip()
                m = re.match(r"^(20\d{2})\.(\d{2})$", v)
                if m:
                    month_cols[cell.column] = (int(m.group(1)), int(m.group(2)))
            if month_cols:
                break

        # 万盎司行：整行单元格形如「7830万盎司」
        series = {}
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
            for cell in row:
                v = str(cell.value or "").replace("\xa0", "").strip()
                m = re.match(r"^([\d,]+)\s*万盎司$", v)
                if m and cell.column in month_cols:
                    series[month_cols[cell.column]] = float(m.group(1).replace(",", ""))
        if len(series) < 2:
            raise ValueError("万盎司序列不足两期，无法计算月度变化（解析到 %d 期）" % len(series))

        keys = sorted(series)
        latest, prev = keys[-1], keys[-2]
        cur, last = series[latest], series[prev]
        # 连续增持：从最新一期往回数，逐月递增的月数
        streak = 0
        for i in range(len(keys) - 1, 0, -1):
            if series[keys[i]] > series[keys[i - 1]]:
                streak += 1
            else:
                break
        period = "%04d-%02d" % latest
        prev_period = "%04d-%02d" % prev
        return {"status": "ok",
                "source": "国家外汇管理局 · 官方储备资产（%d年）XLSX" % year,
                "url": detail_url, "tier": "A-官方一手",
                "value": round(cur, 1), "unit": "万盎司",
                "value_tonnes": round(cur * WAN_OZ_TONNE, 1),
                "monthly_add_wan_oz": round(cur - last, 1),
                "monthly_add_tonnes": round((cur - last) * WAN_OZ_TONNE, 2),
                "prev_period": prev_period, "prev_wan_oz": round(last, 1),
                "period": period, "streak_months": streak,
                "asof": period + "-01",
                "note": ("外汇局官方储备资产表「4.黄金」万盎司子行；月增持=本期-上期，"
                         "1万盎司≈0.31103吨。官方仅公布整数万盎司，吨数存在±0.02吨舍入。"
                         "连续增持月数只在本年度表内统计，跨年未并入。")}
    return cached("pboc_gold", 21600, run, force=force)



def fetch_ff_futures(force=False):
    """CBOT 30天联邦基金期货近月合约：隐含政策利率观察（非FedWatch会议概率）。"""
    def run():
        import urllib.parse
        sym = urllib.parse.quote(CBOT_ZQ_SYMBOL, safe="")
        url = ("https://scanner.tradingview.com/symbol?symbol=" + sym
               + "&fields=close,change,description,update_mode")
        r = requests.get(url, headers={"User-Agent": UA}, timeout=20)
        r.raise_for_status()
        d = r.json()
        if not isinstance(d, dict) or "close" not in d:
            raise ValueError(str(d)[:80])
        price = float(d["close"])
        if not math.isfinite(price):
            raise ValueError("期货报价非有限数")
        return {"status": "ok", "source": "CBOT 30-Day Federal Funds Futures (via TradingView Scanner)",
                "url": url, "tier": "P-交易所期货行情", "future_price": round(price, 3),
                "implied_rate": round(100 - price, 3), "description": d.get("description"),
                "mode": d.get("update_mode"),
                "note": "近月ZQ隐含联邦基金利率=100-期货价；仅作政策预期观察，不是FedWatch的FOMC概率"}
    return cached("ff_futures", 3600, run, force=force)


def fetch_hy_oas_static(force=False):
    """ICE BofA 高收益债 OAS：读取静态抓取快照（应用运行时不联网）。

    FRED/ICE 端点在应用出口不可达且有再分发限制，故由维护者用网页抓取工具
    定期核验并固化到 data/static_snapshot.json；本函数只读该文件，属静态快照模式。
    """
    def run():
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "static_snapshot.json")
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        item = (doc.get("items") or {}).get("hy_oas") or {}
        val = item.get("value")
        if not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError("静态快照 hy_oas 数值无效")
        return {"status": "ok", "source": item.get("source", "ICE Data Indices / FRED 静态快照"),
                "url": item.get("url"), "tier": item.get("tier", "A-指数编制方一手"),
                "asof": item.get("asof"), "value": round(float(val), 2),
                "unit": item.get("unit", "%"), "series_id": item.get("series_id"),
                "scrape_mode": "static_snapshot", "snapshot_updated_at": doc.get("updated_at"),
                "verification_method": item.get("verification_method"),
                "license_note": item.get("license_note"),
                "note": "ICE BofA HY OAS；静态快照抓取，非实时；仅供内部研究摘要，不托管历史序列。"}
    return cached("hy_oas_static", 86400, run, force=force)


def fetch_term_premium_static(force=False):
    """10Y美债期限溢价(ACM)：读取静态核录快照（应用运行时不联网）。

    ACM期限溢价无法直接观测，是模型估算；一手序列端点(NY Fed/FRED)在应用出口
    不可达。故由维护者用网页抓取工具读取带明确观察期的券商研报原文(允许域名)，
    核对数值后固化到 data/static_snapshot.json；只作慢变量参考、不参与评分。
    """
    def run():
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "static_snapshot.json")
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        item = (doc.get("items") or {}).get("term_premium") or {}
        val = item.get("value")
        if not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError("静态快照 term_premium 数值无效")
        return {"status": "ok", "source": item.get("source", "ACM 静态快照"),
                "url": item.get("url"), "tier": item.get("tier", "A-一手模型经研报披露"),
                "asof": item.get("asof"), "value": round(float(val), 2),
                "prev": item.get("prev"), "unit": item.get("unit", "%"),
                "model": item.get("model"), "risk_neutral_rate": item.get("risk_neutral_rate"),
                "risk_neutral_prev": item.get("risk_neutral_prev"),
                "scrape_mode": "static_snapshot", "snapshot_updated_at": doc.get("updated_at"),
                "verification_method": item.get("verification_method"),
                "note": item.get("note", "ACM期限溢价模型估算快照；非实时、不参与评分。")}
    return cached("term_premium_static", 86400, run, force=force)


def fetch_pce_surprise_static(force=False):
    """PCE 同比实际值减事前共识：读取静态核录快照（应用运行时不联网）。

    BEA 官方只发布实际值，事前共识由持牌财经媒体披露；两者口径对齐后，
    由维护者用网页抓取工具核录『实际 vs 预期』并固化 surprise(百分点)到
    data/static_snapshot.json；本函数只读该文件，属静态快照模式。
    """
    def run():
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "static_snapshot.json")
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        item = (doc.get("items") or {}).get("pce_surprise") or {}
        val = item.get("value")
        if not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError("静态快照 pce_surprise 数值无效")
        if abs(float(val)) > 5:
            raise ValueError("静态快照 pce_surprise 超出合理范围(±5pp)")
        return {"status": "ok", "source": item.get("source", "BEA + 媒体核录共识（静态快照）"),
                "url": item.get("url"), "tier": item.get("tier", "A-官方发布+媒体共识"),
                "asof": item.get("asof"), "release_date": item.get("release_date"),
                "value": round(float(val), 3), "unit": item.get("unit", "百分点"),
                "actual_yoy": item.get("actual_yoy"), "core_actual_yoy": item.get("core_actual_yoy"),
                "consensus_yoy": item.get("consensus_yoy"),
                "scrape_mode": "static_snapshot", "snapshot_updated_at": doc.get("updated_at"),
                "verification_method": item.get("verification_method"), "note": item.get("note")}
    return cached("pce_surprise_static", 86400, run, force=force)


def fetch_fred_static(force=False):
    """FRED 断连序列（非农/广义美元/债务GDP比）：读取静态核录快照（运行时不联网）。

    这些序列均由一手机构(BLS/美联储H.10/OMB)发布，经 FRED 页面披露；应用出口
    FRED 直连不可达，故由维护者用网页抓取工具核录最新 observation 固化到
    data/static_snapshot.json。本函数只读该文件，返回按 series_id 命名的子组，
    供准入层以 {组}.{序列} 的方式读取。
    """
    def run():
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "static_snapshot.json")
        with open(path, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        group = (doc.get("items") or {}).get("fred_static") or {}
        series = group.get("series") or {}
        out = {"status": "ok", "scrape_mode": "static_snapshot",
               "source": group.get("label", "FRED 静态核录"),
               "snapshot_updated_at": doc.get("updated_at"),
               "verification_method": group.get("verification_method"),
               "note": group.get("note")}
        for sid, item in series.items():
            val = item.get("value")
            if not isinstance(val, (int, float)) or not math.isfinite(val):
                continue
            # 以 series_id（FRED 官方代码，如 PAYEMS）为键，与准入层/fredv 一致
            key = item.get("series_id") or sid
            out[key] = {"status": "ok", "value": round(float(val), 5),
                        "unit": item.get("unit"), "asof": item.get("asof"),
                        "asof_label": item.get("asof_label"),
                        "source": item.get("source"), "url": item.get("url"),
                        "series_id": item.get("series_id"), "tier": item.get("tier"),
                        "updated_at": item.get("updated_at"), "scrape_mode": "static_snapshot"}
        return out
    return cached("fred_static", 86400, run, force=force)


def fetch_comexlive(force=False):
    """comexlive.org COMEX 期货动态历史 + 实时快照（委托 comexlive 模块）。

    仅供交叉核对与六天对照表期货列；COMEX 期货口径，不冒充现货金/即期美元指数。
    """
    import comexlive
    return comexlive.fetch_comexlive(force=force)


def fetch_tradingview_markets(force=False):
    """TradingView 市场概览页（/markets/）官方板块焦点品种目录（委托 tradingview_markets 模块）。

    品种分类目录，非报价源；报价仍由 scanner 提供。不进入评分/预警，仅作覆盖披露与口径交叉核对。
    """
    import tradingview_markets
    return tradingview_markets.fetch_tradingview_markets(force=force)


def fetch_spot_history(force=False):
    """现货金 XAU/USD（新浪）、美元指数 DXY（东财）与 WGC 日度定盘价（委托 spot_history 模块）。

    替代 Investing 禁用接口的 gold/dxy 两列；只补核录未覆盖的新日期，不覆盖同日、不写脏值。
    """
    import spot_history
    return spot_history.fetch_spot_history(force=force)


def fetch_broker_hist(force=False):
    """券商平台美债收益率（东财171系列）与原油期货（新浪CL/OIL）日线（委托 broker_hist 模块）。

    替代失效的 Treasury 官方CSV，补齐六天表 us10y/tips10 + 新增 us02y/us30y；
    原油期货仅作交叉核对、不冒充现货；只补核录未覆盖的新日期，不覆盖同日、不写脏值。
    """
    import broker_hist
    return broker_hist.fetch_broker_hist(force=force)


def fetch_tv_daily_snapshot(force=False):
    """TradingView（国外主流平台）当日快照按 UTC 日归档（委托 tv_daily_snapshot 模块）。

    日历新一天的时点观测补充：抓取快照、非收盘，不进六天表收盘列/评分/预警。
    六天表仍按纽约17点已完成交易日收盘准入。
    """
    import tv_daily_snapshot
    return tv_daily_snapshot.fetch_tv_daily_snapshot(force=force)


def fetch_spdr_hist(force=False):
    """SPDR GLD 官方每日持仓吨数（委托 spdr_hist 模块）；供六天表 spdr 列。"""
    import spdr_hist
    return spdr_hist.fetch_spdr_hist(force=force)


def fetch_tv_hist(force=False):
    """TradingView Scanner 最近 3 根日线兜底（委托 tv_hist 模块）；补美元/美债断连缺口。"""
    import tv_hist
    return tv_hist.fetch_tv_hist(force=force)


def fetch_te_hist(force=False):
    """Trading Economics 原油期货与美元指数日线（委托 te_hist 模块）。"""
    import te_hist
    return te_hist.fetch_te_hist(force=force)


JOBS = {"cboe_vix": fetch_cboe_vix, "ecb_fx": fetch_ecb_fx,
        "nyfed_rates": fetch_nyfed_rates, "eia_wti": fetch_eia_wti,
        "eia_brent": fetch_eia_brent, "broker_hist": fetch_broker_hist,
        "wgc": fetch_wgc, "lbma": fetch_lbma,
        "bea_core_pce": fetch_bea_core_pce, "chicago_nfci": fetch_chicago_nfci,
        "fed_balance": fetch_fed_balance, "wgc_cb_monthly": fetch_wgc_cb_monthly,
        "ff_futures": fetch_ff_futures, "hy_oas_static": fetch_hy_oas_static,
        "pce_surprise_static": fetch_pce_surprise_static, "fred_static": fetch_fred_static,
        "term_premium_static": fetch_term_premium_static, "comexlive": fetch_comexlive,
        "tradingview_markets": fetch_tradingview_markets, "spot_history": fetch_spot_history,
        "spdr_hist": fetch_spdr_hist, "tv_hist": fetch_tv_hist, "te_hist": fetch_te_hist,
        "tv_daily_snapshot": fetch_tv_daily_snapshot,
        "fomc_prob": fed_prob.fetch_fomc_prob, "pboc_official": fetch_pboc_gold}


def collect(force=False, job_timeout=150):
    """并发刷新各源；单源超过 job_timeout 秒即标记 timeout 并继续，
    不让某个卡死的源把整轮刷新（以及 macro_running 状态）无限拖住。"""
    result = {}
    ex = ThreadPoolExecutor(max_workers=4)
    try:
        fs = {k: ex.submit(fn, force) for k, fn in JOBS.items()}
        for k, f in fs.items():
            try:
                result[k] = f.result(timeout=job_timeout)
            except FuturesTimeout:
                result[k] = {"status": "timeout", "error": "%ss 未返回" % job_timeout}
            except Exception as exc:
                result[k] = {"status": "failed", "error": str(exc)[:160]}
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    result["fiscal"] = derive_fiscal(force)
    result["collected_at"] = datetime.now(timezone.utc).astimezone().isoformat()
    return result


def refresh_all():
    return collect(force=True)
