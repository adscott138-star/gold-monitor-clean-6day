# -*- coding: utf-8 -*-
"""现货金 XAU/USD 与美元指数 DXY 动态日线源（替代 Investing 禁用接口）。

Investing 历史接口 403 后，六天表 gold（现货金 XAU/USD）与 dxy（美元指数）
两列只剩截至 11-19 的人工核录，窗口滚动后全空。本模块以两个允许域名内的
公开日线接口补齐这两列：

  * 现货金 XAU/USD : 新浪财经 GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=XAU
                     —— 与 Investing 核录同日收盘差 ±0.06%（实测 24 日），口径一致。
  * 美元指数 DXY   : 东方财富 push2his 股票K线 secid=100.UDI（名称「美元指数」）
                     —— 与 Investing 核录 DX 期货同日差 0~0.15%（实测 23 日），口径高度一致。

口径纪律：
  * 只取已完成日线收盘，排除当日盘中（防前视）；只保留最近 40 个交易日。
  * 与 comextive 合并策略一致：只补核录未覆盖的新日期，同日保留核录值，
    不覆盖、不混价、不写脏值；失败返回 failed 并保留缓存。
  * DXY 为即期美元指数（东财「美元指数」），非 ICE 官方结算、非 USDIDX 衍生，
    来源标注中明确说明与旧 DX 期货口径的约 0.1% 差异。
"""
import json
import re
from datetime import datetime, timezone, timedelta

import requests

import sources

UA = sources.UA
SINA_XAU_URL = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
                "var%20t=/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=XAU")
SINA_REFERER = "https://finance.sina.com.cn/"
EM_REFERER = "https://quote.eastmoney.com/"  # 东财 push2his 无 Referer 时偶发 RemoteDisconnected
EM_UDI_URL = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?"
              "fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56&klt=101&fqt=0&"
              "end=20500101&lmt=120&secid=100.UDI")
MAX_POINTS = 40

