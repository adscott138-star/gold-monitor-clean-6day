# -*- coding: utf-8 -*-
"""TradingView 市场概览页（/markets/）官方板块焦点品种目录源。

与 scanner.tradingview.com 的分工：
  * scanner 提供实时报价/技术指标（已在 sources.fetch_tradingview 采集）；
  * 本模块只采集 /markets/ 页面内嵌的官方「各板块焦点品种目录」，
    即 TradingView 自己定义每个资产类别的代表品种（proName/title/url），
    用于覆盖结构披露与本系统品种映射的口径交叉核对。

口径纪律：
  * 这是「品种分类目录」，不是行情报价源；没有价格、不进入评分或预警。
  * 页面内嵌 JSON 位于独立 <script> 的 mainMenuCategories.watchlists，
    按节点 url 派生板块 key；失败返回 failed 并保留缓存，不写脏值。
  * 每次 force 重抓，随 TradingView 官方页面调整而变化；不硬编码品种。
"""
import json
import re
from datetime import datetime, timezone

import requests

import sources

UA = sources.UA
PAGE_URL = "https://www.tradingview.com/markets/"

# 板块 key -> 中文名（仅用于前端展示；未列出的 key 保留原 key）
SECTOR_CN = {
    "usa": "美国", "indices": "全球指数", "stocks-usa": "美股",
    "stocks": "股票", "cryptocurrencies": "加密货币", "bitcoin": "比特币相关",
    "futures": "期货", "commodities": "商品", "currencies": "外汇",
    "forex": "外汇", "bonds": "债券", "etfs": "ETF",
    "world-economy": "世界经济", "countries": "各国指数",
}

# 与本系统品种映射做交叉核对的锚点（proName -> 本系统键）
CROSSCHECK_ANCHORS = {
    "COMEX:GC1!": "gold_fut", "TVC:DXY": "dxy", "TVC:US10Y": "us10y",
    "NYMEX:CL1!": "wti", "BINANCE:BTCUSDT": "btc", "SP:SPX": "sp500",
}


def _sector_key(url):
    return (url or "").rstrip("/").split("/")[-1] or "unknown"


def parse_markets_page(html):
    """解析 /markets/ 页，返回按板块聚合的焦点品种目录。"""
    data = None
    for m in re.finditer(r"<script[^>]*>(.*?)</script>", html or "", re.S):
        txt = m.group(1).strip()
        if "watchlists" in txt and "proName" in txt and txt.startswith("{"):
            try:
                data = json.loads(txt)
                break
            except (ValueError, TypeError):
                continue
    if not isinstance(data, dict) or "mainMenuCategories" not in data:
        raise ValueError("markets 页内嵌 mainMenuCategories 未找到")

    nodes = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("watchlists"), list) and str(o.get("url", "")).startswith("/markets/"):
                nodes.append((o["url"], o["watchlists"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data.get("mainMenuCategories"))
    if not nodes:
        raise ValueError("markets 页未找到任何 watchlists 板块节点")

    sectors = {}
    seen_urls = set()
    for url, watches in nodes:
        if url in seen_urls:
            continue
        seen_urls.add(url)
        key = _sector_key(url)
        symbols = []
        seen_pro = set()
        for w in watches:
            pro = w.get("proName")
            if not pro or pro in seen_pro:
                continue
            seen_pro.add(pro)
            symbols.append({
                "title": w.get("title"), "proName": pro,
                "url": ("https://www.tradingview.com" + w["url"]) if str(w.get("url", "")).startswith("/") else w.get("url"),
                "name_analytic": w.get("name_analytic"),
            })
        if symbols:
            sectors[key] = {
                "sector": key,
                "sector_cn": SECTOR_CN.get(key, key),
                "url": "https://www.tradingview.com" + url,
                "count": len(symbols),
                "symbols": symbols,
            }

    if not sectors:
        raise ValueError("markets 页板块节点均无有效品种")

    all_symbols = [s["proName"] for sec in sectors.values() for s in sec["symbols"]]
    anchors = {pro: syskey for pro, syskey in CROSSCHECK_ANCHORS.items() if pro in all_symbols}
    return {
        "status": "ok",
        "source": "TradingView 市场概览 (www.tradingview.com/markets/)",
        "url": PAGE_URL,
        "tier": "P-专业行情",
        "sector_count": len(sectors),
        "symbol_count": len(all_symbols),
        "sectors": sectors,
        "crosscheck": anchors,
        "note": ("TradingView 官方各资产板块焦点品种目录（品种分类，非报价）；"
                 "报价/技术仍由 TradingView Scanner 采集，本源不进入评分或预警，仅作覆盖结构披露与映射口径交叉核对"),
        "asof": datetime.now(timezone.utc).date().isoformat(),
    }


def fetch_tradingview_markets(force=False):
    """抓取 /markets/ 官方板块目录；force=True 时重抓（供后台刷新调用）。"""
    def run():
        r = requests.get(PAGE_URL, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        return parse_markets_page(r.text)

    return sources.cached("tradingview_markets", 86400, run, force=force)
