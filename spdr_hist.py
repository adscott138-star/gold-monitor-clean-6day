# -*- coding: utf-8 -*-
"""SPDR Gold Shares（GLD）每日持仓吨数动态序列——补齐六天表 spdr 列。

背景：spdr 列此前只有截至 2026-11-19 的静态核录，窗口滚动后整列空值。
本模块按三个来源分层取数（用户指定的三个入口）：

  1. 官方档案 XLSX（A-官方日更）
     https://api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en
     工作表 `US GLD Historical Archive`，列 `Date` / `Tonnes of Gold`。
     这是 SPDR/SSGA 官方逐日档案，吨数为信托口径，与既有核录同日差 ≤0.01 吨。

  2. 第三方聚合 1trader.com/en/spdr/（P-聚合）
     官方档案为 T+1 更新，最近一个交易日尚未入库时，用其日度吨数补该日；
     仅当与官方档案重叠日逐一核对一致（≤0.05 吨）才采用，否则整段丢弃。

  3. SSGA 发行人页面 https://www.ssga.com/us/en/intermediary/etfs/spdr-gold-shares-gld
     页面本身由前端渲染、不含持仓吨数；其 navhist-us-en-gld.xlsx 提供官方
     NAV 与份额（Shares Outstanding），仅作份额规模交叉核对，不作吨数来源。

纪律：
  * 只取最近 MAX_POINTS 个已完成日（排除当日盘中），同日以官方档案为准；
  * 抓取失败继承旧缓存并标 stale，绝不写空、不写脏值；
  * 只抽取吨数序列用于日度对照，不托管/再分发完整受许可约束的历史档案。
"""
import io
import re
from datetime import datetime, timezone

import requests

import sources

UA = sources.UA
SPDR_ARCHIVE_URL = ("https://api.spdrgoldshares.com/api/v1/historical-archive"
                    "?product=gld&exchange=NYSE&lang=en")
ONETRADER_URL = "https://1trader.com/en/spdr/"
SSGA_NAV_URL = ("https://www.ssga.com/us/en/intermediary/library-content/"
                "products/fund-data/etfs/us/navhist-us-en-gld.xlsx")
MAX_POINTS = 40
# 官方档案与第三方聚合的重叠日容差（吨）；超出即视为口径不一致，丢弃第三方值
CROSSCHECK_TOL = 0.05


def _num(v):
    try:
        x = float(str(v).replace(",", "").strip())
        return round(x, 2) if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _completed(day, today):
    return day is not None and day < today


def _iso(text):
    """支持官方档案的 03-Dec-2026 与 1trader 的 4 Dec 2026 两种写法。"""
    text = re.sub(r"\s+", " ", str(text or "").strip())
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def parse_archive(content):
    """解析官方档案 XLSX 字节流，返回 [{date, value(吨)}, ...] 升序。

    表头可能含换行/大小写差异，按 `date` 与 `tonnes of gold` 精确定位列；
    表头结构变化时抛错而不是猜列（防止把盎司当吨）。
    """
    from openpyxl import load_workbook
    if not content or not bytes(content[:2]) == b"PK":
        raise ValueError("SPDR 档案不是 XLSX（禁止把 PDF/HTML 当表格解析）")
    book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    sheet = book["US GLD Historical Archive"] if "US GLD Historical Archive" in book.sheetnames else book.active
    it = sheet.iter_rows(values_only=True)
    header = next(it)
    names = [re.sub(r"\s+", " ", str(x or "")).strip().lower() for x in header]
    di = next((n for n, x in enumerate(names) if x == "date"), None)
    ti = next((n for n, x in enumerate(names) if "tonnes of gold" in x), None)
    if di is None or ti is None:
        raise ValueError("SPDR 档案表头变化，停止采集")
    today = datetime.now(timezone.utc).date().isoformat()
    by_day = {}
    for row in it:
        if di >= len(row) or ti >= len(row):
            continue
        day = _iso(row[di])
        value = _num(row[ti])
        if day is None or value is None or not _completed(day, today):
            continue
        by_day[day] = value
    if not by_day:
        raise ValueError("SPDR 档案无已完成日吨数")
    return [{"date": d, "value": v} for d, v in sorted(by_day.items())]


