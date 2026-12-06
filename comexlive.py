# -*- coding: utf-8 -*-
"""comexlive.org 动态历史源（COMEX 期货口径，非现货）。

从各品种页内嵌的 ``window.FD_DATA.hist``（秒级时间戳 + 日线收盘）提取序列，
用于补齐六天对照表中 COMEX 期金 / WTI 原油期货 / Brent 原油期货三列，
并在补充观测区提供实时交叉核对。

口径纪律：
  * 该站为 COMEX 期货站，黄金页是 GC 连续期约（非现货 XAU/USD），
    原油页是 CL/LCO 期货 —— 一律按期货口径标注，不冒充现货、不冒充即期 DXY。
  * hist 本身是已完成日线收盘（intra 才是盘中），仅额外排除当日盘中防前视。
  * 每次 force 刷新重抓，随交易日推进滚动到最新已完成交易日；
    失败返回 failed 并保留缓存，不写脏值。
"""
import json
import math
import re
import time
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor

import requests

import sources

UA = sources.UA
BASE_URL = "https://comexlive.org"
PAGE_URL = BASE_URL + "/{slug}/"

# 本系统键 -> (comexlive 品种 slug, 来源说明)
# 覆盖 Investing 禁用接口曾提供的广谱期货日线；均为 COMEX/NYMEX 期货口径，
# 与现货金 XAU/USD、即期美元指数严格分列。前三键进六天表，其余作补充覆盖与交叉核对。
PRODUCTS = {
    "comex": ("gold", "COMEX Gold Futures（GC 连续）· comexlive.org"),
    "wti_fut": ("crude-oil", "WTI Crude Oil Futures（CL）· comexlive.org"),
    "brent_fut": ("brent-oil", "Brent Oil Futures（LCO）· comexlive.org"),
    "silver_fut": ("silver", "COMEX Silver Futures（SI 连续）· comexlive.org"),
    "copper_fut": ("copper", "COMEX Copper Futures（HG 连续）· comexlive.org"),
    "platinum_fut": ("platinum", "NYMEX Platinum Futures（PL 连续）· comexlive.org"),
    "palladium_fut": ("palladium", "NYMEX Palladium Futures（PA 连续）· comexlive.org"),
    "natgas_fut": ("natural-gas", "NYMEX Natural Gas Futures（NG 连续）· comexlive.org"),
    "gasoline_fut": ("gasoline", "NYMEX Gasoline Futures（RB 连续）· comexlive.org"),
}
# 进入六天对照表的键（必须与 historical.BASIS 对齐）；其余仅作补充覆盖/交叉核对
TABLE_KEYS = ("comex", "wti_fut", "brent_fut")
MAX_POINTS = 40  # 每键保留最近 40 个交易日，足够六天窗口滚动

_HIST_RE = re.compile(r"window\.FD_DATA\s*=\s*(\{.*?\});", re.S)
_FEED_RE = re.compile(r"window\.FD_FEED\s*=\s*(\{.*?\});", re.S)


def _num(value):
    try:
        x = float(value)
        return round(x, 5) if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _date_of(ts):
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).date().isoformat()
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def _fetch_page(slug):
    url = PAGE_URL.format(slug=slug)
    r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    return r.text


def parse_page(html, key):
    """解析单个品种页，返回 (日线记录列表, 实时快照)。"""
    m = _HIST_RE.search(html or "")
    if not m:
        raise ValueError("FD_DATA 未找到")
    data = json.loads(m.group(1))
    hist = data.get("hist") or []
    today = datetime.now(timezone.utc).date().isoformat()
    src_label, url = PRODUCTS[key][1], PAGE_URL.format(slug=PRODUCTS[key][0])
    records = []
    for point in hist:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        day = _date_of(point[0])
        value = _num(point[1])
        if day is None or value is None:
            continue
        if day >= today:  # 排除当日盘中，防前视
            continue
        records.append({
            "date": day, "asof": day, "value": value,
            "status": "ok", "completed": True,
            "source": src_label, "url": url,
            "close_basis": ("comexlive.org 日线收盘（COMEX 期货口径）；"
                            "日界按站点 04:00 EST，非纽约17点、非现货收盘"),
        })
    records = records[-MAX_POINTS:]

    realtime = None
    fm = _FEED_RE.search(html or "")
    if fm:
        try:
            feed = json.loads(fm.group(1))
            realtime = {
                "symbol": feed.get("symbol"), "name": feed.get("name"),
                "price": _num(feed.get("last")), "prev_close": _num(feed.get("close")),
                "change_pct": _num(feed.get("c_percent")), "status": feed.get("status"),
                "asof": feed.get("c_datetime"), "timezone": feed.get("timezone"),
                "source": "comexlive.org 实时行情快照（COMEX 期货）", "url": url,
            }
        except (ValueError, TypeError):
            realtime = None
    return records, realtime


def fetch_comexlive(force=False):
    """抓取三品种页；force=True 时重抓（供后台刷新调用）。"""
    def run():
        out = {
            "status": "ok", "source": "comexlive.org", "url": BASE_URL,
            "tier": "P-专业行情", "records": {}, "realtime": {},
            "note": ("COMEX/NYMEX 期货动态历史（9 品种），替代 Investing 禁用接口曾提供的期货日线；"
                     "期金/WTI期/Brent期进六天表，银/铜/铂/钯/天然气/汽油作补充覆盖；"
                     "期货口径不冒充现货金 XAU/USD 或即期美元指数；hist 为已完成日线收盘，刷新重抓随交易日滚动"),
        }

        def one(item):
            key, (slug, _) = item
            return key, parse_page(_fetch_page(slug), key)

        with ThreadPoolExecutor(max_workers=3) as ex:
            futures = [ex.submit(one, item) for item in PRODUCTS.items()]
            for future in futures:
                key, (records, realtime) = future.result()
                out["records"][key] = records
                if realtime:
                    out["realtime"][key] = realtime
        if not any(out["records"].values()):
            raise ValueError("comexlive 未取得任何日线记录")
        dates = [r["date"] for rs in out["records"].values() for r in rs]
        out["asof"] = max(dates) if dates else None
        out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        return out

    return sources.cached("comexlive", 21600, run, force=force)
