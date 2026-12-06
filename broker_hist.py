# -*- coding: utf-8 -*-
"""券商/财经平台动态日线源：美债收益率（东方财富）与原油期货（新浪财经）。

U.S. Treasury 官方日度 CSV 端点整体 404（2026-12-03 实测），六天表 us10y/
tips10 在窗口滚动后大面积失败。本模块用两个允许域名内的公开日线接口补齐：

  * 美债收益率 : 东方财富 push2his 股票K线 secid=171.US2Y/US5Y/US10Y/US30Y
                 （名义收益率）与 171.UI10Y（10年期通胀国债收益率=TIPS实际收益率）。
                 与 Treasury 已核录同日值核对：11-25 名义10Y 4.858 vs 4.85、
                 11-27 4.9335 vs 4.94，TIPS 11-25 2.7389 vs 2.73，口径一致。
  * 原油期货   : 新浪财经 GlobalFuturesService CL(WTI)/OIL(Brent) 日线，
                 用于对 comextive 期货列做交叉核对（期货口径，不冒充现货）。

口径纪律：
  * 只取已完成日线收盘，排除当日盘中（防前视）。
  * 只补核录未覆盖的新日期，同日保留核录值；不覆盖、不混价、不写脏值。
  * 东财 171 为券商/行情平台报价，非 Treasury 官方 indicative bid，来源与
    reason 中明确标注；平台在官方休市日（如感恩节 11-26）仍可能有报价，
    属于平台口径，与官方债市休市不冲突，分别披露。
  * 失败返回 failed 并继承旧缓存，绝不写空、不洗白。
"""
import json
import re
from datetime import datetime, timezone

import requests

import sources

UA = sources.UA
EM_REFERER = "https://quote.eastmoney.com/"
EM_KLINE = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
            "fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55&klt=101&fqt=0&"
            "end=20500101&lmt=120&secid=")
SINA_FUT = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
            "var%20t=/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=")
SINA_REFERER = "https://finance.sina.com.cn/"
MAX_POINTS = 40

# 本系统键 -> 券商品种元数据
PRODUCTS = {
    "wti_fut": {
        "name": "WTI 原油期货（新浪 CL）", "unit": "美元/桶", "fetch": "sina", "symbol": "CL",
        "source": "新浪财经 GlobalFuturesService CL 日线（WTI 原油期货）",
        "basis": ("新浪财经 WTI 原油期货日线收盘（期货口径）；与 comextive CL 期货列作交叉核对，"
                  "不冒充 EIA 现货，日界以源站为准"),
    },
    "brent_fut": {
        "name": "Brent 原油期货（新浪 OIL）", "unit": "美元/桶", "fetch": "sina", "symbol": "OIL",
        "source": "新浪财经 GlobalFuturesService OIL 日线（Brent 原油期货）",
        "basis": ("新浪财经 Brent 原油期货日线收盘（期货口径）；与 comexlive Brent 期货列作交叉核对，"
                  "不冒充 EIA 现货，日界以源站为准"),
    },
    "tips10": {
        "name": "美国10年期通胀国债收益率(TIPS实际)", "unit": "%", "fetch": "eastmoney", "secid": "171.UI10Y",
        "source": "东方财富 push2his 日线 secid=171.UI10Y（美国10年期通胀国债收益率=TIPS实际收益率）",
        "basis": ("东方财富券商行情平台日度收盘实际收益率；与 Treasury 已核录 TIPS 同日收盘差≤0.06pp，"
                  "非官方 indicative bid，日界以平台为准"),
    },
    "us02y": {
        "name": "美国2年期国债收益率", "unit": "%", "fetch": "eastmoney", "secid": "171.US2Y",
        "source": "东方财富 push2his 日线 secid=171.US2Y（美国2年期国债收益率）",
        "basis": ("东方财富券商行情平台日度收盘收益率；非 U.S. Treasury 官方 indicative bid，"
                  "日界/报价时刻以平台为准，仅作同日期历史对照"),
    },
    "us10y": {
        "name": "美国10年期国债收益率", "unit": "%", "fetch": "eastmoney", "secid": "171.US10Y",
        "source": "东方财富 push2his 日线 secid=171.US10Y（美国10年期国债收益率）",
        "basis": ("东方财富券商行情平台日度收盘收益率；与 Treasury 已核录同日收盘差≤0.01pp，"
                  "非官方 indicative bid，日界以平台为准"),
    },
    "us30y": {
        "name": "美国30年期国债收益率", "unit": "%", "fetch": "eastmoney", "secid": "171.US30Y",
        "source": "东方财富 push2his 日线 secid=171.US30Y（美国30年期国债收益率）",
        "basis": ("东方财富券商行情平台日度收盘收益率；非 U.S. Treasury 官方 indicative bid，"
                  "日界/报价时刻以平台为准，仅作同日期历史对照"),
    },
}


def _num(v):
    try:
        x = float(v)
        return round(x, 4) if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _completed(day, today):
    return day is not None and day < today