# 本系统键 -> 品种元数据
PRODUCTS = {
    "gold": {
        "name": "现货金 XAU/USD", "unit": "美元/盎司", "url": "https://finance.sina.com.cn/",
        "fetch": "sina",
        "source": "新浪财经 GlobalFuturesService XAU 日线（现货金 XAU/USD）",
        "basis": ("新浪 XAU 日线收盘（现货金 XAU/USD 口径）；与已核录 Investing XAU/USD 同日收盘差±0.06%，"
                  "日界/收盘时刻以源站为准，非交易所结算价"),
    },
    "dxy": {
        "name": "美元指数 DXY", "unit": "点", "url": "https://quote.eastmoney.com/",
        "fetch": "eastmoney",
        "source": "东方财富 push2his 日线 secid=100.UDI（美元指数）",
        "basis": ("东财即期美元指数(DXY)日线收盘；与已核录 Investing DX 期货同日差 0~0.15%，"
                  "为即期指数、非 ICE 官方结算、非 USDIDX 衍生，口径分列"),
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


def parse_sina_xau(text):
    """解析新浪 XAU jsonp 日线，返回 [(date, open, high, low, close), ...]。"""
    m = re.search(r"var\s+\w+\s*=\s*\((\[.*\])\);", text or "", re.S)
    if not m:
        raise ValueError("新浪 XAU jsonp 数据未找到")
    rows = json.loads(m.group(1))
    today = datetime.now(timezone.utc).date().isoformat()
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        day = r.get("date")
        close = _num(r.get("close"))
        if not day or close is None or not _completed(day, today):
            continue
        out.append({
            "date": day, "asof": day, "value": close,
            "open": _num(r.get("open")), "high": _num(r.get("high")), "low": _num(r.get("low")),
            "status": "ok", "completed": True,
        })
    return out[-MAX_POINTS:]


def parse_em_udi(payload):
    """解析东财 UDI K线 JSON，返回记录列表。字段序：日期,开,收,高,低,量。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    lines = data.get("klines") if isinstance(data, dict) else None
    if not lines:
        raise ValueError("东财 UDI K线数据未找到")
    today = datetime.now(timezone.utc).date().isoformat()
    out = []
    for line in lines:
        parts = line.split(",")
        if len(parts) < 5:
            continue
        day = parts[0]
        close = _num(parts[2])
        if not day or close is None or not _completed(day, today):
            continue
        out.append({
            "date": day, "asof": day, "value": close,
            "open": _num(parts[1]), "high": _num(parts[3]), "low": _num(parts[4]),
            "status": "ok", "completed": True,
        })
    return out[-MAX_POINTS:]


def fetch_spot_history(force=False, budget=55):
    """抓取现货金 XAU/USD 与美元指数 DXY 日线；force=True 时重抓。

    budget: 单次抓取总预算（秒），超预算跳过剩余品种并继承旧缓存，
    避免东财持续断连时把后台刷新拖长（macro_running 长期为 true 的根因之一）。
    """
    def run():
        import time
        started = time.time()
        out = {
            "status": "ok",
            "source": "新浪财经 XAU + 东方财富 UDI 日线（替代 Investing 禁用接口）",
            "url": "https://finance.sina.com.cn/",
            "tier": "P-专业行情",
            "records": {}, "sources": {}, "failed": [],
            "note": ("现货金 XAU/USD(新浪)与美元指数 DXY(东财)动态日线，替代 Investing 禁用接口；"
                     "与已核录同日收盘差≤0.15%，只补核录未覆盖的新日期、不覆盖同日、不写脏值"),
        }
        raw = {}
        # 旧缓存：某 key 本次抓取失败时继承其历史记录，避免干净缓存被残缺结果覆盖
        # 导致六天表整列变空（东财/Sina 偶发连接重置时曾触发）。
        prev = sources._cache_get("spot_history")
        prev_records = prev.get("records", {}) if isinstance(prev, dict) else {}

        def one(key):
            # 新浪/东财偶发连接重置或超时；重试 3 次，单次超时收紧到 15/12s。
            meta = PRODUCTS[key]
            last = None
            for attempt in range(3):
                if time.time() - started > budget:
                    raise TimeoutError("现货源抓取超出总预算 %ss" % budget)
                try:
                    if meta["fetch"] == "sina":
                        r = requests.get(SINA_XAU_URL,
                                         headers={"User-Agent": UA, "Referer": SINA_REFERER}, timeout=15)
                        r.raise_for_status()
                        return parse_sina_xau(r.text)
                    with sources.EM_LOCK:   # 与 broker_hist 串行，避免同时打东财被限流
                        r = requests.get(EM_UDI_URL,
                                         headers={"User-Agent": UA, "Referer": EM_REFERER}, timeout=12)
                    r.raise_for_status()
                    return parse_em_udi(r.json())
                except Exception as exc:
                    last = exc
                    if attempt < 2:
                        time.sleep(1.5 * (attempt + 1))
            raise last

        for key, meta in PRODUCTS.items():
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
                recs = one(key)
                if not recs:
                    raise ValueError("无有效日线记录")
                for rec in recs:
                    rec["source"] = meta["source"]
                    rec["close_basis"] = meta["basis"]
                    rec["url"] = meta["url"]
                out["records"][key] = recs
                out["sources"][key] = {
                    "status": "ok", "source": meta["source"], "url": meta["url"],
                    "count": len(recs), "asof": recs[-1]["date"],
                }
            except Exception as exc:
                out["failed"].append({"key": key, "error": str(exc)[:120]})
                # 继承旧缓存该 key 的记录并标记 stale，绝不写空、不洗白
                inherited = prev_records.get(key)
                if inherited:
                    out["records"][key] = inherited
                    out["sources"][key] = {
                        "status": "stale", "source": meta["source"], "url": meta["url"],
                        "count": len(inherited), "asof": inherited[-1]["date"],
                        "error": str(exc)[:120],
                    }
        if not out["records"]:
            raise ValueError("现货金/美元指数均未取得日线")
        dates = [r["date"] for rs in out["records"].values() for r in rs]
        out["asof"] = max(dates) if dates else None
        out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        return out

    return sources.cached("spot_history", 86400, run, force=force)