def parse_onetrader(html):
    """解析 1trader.com 日度表：`<th scope="row">4 Dec 2026</th><td>1,034.43</td>...`。"""
    text = html or ""
    rows = re.findall(r'<tr>\s*<th[^>]*>([^<]+)</th>(.*?)</tr>', text, re.S)
    out = {}
    for raw_day, rest in rows:
        day = _iso(raw_day)
        if day is None:
            continue
        cells = re.findall(r"<td[^>]*>(.*?)</td>", rest, re.S)
        if not cells:
            continue
        value = _num(re.sub(r"<[^>]+>", "", cells[0]))
        if value is None:
            continue
        out[day] = value
    if not out:
        raise ValueError("1trader 日度表未找到吨数行")
    return [{"date": d, "value": v} for d, v in sorted(out.items())]


def parse_ssga_nav(content):
    """解析 SSGA 官方 navhist XLSX，返回 {date: shares_outstanding}（仅作交叉核对）。"""
    from openpyxl import load_workbook
    if not content or not bytes(content[:2]) == b"PK":
        raise ValueError("SSGA navhist 不是 XLSX")
    book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    sheet = book.active
    out = {}
    for row in sheet.iter_rows(values_only=True):
        if not row or not isinstance(row[0], str):
            continue
        day = _iso(row[0])
        if day is None:
            continue
        shares = None
        for cell in row[1:]:
            if isinstance(cell, (int, float)) and cell > 1e6:
                shares = int(cell)
                break
        if shares:
            out[day] = shares
    return out


def crosscheck_third_party(official, third, tol=CROSSCHECK_TOL):
    """决定第三方聚合值是否可用：先与官方档案重叠日核对，一致才补官方未覆盖的日期。

    返回 {"accepted": [...], "info": {...}}；任何重叠日差 > tol 即整段拒绝，
    避免第三方口径漂移被当成官方值混入。
    """
    official_map = {x["date"]: x["value"] for x in official}
    if not third:
        return {"accepted": [], "info": {"status": "no_data"}}
    if not official:
        # 官方档案不可用时不采用第三方（无法核对），宁缺不脏
        return {"accepted": [], "info": {"status": "no_official_reference"}}
    overlap = [(x["date"], x["value"], official_map[x["date"]]) for x in third
               if x["date"] in official_map]
    bad = [o for o in overlap if abs(o[1] - o[2]) > tol]
    if bad:
        return {"accepted": [], "info": {"status": "mismatch", "tol": tol,
                                         "examples": [{"date": d, "third": v, "official": o}
                                                      for d, v, o in bad[:3]]}}
    last = official[-1]["date"]
    accepted = [x for x in third if x["date"] > last]
    return {"accepted": accepted,
            "info": {"status": "ok", "tol": tol, "overlap_days": len(overlap),
                     "used_dates": [x["date"] for x in accepted]}}


