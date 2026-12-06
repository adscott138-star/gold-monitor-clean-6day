# -*- coding: utf-8 -*-
"""TradingView（国外主流平台）当日快照按 UTC 日归档 —— 六天表收盘列之外的时点观测补充。

背景与口径纪律
--------------
六天对照表严格按纽约 17:00「已完成交易日收盘」准入，不能塞入当日盘中快照
（防前视铁律）。但当北京时间已跨入新的一天（如 2026-12-03 上午）而美东
当日（12-03）尚未开盘时，六天表最新完成日仍是上一交易日（12-02）——这是
正确状态，不是缺数据。为让「数据库」在日历新的一天有可核验的国外主流平台
记录，本模块用 TradingView Scanner 抓取当日快照，按 UTC 日期归档成一条
**时点观测**，并明确：

  * 抓取时刻快照，非交易所结算/收盘价；
  * 只作时点观测与口径交叉核对，**不进入六天表收盘列、不进入七维评分、
    不进入三值预警**；
  * 每个 UTC 日只保留一条（当日最近一次抓取），同日重抓取新不回退；
  * 失败保留缓存、不写脏值；非有限数不落库。

为什么是 TradingView
--------------------
实测国外主流平台的免授权历史日线端点全部不可达：Yahoo Finance（429 限流）、
Stooq（验证码）、Barchart / Investing.com / goldprice.org（403）、
FMP / Finnhub / metals.dev / goldapi（需授权 key）。TradingView Scanner
（scanner.tradingview.com，用户指定平台）是唯一稳定返回当日快照的国外主流
平台，故用它做「当日观测」补充（不是历史收盘替代）。

品种：六天表核心列的对应现货/期货/利率 —— 现货金 XAU/USD、COMEX 期金、
DXY、10Y 美债、WTI / Brent 原油。
"""
import math
from datetime import datetime, timezone

import requests

import sources

UA = sources.UA
TV_ENDPOINT = "https://scanner.tradingview.com/symbol"
MAX_DAYS = 30  # 保留最近 30 个 UTC 日观测

# 本系统键 -> (TradingView symbol, 名称, 单位, 小数位, 六天表对应列)
WATCH = {
    "gold_spot": ("OANDA:XAUUSD", "伦敦现货金 XAU/USD", "USD/oz", 2, "gold"),
    "gold_fut":  ("COMEX:GC1!",   "COMEX 主力期金",     "USD/oz", 2, "comex"),
    "dxy":       ("TVC:DXY",      "美元指数 DXY",       "点",     2, "dxy"),
    "us10y":     ("TVC:US10Y",    "10年期美债收益率",   "%",      3, "us10y"),
    "wti":       ("NYMEX:CL1!",   "WTI 原油",           "USD/bbl", 2, "wti_fut"),
    "brent":     ("NYMEX:BZ1!",   "Brent 原油",         "USD/bbl", 2, "brent_fut"),
}
FIELDS = "close,change,open,high,low,time,update_mode"


def _num(v, dp):
    try:
        x = float(v)
        return round(x, dp) if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _one(sym, dp):
    r = requests.get(TV_ENDPOINT,
                     params={"symbol": sym, "fields": FIELDS},
                     headers={"User-Agent": UA}, timeout=15)
    r.raise_for_status()
    d = r.json()
    if not isinstance(d, dict) or "close" not in d:
        raise ValueError("快照缺 close")
    price = _num(d.get("close"), dp)
    if price is None:
        raise ValueError("快照非有限数值")
    tv_time = d.get("time")
    tv_iso = None
    if isinstance(tv_time, (int, float)) and tv_time > 0:
        try:
            tv_iso = datetime.fromtimestamp(float(tv_time), timezone.utc).isoformat()
        except (ValueError, OverflowError):
            tv_iso = None
    return {
        "price": price,
        "chg_pct": _num(d.get("change"), 3),
        "open": _num(d.get("open"), dp),
        "high": _num(d.get("high"), dp),
        "low": _num(d.get("low"), dp),
        "tv_time": tv_time,
        "tv_time_iso": tv_iso,
        "update_mode": d.get("update_mode"),
    }


def fetch_tv_daily_snapshot(force=False):
    """抓取并归档当日（UTC）TradingView 快照；force=True 时重抓。"""
    def run():
        from concurrent.futures import ThreadPoolExecutor
        prev = sources._cache_get("tv_daily_snapshot")
        today = datetime.now(timezone.utc).date().isoformat()
        captured = datetime.now(timezone.utc).isoformat()
        values, failed = {}, []
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {}
            for key, (sym, name, unit, dp, col) in WATCH.items():
                futs[key] = ex.submit(_one, sym, dp)
            for key, fu in futs.items():
                sym, name, unit, dp, col = WATCH[key]
                try:
                    v = fu.result()
                    v.update(symbol=sym, name=name, unit=unit, six_day_column=col, status="ok")
                    values[key] = v
                except Exception as exc:
                    failed.append({"key": key, "symbol": sym, "error": str(exc)[:100]})
        if not values:
            raise ValueError("当日快照全部抓取失败")
        out = {
            "status": "ok",
            "source": "TradingView Scanner (scanner.tradingview.com) 当日快照归档",
            "url": "https://www.tradingview.com/markets/",
            "tier": "P-专业行情",
            "utc_date": today,
            "asof": today,
            "captured_at": captured,
            "values": values,
            "failed": failed,
            "note": ("国外主流平台 TradingView 抓取时刻快照（非结算/收盘价）；"
                     "仅作日历新一天的时点观测与口径交叉核对，不进六天表收盘列、"
                     "不进七维评分、不进三值预警；每个 UTC 日保留一条。"),
            "basis": ("抓取快照·非收盘；六天表仍按纽约17点已完成交易日收盘准入，"
                      "12-03 美东盘未开盘时最新完成日仍为上一交易日。"),
        }
        # 按 UTC 日归档：同日取最近一次，跨日追加；只留最近 MAX_DAYS 天。
        recs = dict(prev.get("records", {})) if isinstance(prev, dict) else {}
        day = out.get("utc_date")
        if day:
            recs[day] = {
                "utc_date": day, "asof": out.get("asof"),
                "captured_at": out.get("captured_at"), "values": out.get("values", {}),
                "failed": out.get("failed", []), "note": out.get("note"), "basis": out.get("basis"),
            }
        out["records"] = {d: recs[d] for d in sorted(recs)[-MAX_DAYS:]}
        out["latest_date"] = max(recs) if recs else day
        return out

    return sources.cached("tv_daily_snapshot", 3600, run, force=force)