def parse_eastmoney(payload):
    """解析东财收益率 K线 JSON。字段序：日期,开,收,高,低。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    lines = data.get("klines") if isinstance(data, dict) else None
    if not lines:
        raise ValueError("东财收益率 K线数据未找到")
    today = datetime.now(timezone.utc).date().isoformat()
    out = []
    for line in lines:
        parts = line.split(",")
        if len(parts) < 5:
            continue
        day, close = parts[0], _num(parts[2])
        if not day or close is None or not _completed(day, today):
            continue
        out.append({"date": day, "asof": day, "value": close,
                    "open": _num(parts[1]), "high": _num(parts[3]), "low": _num(parts[4]),
                    "status": "ok", "completed": True})
    return out[-MAX_POINTS:]


def parse_sina(text):
    """解析新浪期货 jsonp 日线。"""
    m = re.search(r"var\s+\w+\s*=\s*\((\[.*\])\);", text or "", re.S)
    if not m:
        raise ValueError("新浪期货 jsonp 数据未找到")
    rows = json.loads(m.group(1))
    today = datetime.now(timezone.utc).date().isoformat()
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        day, close = r.get("date"), _num(r.get("close"))
        if not day or close is None or not _completed(day, today):
            continue
        out.append({"date": day, "asof": day, "value": close,
                    "open": _num(r.get("open")), "high": _num(r.get("high")), "low": _num(r.get("low")),
                    "status": "ok", "completed": True})
    return out[-MAX_POINTS:]


def fetch_broker_hist(force=False, budget=80):
    """抓取券商平台美债收益率与原油期货日线；force=True 时重抓。

    budget: 单次抓取总预算（秒）。东财持续 RemoteDisconnected 时，8 次重试×20s 超时
    串行 6 品种会把后台刷新拖到 20 分钟以上（macro_running 长期为 true 的根因）；
    改为 4 次重试/12s 超时 + 总预算，超预算即跳过剩余品种并继承旧缓存，不写脏值。
    """
    def run():
        import time
        started = time.time()
        out = {
            "status": "ok",
            "source": "东方财富美债收益率 + 新浪原油期货日线（券商/财经平台）",
            "url": "https://quote.eastmoney.com/",
            "tier": "P-专业行情",
            "records": {}, "sources": {}, "failed": [],
            "note": ("券商平台动态日线：美债收益率(东财171系列)、原油期货(新浪CL/OIL)；"
                     "替代失效的 Treasury 官方CSV，只补核录未覆盖的新日期、不覆盖同日、不写脏值"),
        }
        prev = sources._cache_get("broker_hist")
        prev_records = prev.get("records", {}) if isinstance(prev, dict) else {}

        sess = requests.Session()

        def one(meta):
            last = None
            # 东财 push2his 偶发 RemoteDisconnected（限流）：2 次重试、单次 8s 超时。
            # 单品种最坏约 18s，配合熔断避免把总预算吃光；新浪期货排在前面，不会被东财拖累。
            for attempt in range(2):
                if time.time() - started > budget:
                    raise TimeoutError("券商源抓取超出总预算 %ss" % budget)
                try:
                    if meta["fetch"] == "eastmoney":
                        with sources.EM_LOCK:   # 与 spot_history 串行，避免同时打东财被限流
                            r = sess.get(EM_KLINE + meta["secid"],
                                         headers={"User-Agent": UA, "Referer": EM_REFERER,
                                                  "Accept": "*/*", "Connection": "keep-alive"}, timeout=8)
                        r.raise_for_status()
                        return parse_eastmoney(r.json())
                    r = sess.get(SINA_FUT + meta["symbol"],
                                 headers={"User-Agent": UA, "Referer": SINA_REFERER}, timeout=18)
                    r.raise_for_status()
                    return parse_sina(r.text)
                except Exception as exc:
                    last = exc
                    if attempt < 1:
                        time.sleep(1.0)
            raise last

        em_streak = 0          # 东财连续失败品种数
        EM_CIRCUIT = 2         # 连续 2 个品种彻底失败即熔断，剩余东财品种快速跳过
        for key, meta in PRODUCTS.items():
            if meta["fetch"] == "eastmoney" and em_streak >= EM_CIRCUIT:
                out["failed"].append({"key": key, "error": "东财连续 %d 个品种失败，熔断跳过（不耗预算）" % em_streak})
                inherited = prev_records.get(key)
                if inherited:
                    out["records"][key] = inherited
                    out["sources"][key] = {"status": "stale", "source": meta["source"],
                                           "count": len(inherited), "asof": inherited[-1]["date"],
                                           "error": "东财熔断"}
                continue
            if time.time() - started > budget:
                out["failed"].append({"key": key, "error": "超出抓取总预算 %ss，跳过" % budget})
                inherited = prev_records.get(key)
                if inherited:
                    out["records"][key] = inherited
                    out["sources"][key] = {"status": "stale", "source": meta["source"],
                                           "count": len(inherited), "asof": inherited[-1]["date"],
                                           "error": "超出抓取总预算"}
                continue
            try:
                recs = one(meta)
                time.sleep(1.2)  # 品种间隔：东财对连续请求敏感，拉开间隔降低断连概率
                if not recs:
                    raise ValueError("无有效日线记录")
                meta_url = ("https://quote.eastmoney.com/" if meta["fetch"] == "eastmoney"
                            else "https://finance.sina.com.cn/")
                for rec in recs:
                    rec["source"] = meta["source"]
                    rec["close_basis"] = meta["basis"]
                    rec["url"] = meta_url
                out["records"][key] = recs
                out["sources"][key] = {"status": "ok", "source": meta["source"],
                                       "count": len(recs), "asof": recs[-1]["date"]}
                if meta["fetch"] == "eastmoney":
                    em_streak = 0
            except Exception as exc:
                if meta["fetch"] == "eastmoney":
                    em_streak += 1
                out["failed"].append({"key": key, "error": str(exc)[:120]})
                inherited = prev_records.get(key)
                if inherited:
                    out["records"][key] = inherited
                    out["sources"][key] = {"status": "stale", "source": meta["source"],
                                           "count": len(inherited), "asof": inherited[-1]["date"],
                                           "error": str(exc)[:120]}
        if not out["records"]:
            raise ValueError("券商平台美债/原油日线均未取得")
        dates = [r["date"] for rs in out["records"].values() for r in rs]
        out["asof"] = max(dates) if dates else None
        out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        return out

    return sources.cached("broker_hist", 86400, run, force=force)