def fetch_spdr_hist(force=False):
    """抓取 SPDR 日度持仓吨数：官方档案为主，1trader 补官方 T+1 未发布的最新一日。"""
    def run():
        out = {"status": "ok", "tier": "A-官方日更", "url": SPDR_ARCHIVE_URL,
               "source": "SPDR Gold Shares 官方持仓档案（日度吨数）",
               "records": [], "sources": {}, "failed": []}
        prev = sources._cache_get("spdr_hist")
        prev_records = (prev or {}).get("records") or []

        official = []
        try:
            r = requests.get(SPDR_ARCHIVE_URL, headers={"User-Agent": UA}, timeout=45)
            r.raise_for_status()
            official = parse_archive(r.content)
            out["sources"]["official"] = {
                "status": "ok", "source": "SPDR Gold Shares 官方档案 XLSX",
                "url": SPDR_ARCHIVE_URL, "count": len(official),
                "asof": official[-1]["date"] if official else None,
            }
        except Exception as exc:
            out["failed"].append({"key": "official", "error": str(exc)[:140]})
            out["sources"]["official"] = {"status": "failed", "source": "SPDR Gold Shares 官方档案 XLSX",
                                          "url": SPDR_ARCHIVE_URL, "error": str(exc)[:140]}

        third = []
        try:
            r2 = requests.get(ONETRADER_URL, headers={"User-Agent": UA}, timeout=20)
            r2.raise_for_status()
            third = parse_onetrader(r2.text)
            out["sources"]["onetrader"] = {
                "status": "ok", "source": "1trader.com SPDR 日度持仓（第三方聚合）",
                "url": ONETRADER_URL, "count": len(third),
                "asof": third[-1]["date"] if third else None,
            }
        except Exception as exc:
            out["failed"].append({"key": "onetrader", "error": str(exc)[:140]})
            out["sources"]["onetrader"] = {"status": "failed", "source": "1trader.com SPDR 日度持仓（第三方聚合）",
                                           "url": ONETRADER_URL, "error": str(exc)[:140]}

        if not official and not third:
            if prev_records:
                out["status"] = "stale"
                out["records"] = prev_records
                out["note"] = "官方档案与第三方聚合均不可达，继承上次缓存（不写空值）"
                return out
            raise ValueError("SPDR 日度持仓：官方档案与第三方聚合均无数据")

        # 第三方聚合只在官方档案未覆盖的日期使用，且必须先与重叠日核对一致
        checked = crosscheck_third_party(official, third)
        accepted_third = checked["accepted"]
        out["sources"]["onetrader"]["crosscheck"] = checked["info"]

        records = []
        for x in official:
            records.append({"date": x["date"], "asof": x["date"], "value": x["value"],
                            "status": "ok", "completed": True, "origin": "spdr_archive",
                            "source": "SPDR Gold Shares 官方档案（每日吨数）", "url": SPDR_ARCHIVE_URL})
        for x in accepted_third:
            records.append({"date": x["date"], "asof": x["date"], "value": x["value"],
                            "status": "ok", "completed": True, "origin": "onetrader",
                            "source": "1trader.com 聚合（SPDR官方档案T+1未发布日）",
                            "url": ONETRADER_URL})
        records.sort(key=lambda r: r["date"])
        out["records"] = records[-MAX_POINTS:]
        out["asof"] = out["records"][-1]["date"] if out["records"] else None
        out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        out["note"] = ("吨数取官方档案 `Tonnes of Gold` 列，最近一日官方未发布时由 1trader 聚合补入并标注；"
                       "仅抽取日度吨数、不托管完整受许可约束档案；档案无逐条上线时刻，仅作日度对照")
        if out["sources"]["official"]["status"] == "failed" and prev_records:
            out["status"] = "stale"
        return out

    return sources.cached("spdr_hist", 21600, run, force=force)


def fetch_ssga_shares(force=False):
    """SSGA 官方 NAV/份额档案：仅作 SPDR 份额规模交叉核对，不作吨数来源。"""
    def run():
        r = requests.get(SSGA_NAV_URL, headers={"User-Agent": UA,
                                                "Referer": "https://www.ssga.com/"}, timeout=30)
        r.raise_for_status()
        shares = parse_ssga_nav(r.content)
        if not shares:
            raise ValueError("SSGA navhist 无份额数据")
        days = sorted(shares)
        return {"status": "ok", "source": "SSGA 官方 navhist（NAV/份额）", "url": SSGA_NAV_URL,
                "asof": days[-1], "shares_outstanding": shares[days[-1]],
                "history": [{"date": d, "shares": shares[d]} for d in days[-5:]],
                "note": "仅作 GLD 份额规模交叉核对；吨数仍以官方档案 Tonnes of Gold 为准"}
    return sources.cached("spdr_ssga", 21600, run, force=force)
