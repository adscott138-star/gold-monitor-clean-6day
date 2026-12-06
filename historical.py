# -*- coding: utf-8 -*-
"""Daily history, never snapshots or intraday quotes.

Public API:
  fetch_history(force=False): cache-only by default; force=True is for a worker.
  build_compare(raw, now=None): pure, network/file-write-free projection of
    raw.history.records and optional raw.usty.history into six completed days.

Investing was directly tested on 2026-11-18: all three pages returned HTTP 403.
No actual Investing JSON field mapping has therefore been verified. The parser
accepts a page's explicitly labelled Date/Price (or Close) table, or JSON with
an explicit columns/header descriptor. Undocumented field names, epoch units,
localized ambiguous dates and anti-bot challenge pages are NOT guessed.

The calendar is NOT a US bond/business-day calendar. Without a downloaded gold
calendar or verified CME closures, six weekday candidates are shown as such;
missing dates never imply a gold holiday. Verified calendar input is documented
in _calendar_dates. Treasury's Veterans Day closure does not remove a column.
"""
import csv
from pathlib import Path
import io
import json
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

NY = ZoneInfo("America/New_York")
BEIJING = ZoneInfo("Asia/Shanghai")
UTC = timezone.utc
SCHEMA = "gold_daily_history_v1"
TTL = 3600
URLS = {
    "gold": "https://www.investing.com/currencies/xau-usd-historical-data",
    "dxy": "https://www.investing.com/indices/usdollar-historical-data",
    "comex": "https://www.investing.com/commodities/gold-historical-data",
}
UST_TEMPLATE = ("https://home.treasury.gov/resource-center/data-chart-center/"
                "interest-rates/daily-treasury-rates.csv/{year}/all"
                "?type={kind}&field_tdr_date_value={year}&page&_format=csv")
CME_URL = "https://www.cmegroup.com/tools-information/holiday-calendar.html"
CFTC_URL = "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm"
SPDR_URL = "https://www.spdrgoldshares.com/usa/gld/"
BASIS = {
    "gold": "Investing XAU/USD 同日期历史 Price/Close；供应商日界/收盘时刻未核验，非承诺纽约17点价格",
    "comex": "Investing Gold Futures 同日期历史 Price/Close；合约/换月及结算口径以源页为准，非纽约17点同步报价",
    "dxy": "Investing US Dollar Index Futures(DX·ICE)期货连续同日期收盘；非ICE官方即期DXY基准；期货口径，日界未核验；滚动窗口新日期由东财100.UDI即期补齐，东财断连时由 TradingView TVC:DXY 即期指数兜底（同为即期口径、非ICE结算、非期货），再退至 Trading Economics DXY:CUR（同日与东财差≤0.11%）",
    "wgc_gold": "WGC 官方日度 LBMA PM 定盘价（15:00伦敦）；官方基准价，非纽约17点收盘、非现货连续报价，与现货/期货分列",
    "wti_fut": "Investing WTI Crude Oil Futures(CL·CME)期货连续同日期收盘；期货口径，与EIA现货分列，日界未核验；滚动窗口新日期由 Trading Economics CL1:COM 期货日线补齐（同日与核录差≤0.31%）",
    "brent_fut": "Investing Brent Oil Futures(LCO·ICE)期货连续同日期收盘；期货口径，与EIA现货分列，日界未核验；滚动窗口新日期由 Trading Economics CO1:COM 期货日线补齐（同日与核录完全一致）",
    "wti": "EIA官方Cushing WTI现货FOB日度XLSX（动态抓取）；未发布日保持缺失，不用期货或盘中报价冒充",
    "us10y": "U.S. Treasury 官方日度名义曲线 10 Yr（约纽约15:30 indicative bid，非黄金17点收盘）；官方 CSV 于 2026-12-06 实测恢复 200（此前整体 404）；官方尚未发布的最新交易日由东财 171.US10Y 兜底、东财断连时再退至 TradingView TVC:US10Y",
    "tips10": "U.S. Treasury 官方日度实际收益率曲线 10 Yr（约纽约15:30 indicative bid）；官方 CSV 于 2026-12-06 实测恢复 200；官方尚未发布的最新交易日由东财 171.UI10Y 兜底（10年期通胀国债实际收益率，同日差≤0.06pp）；TradingView 无此序列，缺则保持缺失",
    "bei10": "同日期名义10Y减实际10Y；不能混合不同日期；输入可来自 Treasury 官方曲线、东财券商同日收盘或核录",
    "us02y": "U.S. Treasury 官方日度名义曲线 2 Yr（约纽约15:30 indicative bid）；官方 CSV 于 2026-12-06 实测恢复 200；官方尚未发布的最新交易日由东财 171.US2Y 兜底、东财断连时再退至 TradingView TVC:US02Y",
    "us30y": "U.S. Treasury 官方日度名义曲线 30 Yr（约纽约15:30 indicative bid）；官方 CSV 于 2026-12-06 实测恢复 200；官方尚未发布的最新交易日由东财 171.US30Y 兜底、东财断连时再退至 TradingView TVC:US30Y",
    "cftc_net": "CFTC官方周报净多（Legacy仅期货088691）；按官方发布日历时刻判定该日17点前已发布的最近一期，周度非每日持仓",
    "spdr": "SPDR官方档案逐日吨数（Tonnes of Gold 列，动态抓取；官方T+1未发布的最新一日由1trader聚合补入并标注）；档案无逐条上线时刻，仅作日度持仓对照，不当作严格时点回测；完整历史再分发须权利方许可",
    "brent": "EIA官方Europe Brent现货FOB日度XLSX（动态抓取）；未发布日保持缺失，不用期货或盘中报价冒充",
    "wti_fut_broker": "新浪财经 CL 日线（WTI期货）交叉核对，期货口径、不冒充现货",
    "brent_fut_broker": "新浪财经 OIL 日线（Brent期货）交叉核对，期货口径、不冒充现货",
    "score": "未记录当日模型/输入/评分快照，不事后回算",
}
ROW_DEFS = [
    ("gold", "现货金 XAU/USD", 2, "美元/盎司"),
    ("comex", "COMEX 黄金期货（源页口径）", 2, "美元/盎司"),
    ("wgc_gold", "LBMA 黄金定盘价 PM（WGC 官方日度）", 2, "美元/盎司"),
    ("us02y", "2年期美债收益率（Treasury官方）", 3, "%"),
    ("us10y", "10年期美债收益率（Treasury官方）", 3, "%"),
    ("us30y", "30年期美债收益率（Treasury官方）", 3, "%"),
    ("tips10", "10年期TIPS实际收益率（官方）", 2, "%"),
    ("bei10", "10年期盈亏平衡通胀率", 2, "%"),
    ("dxy", "美元指数 DXY（DX核录/东财/TV）", 2, ""),
    ("spdr", "SPDR GLD 每日持仓（官方档案日度）", 2, "吨"),
    ("cftc_net", "CFTC 净多头（已发布周度值）", 0, "手"),
    ("wti", "WTI 原油现货（EIA 官方日度）", 2, "美元/桶"),
    ("brent", "Brent 原油现货（EIA 官方日度）", 2, "美元/桶"),
    ("wti_fut", "WTI 原油期货（Investing CL）", 2, "美元/桶"),
    ("brent_fut", "Brent 原油期货（Investing LCO）", 2, "美元/桶"),
    ("score", "历史综合评分（未记录，不回算）", 0, "/100"),
]


def _now(now=None):
    if now is None:
        return datetime.now(UTC).astimezone(NY)
    if isinstance(now, str):
        now = datetime.fromisoformat(now.replace("Z", "+00:00"))
    if not isinstance(now, datetime):
        raise TypeError("now must be datetime or ISO datetime")
    # The application's unzoned timestamps are Beijing, never host-local time.
    if now.tzinfo is None:
        now = now.replace(tzinfo=BEIJING)
    return now.astimezone(NY)


def _timestamp(value):
    """A real available_at must contain an explicit timezone, not just a date."""
    if isinstance(value, datetime):
        return value.astimezone(NY) if value.tzinfo else None
    if not isinstance(value, str) or "T" not in value:
        return None
    try:
        x = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return x.astimezone(NY) if x.tzinfo else None
    except ValueError:
        return None


def _date(value):
    """Accepted printed English dates, ISO dates and explicit US numeric dates."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value.strip())
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        text = str(value).strip().replace("\u2212", "-")
        # Commas must be thousands separators, not guessed decimal punctuation.
        if "," in text:
            if not re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", text):
                return None
            text = text.replace(",", "")
        x = float(text)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _header(text):
    return re.sub(r"\s+", " ", str(text).strip()).lower()


def _labelled_records(headers, rows):
    """Use explicit column semantics, never column position or CSS classes."""
    names = [_header(h) for h in headers]
    di = [i for i, n in enumerate(names) if n in ("date", "日期")]
    pi = [i for i, n in enumerate(names) if n in ("price", "close", "收盘", "收盘价")]
    if len(di) != 1 or len(pi) != 1:
        return []
    out = []
    for row in rows:
        if len(row) <= max(di[0], pi[0]):
            continue
        d, value = _date(row[di[0]]), _number(row[pi[0]])
        if d is not None and value is not None:
            item={"date":d.isoformat(),"value":value,"status":"ok","asof":d.isoformat(),"field_label":headers[pi[0]]}
            for field in ("open","high","low"):
                idx=next((n for n,label in enumerate(names) if label==field),None)
                if idx is not None and len(row)>idx: item[field]=_number(row[idx])
            out.append(item)
    return out


def parse_investing(html):
    """Return normalized rows or fail closed. No undocumented NEXT field guesses.

    JSON supported form: {columns:[{key:'...',label:'Date'}, ...],
    data:[{...}, ...]} or {headers:['Date','Price',...], rows:[[...],...]}.
    Descriptors supply field meaning; an arbitrary {timestamp,close} does not.
    Test fixtures verify these generic forms, NOT live Investing availability.
    """
    soup = BeautifulSoup(html, "html.parser")
    found = []
    for table in soup.find_all("table"):
        trs = table.find_all("tr")
        for i, tr in enumerate(trs):
            headers = [x.get_text(" ", strip=True) for x in tr.find_all(["th", "td"])]
            if "date" not in [_header(x) for x in headers] and "日期" not in headers:
                continue
            values = [[x.get_text(" ", strip=True) for x in r.find_all(["td", "th"])]
                      for r in trs[i + 1:]]
            found.extend(_labelled_records(headers, values))
            break
    if not found:
        node = soup.find("script", id="__NEXT_DATA__")
        if node:
            try:
                payload = json.loads(node.get_text())
            except (ValueError, TypeError) as exc:
                raise ValueError("invalid __NEXT_DATA__; no verified history table") from exc

            def walk(obj):
                if isinstance(obj, dict):
                    columns = obj.get("columns")
                    data = obj.get("data")
                    if isinstance(columns, list) and isinstance(data, list) and columns:
                        if all(isinstance(c, dict) and "key" in c and "label" in c for c in columns):
                            headers = [c["label"] for c in columns]
                            rows = [[r.get(c["key"]) for c in columns] for r in data if isinstance(r, dict)]
                            found.extend(_labelled_records(headers, rows))
                    headers, rows = obj.get("headers"), obj.get("rows")
                    if isinstance(headers, list) and isinstance(rows, list):
                        found.extend(_labelled_records(headers, [r for r in rows if isinstance(r, list)]))
                    for child in obj.values():
                        walk(child)
                elif isinstance(obj, list):
                    for child in obj:
                        walk(child)
            walk(payload)
    if not found:
        raise ValueError("no explicitly labelled Date + Price/Close daily history; unsupported/blocked page, no field/date guessing")
    return _dedupe(found)


def _dedupe(records):
    by_date = {}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        d = _date(rec.get("date"))
        if d is None:
            continue
        key = d.isoformat()
        normalized = dict(rec, date=key)
        if key in by_date and by_date[key] != normalized:
            old = by_date[key]
            # Repeated values with different provenance can be retained only if
            # value and availability match. Contradictory data is never picked.
            if old.get("value") != normalized.get("value") or old.get("available_at") != normalized.get("available_at"):
                normalized = dict(normalized, value=None, status="conflict",
                                  reason="同日重复记录数值/发布时间冲突，未择价")
        by_date[key] = normalized
    return [by_date[k] for k in sorted(by_date)]


def parse_treasury_csv(text, column="10 yr"):
    """Treasury 官方日度曲线 CSV：按 column 指定期限列解析（默认 10 Yr）。"""
    if text.lstrip().startswith("<"):
        raise ValueError("Treasury returned HTML, not CSV")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    headers = reader.fieldnames or []
    dcol = next((h for h in headers if _header(h) == "date"), None)
    vcol = next((h for h in headers if _header(h) == _header(column)), None)
    if dcol is None or vcol is None:
        raise ValueError("Treasury CSV missing Date or %s column" % column)
    result = []
    for row in reader:
        d, value = _date(row.get(dcol)), _number(row.get(vcol))
        if d and value is not None:
            result.append({"date": d.isoformat(), "asof": d.isoformat(),
                           "value": value, "status": "ok"})
    if not result:
        raise ValueError("Treasury CSV has no valid daily %s records" % column)
    return _dedupe(result)


def parse_treasury_curves(text, columns):
    """一次解析官方曲线 CSV 的多个期限列：返回 {key: records}。"""
    return {key: parse_treasury_csv(text, col) for key, col in columns.items()}


def _download(url, parser, source, basis):
    fetched_at = datetime.now(UTC).isoformat()
    try:
        # A normal single HTTP request: no challenge bypass, alternate proxy,
        # session-cookie tricks or retries against denied endpoints.
        response = requests.get(url, timeout=25, headers={"User-Agent": "GoldMonitor/1.0 (daily history)"})
        if response.status_code != 200:
            return [], {"status": "failed", "source": source, "url": url,
                        "http_status": response.status_code, "fetched_at": fetched_at,
                        "reason": "HTTP %s；不绕过访问限制、不补造价格" % response.status_code}
        records = parser(response.text)
        if url==URLS["dxy"] and ("USDIDX" in response.text or "Derived" in response.text):
            raise ValueError("默认页为USDIDX衍生产品，不是基准DXY；请单列，不混用")
        for rec in records:
            rec.update(source=source, url=url, close_basis=basis)
        return records, {"status": "ok", "source": source, "url": url,
                         "http_status": 200, "fetched_at": fetched_at,
                         "asof": max(r["date"] for r in records), "count": len(records),
                         "reason": "日度历史已下载；fetched_at不是历史available_at"}
    except Exception as exc:
        return [], {"status": "failed", "source": source, "url": url,
                    "fetched_at": fetched_at, "reason": str(exc)[:240]}


TREASURY_COLUMNS = {
    "daily_treasury_yield_curve": {"us02y": "2 yr", "us10y": "10 yr", "us30y": "30 yr"},
    "daily_treasury_real_yield_curve": {"tips10": "10 yr"},
}


def _fetch_treasury_curves(years):
    """U.S. Treasury 官方日度曲线：名义 CSV 一次下载投影 2Y/10Y/30Y，实际 CSV 投影 TIPS 10Y。

    2026-12-06 实测两个 CSV 端点均恢复 HTTP 200（此前整体 404，才改由东财券商日线兜底）。
    同一 URL 只请求一次、按期限列分别投影，避免 3 个期限重复打官方站。
    失败按 key 记录 attempts，不写空值；后续动态源（东财/新浪/TradingView）仍可补最新日。
    """
    records, sources = {}, {}
    for kind, cols in TREASURY_COLUMNS.items():
        for year in sorted(years):
            url = UST_TEMPLATE.format(year=year, kind=kind)
            fetched_at = datetime.now(UTC).isoformat()
            source = ("U.S. Treasury 官方日度名义收益率曲线" if kind == "daily_treasury_yield_curve"
                      else "U.S. Treasury 官方日度实际收益率曲线")
            try:
                response = requests.get(url, timeout=25,
                                        headers={"User-Agent": "GoldMonitor/1.0 (daily history)"})
                if response.status_code != 200:
                    raise ValueError("HTTP %s" % response.status_code)
                parsed = parse_treasury_curves(response.text, cols)
            except Exception as exc:
                for key in cols:
                    sources.setdefault(key, {"attempts": []})["attempts"].append(
                        {"status": "failed", "source": source, "url": url, "fetched_at": fetched_at,
                         "reason": str(exc)[:240]})
                continue
            for key, recs in parsed.items():
                for rec in recs:
                    rec.update(source=source, url=url, close_basis=BASIS[key])
                records.setdefault(key, []).extend(recs)
                sources.setdefault(key, {"attempts": []})["attempts"].append(
                    {"status": "ok", "source": source, "url": url, "http_status": 200,
                     "fetched_at": fetched_at, "asof": max(r["date"] for r in recs),
                     "count": len(recs), "reason": "官方日度曲线已下载；fetched_at不是历史available_at"})
    return records, sources


def _empty_history():
    return {"schema": SCHEMA, "status": "missing", "records": {}, "sources": {},
            "calendar": {"status": "missing", "reason": "尚无已下载黄金日历或已核验CME休市规则"},
            "reason": "daily_history缓存尚未建立；请求不联网，等待后台force=True刷新"}


def _merge_verified_evidence(history):
    """并入人工已核录的日度证据（源页/XLSX/官方周报），不伪装成自动抓取成功。

    幂等：按 (date) 去重，重复调用不会叠加记录；请求路径与 force 刷新均可调用。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    evidence_path = Path(__file__).parent / "data" / "verified_daily.json"
    if evidence_path.exists():
        evidence = json.loads(evidence_path.read_text())
        if evidence.get("schema") == "verified_daily_evidence_v1":
            for key, recs in evidence.get("records", {}).items():
                src = evidence.get("sources", {}).get(key, {})
                if src.get("verification_status") != "verified":
                    continue
                accepted = [r for r in recs if r.get("verification_status") == "verified"]
                history["records"].setdefault(key, [])
                existing = {r["date"] for r in history["records"][key] if r.get("status") == "ok"}
                history["records"][key].extend(r for r in accepted if r["date"] not in existing)
                history["records"][key] = _dedupe(history["records"][key])
                prior = history["sources"].get(key, {})
                history["sources"][key] = dict(src, status="manual_verified",
                                               auto_status=prior.get("status"))
    return history


def _merge_spdr_hist(history):
    """并入 SPDR GLD 官方每日持仓吨数（官方档案 XLSX + 1trader 补 T+1 未发布日）。

    与现货金/期货合并同规则：只补核录覆盖不到的新日期，同日保留核录值
    （核录与官方档案同日差 ≤0.01 吨，保留核录避免 _dedupe 判冲突）；失败不写脏值。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    try:
        import spdr_hist
        data = spdr_hist.fetch_spdr_hist(force=False)
    except Exception as exc:
        history["sources"]["spdr_hist"] = {"status": "failed", "reason": str(exc)[:160]}
        return history
    if data.get("status") not in ("ok", "stale"):
        history["sources"]["spdr_hist"] = {"status": data.get("status", "failed"),
                                           "reason": str(data.get("error", ""))[:160]}
        return history
    existing = history["records"].setdefault("spdr", [])
    covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
    max_date = max(covered) if covered else None
    before = len(existing)
    added = []
    for rec in (data.get("records") or []):
        day = _date(rec.get("date"))
        if day is None or day in covered or rec.get("value") is None:
            continue
        if max_date is not None and day <= max_date:
            continue  # 核录已覆盖的日期区间不混用动态源
        existing.append(rec)
        covered.add(day)
        added.append(day.isoformat())
    history["sources"]["spdr_hist"] = {
        "status": data.get("status"), "asof": data.get("asof"),
        "captured_at": data.get("captured_at"), "url": data.get("url"),
        "note": data.get("note"), "added": added,
        "detail": data.get("sources"), "failed": data.get("failed"),
    }
    return history


def _merge_comexlive(history):
    """并入 comexlive.org 动态期货历史（COMEX 期金/WTI期/Brent期）。

    只补充核录证据覆盖不到的新日期：同一日期若已有核录值则保留核录，
    避免两个供应商的同日收盘价被 _dedupe 判为冲突。失败保留原历史、不写脏值。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    try:
        import comexlive
        # 后台刷新时 official_extra.refresh_all() 已先以 force=True 重抓本源并写入缓存，
        # 此处读缓存即可；独立调用且缓存为空时 force=False 也会触发一次抓取。
        data = comexlive.fetch_comexlive(force=False)
    except Exception as exc:
        history["sources"]["comexlive"] = {"status": "failed", "reason": str(exc)[:160]}
        return history
    if data.get("status") != "ok":
        history["sources"]["comexlive"] = {"status": data.get("status", "failed"),
                                            "reason": str(data.get("error", ""))[:160]}
        return history
    added = {}
    for key, recs in (data.get("records") or {}).items():
        if key not in BASIS:
            continue
        existing = history["records"].setdefault(key, [])
        covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
        max_date = max(covered) if covered else None
        before = len(existing)
        for rec in recs:
            day = _date(rec.get("date"))
            if day is None or day in covered:
                continue
            if max_date is not None and day <= max_date:
                continue  # 核录已覆盖的日期区间不混用动态源
            if rec.get("value") is None:
                continue
            existing.append(rec)
            covered.add(day)
        added[key] = len(existing) - before
    history["sources"]["comexlive"] = {
        "status": "ok", "asof": data.get("asof"), "captured_at": data.get("captured_at"),
        "url": data.get("url"), "note": data.get("note"), "added": added,
    }
    return history


def _merge_spot_history(history):
    """并入现货金 XAU/USD（新浪）与美元指数 DXY（东财）动态日线。

    替代 Investing 禁用接口的 gold/dxy 两列。只补核录未覆盖的新日期：
    同日若已有核录值则保留核录（避免口径/价格冲突），失败保留原历史不写脏值。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    try:
        import spot_history
        data = spot_history.fetch_spot_history(force=False)
    except Exception as exc:
        history["sources"]["spot_history"] = {"status": "failed", "reason": str(exc)[:160]}
        return history
    if data.get("status") != "ok":
        history["sources"]["spot_history"] = {
            "status": data.get("status", "failed"),
            "reason": str(data.get("error", ""))[:160],
        }
        return history
    added = {}
    for key, recs in (data.get("records") or {}).items():
        if key not in BASIS:
            continue
        existing = history["records"].setdefault(key, [])
        covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
        max_date = max(covered) if covered else None
        before = len(existing)
        for rec in recs:
            day = _date(rec.get("date"))
            if day is None or day in covered:
                continue
            if max_date is not None and day <= max_date:
                continue  # 核录已覆盖的日期区间不混用动态源
            if rec.get("value") is None:
                continue
            existing.append(rec)
            covered.add(day)
        added[key] = len(existing) - before
    history["sources"]["spot_history"] = {
        "status": "ok", "asof": data.get("asof"), "captured_at": data.get("captured_at"),
        "url": data.get("url"), "note": data.get("note"), "added": added,
    }
    return history


def _merge_te_hist(history):
    """并入 Trading Economics 的原油期货与美元指数日线（带真实日期、覆盖约 1 年）。

    与 TradingView 的增量兜底不同，本源返回**窗口内完整序列**，合并因此可重放：
    本地缓存被重建后再次合并仍能补齐缺失日，不会因上游缓存写着"本轮无新增"而永久丢数。

    纪律：只写 wti_fut/brent_fut/dxy 三列（期货与即期指数口径），**不写 EIA 现货列**；
    只补本地不存在的日期，且不往核录区间深处插值（只补最后一个已有日之前 10 天内的洞
    与之后的新日期）；同日先核对（期货 ≤0.8%、指数 ≤0.15%），超差不覆盖、记 conflict。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    try:
        import te_hist
        data = te_hist.fetch_te_hist(force=False)
    except Exception as exc:
        history["sources"]["te_hist"] = {"status": "failed", "reason": str(exc)[:160]}
        return history
    if data.get("status") != "ok":
        history["sources"]["te_hist"] = {
            "status": data.get("status", "failed"),
            "reason": str(data.get("reason") or data.get("error") or "")[:200],
            "detail": data.get("sources"),
        }
        return history

    added, same_day, conflicts = {}, {}, {}
    # 白名单：本源只有期货与即期指数口径，任何现货键（wti/brent）一律不写
    allowed = set(getattr(te_hist, "SPECS", None) or {"wti_fut", "brent_fut", "dxy"})
    for key, recs in (data.get("records") or {}).items():
        if key not in BASIS or key not in allowed or not recs:
            continue
        existing = history["records"].setdefault(key, [])
        covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
        max_day = max(covered) if covered else None
        cutoff = (max_day - timedelta(days=10)) if max_day else None
        before = len(existing)
        same_day[key] = []
        for rec in recs:
            day = _date(rec.get("date"))
            if day is None or rec.get("value") is None:
                continue
            if day in covered:
                chk = rec.get("same_day_check") or {}
                if chk:
                    same_day[key].append({"date": day.isoformat(), "trading_economics": rec["value"],
                                          "local": chk.get("local"), "diff": chk.get("diff")})
                continue
            if cutoff is not None and day < cutoff:
                continue          # 核录区间深处的历史不由动态源改写
            existing.append(rec)
            covered.add(day)
        added[key] = len(existing) - before
        conflicts[key] = list((data.get("conflicts") or {}).get(key) or [])
        if added[key] > 0:
            prior = history["sources"].get(key) or {}
            if prior.get("status") == "failed":
                history["sources"][key] = dict(
                    prior, status="ok", upstream_status="failed",
                    trading_economics_backfill=added[key],
                    reason=("上游源失败；新日期由 Trading Economics 日线补齐，"
                            "原始失败保留在 upstream_status"))
    history["sources"]["te_hist"] = {
        "status": "ok", "asof": data.get("asof"), "captured_at": data.get("captured_at"),
        "url": data.get("url"), "note": data.get("note"), "window": data.get("window"),
        "added": added, "same_day": same_day, "conflicts": conflicts,
        "not_covered": data.get("not_covered"), "detail": data.get("sources"),
    }
    return history


def _merge_tv_hist(history):
    """并入 TradingView Scanner 最近 3 个交易日的美元指数/美债收益率兜底收盘。

    东财 push2his 间歇 RemoteDisconnected 会让 dxy/us30y 的最新 1~2 天长期缺失。
    TradingView 公开 scan 接口只能给最近 3 根日线 bar（close[0..2]），故本源
    只能补"最近两三天"这一档缺口，更早的洞不猜。

    纪律：日期由 tv_hist 用 TVC:GOLD 与本地 gold 已完成日锚定（锚定失败整批拒绝）；
    只补本地不存在的日期，同日先核对口径（收益率 ≤0.02pp、指数 ≤0.15%）；
    不覆盖核录/东财值，不写脏值，失败保留原历史。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    try:
        import tv_hist
        data = tv_hist.fetch_tv_hist(force=False)
    except Exception as exc:
        history["sources"]["tv_hist"] = {"status": "failed", "reason": str(exc)[:160]}
        return history
    if data.get("status") != "ok":
        history["sources"]["tv_hist"] = {
            "status": data.get("status", "failed"),
            "reason": str(data.get("reason") or data.get("error") or "")[:200],
            "anchor": data.get("anchor"),
        }
        return history
    added = {}
    for key, recs in (data.get("records") or {}).items():
        if key not in BASIS:
            continue
        existing = history["records"].setdefault(key, [])
        covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
        before = len(existing)
        for rec in recs:
            day = _date(rec.get("date"))
            if day is None or day in covered or rec.get("value") is None:
                continue
            existing.append(rec)
            covered.add(day)
        added[key] = len(existing) - before
        # 上游（东财/核录）若处于 failed，_daily_cell 会连带拒绝新记录，
        # 故补入成功时把 status 抬为 ok，原始失败保留在 upstream_status。
        if added[key] > 0:
            prior = history["sources"].get(key) or {}
            if prior.get("status") == "failed":
                history["sources"][key] = dict(
                    prior, status="ok", upstream_status="failed",
                    tradingview_backfill=added[key],
                    reason="上游源失败；新日期由 TradingView Scanner 最近3根日线补齐，原始失败保留在 upstream_status")
    history["sources"]["tv_hist"] = {
        "status": "ok", "asof": data.get("asof"), "captured_at": data.get("captured_at"),
        "url": data.get("url"), "note": data.get("note"), "added": added,
        "anchor": data.get("anchor"), "detail": data.get("sources"),
        "conflicts": data.get("conflicts"), "not_covered": data.get("not_covered"),
    }
    return history


def _merge_broker_hist(history):
    """并入券商平台日线：美债收益率（东财171）+ 原油期货（新浪CL/OIL，仅交叉核对）。

    Treasury 官方 CSV 整体 404 后，us10y/tips10 在窗口滚动后大面积失败。
    本源只补核录未覆盖的新日期：同日若已有核录值则保留核录，避免口径冲突。
    us02y/us30y 为新增行，取东财券商日线。期货列 wti_fut/brent_fut 已有
    comexlive 覆盖，本源不覆盖同日，仅在 sources 中记录交叉核对状态。
    失败保留原历史、不写脏值。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    try:
        import broker_hist
        data = broker_hist.fetch_broker_hist(force=False)
    except Exception as exc:
        history["sources"]["broker_hist"] = {"status": "failed", "reason": str(exc)[:160]}
        return history
    if data.get("status") != "ok":
        history["sources"]["broker_hist"] = {
            "status": data.get("status", "failed"),
            "reason": str(data.get("error", ""))[:160],
        }
        return history
    added = {}
    for key, recs in (data.get("records") or {}).items():
        if key not in BASIS:
            continue
        existing = history["records"].setdefault(key, [])
        covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
        before = len(existing)
        for rec in recs:
            day = _date(rec.get("date"))
            if day is None or day in covered or rec.get("value") is None:
                continue
            existing.append(rec)
            covered.add(day)
        added[key] = len(existing) - before
        # 若本源成功补入记录，且原 sources[key] 因 Treasury 404 处于 failed，
        # 必须改为 ok，否则 _daily_cell 的 source_failed 判断会拒绝这些新记录。
        if added[key] > 0 and key in ("us10y", "tips10"):
            prior = history["sources"].get(key, {})
            if prior.get("status") == "failed":
                history["sources"][key] = dict(prior, status="ok",
                    treasury_status="failed",
                    broker_backfill=added[key],
                    reason="Treasury官方CSV已404；新日期由东方财富券商日线补齐，原始失败保留在treasury_status")
    history["sources"]["broker_hist"] = {
        "status": "ok", "asof": data.get("asof"), "captured_at": data.get("captured_at"),
        "url": data.get("url"), "note": data.get("note"), "added": added,
        "failed": data.get("failed"),
    }
    return history


def _merge_eia_spot(history):
    """并入 EIA 官方原油现货日度（WTI + Brent）到六天表 wti/brent 列。

    EIA 现货 XLSX 动态抓取、未发布日保持缺失；只补核录未覆盖的新日期，
    同日若已有核录值则保留核录，不用期货/盘中价冒充现货，不写脏值。
    """
    history = dict(history)
    history["records"] = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    history["sources"] = dict(history.get("sources") or {})
    mapping = {
        "wti": ("eia_wti", "EIA官方Cushing WTI现货FOB日度XLSX（动态抓取）；未发布日保持缺失，不用期货或盘中报价冒充"),
        "brent": ("eia_brent", "EIA官方Europe Brent现货FOB日度XLSX（动态抓取）；未发布日保持缺失，不用期货或盘中报价冒充"),
    }
    import sources as _sources
    added = {}
    states = {}
    for key, (ck, basis) in mapping.items():
        try:
            data = _sources._cache_get(ck) or {}
        except Exception:
            data = {}
        if not isinstance(data, dict) or data.get("status") != "ok":
            states[ck] = {"status": str(data.get("status", "missing"))}
            continue
        existing = history["records"].setdefault(key, [])
        covered = {_date(r.get("date")) for r in existing if _date(r.get("date"))}
        before = len(existing)
        for p in data.get("history", []):
            day, val = _date(p.get("date")), _number(p.get("value"))
            if day is None or val is None or day in covered:
                continue
            day_iso = day.isoformat()
            existing.append({"date": day_iso, "asof": day_iso, "value": val, "status": "ok", "completed": True,
                             "source": data.get("source"), "url": data.get("url"),
                             "close_basis": basis})
            covered.add(day)
        added[key] = len(existing) - before
        states[ck] = {"status": "ok", "asof": data.get("asof"), "url": data.get("url"),
                      "next_release": data.get("next_release")}
    history["sources"].update({"eia_spot": {"status": "ok", "added": added, "states": states,
                                            "note": "EIA官方WTI/Brent现货日度并入对照表；未发布日保持缺失，不冒充期货"}})
    return history


def _fetch_remote():
    current = _now()
    years = {current.year, (current.date() - timedelta(days=20)).year}
    import source_registry
    jobs = []
    if source_registry.automatic_history_enabled():
        jobs = [(k, url, parse_investing, "Investing.com 历史数据", BASIS[k])
                for k, url in URLS.items()]
    else:
        history_note = "Investing 自动接口已剔除；保留已核录证据，不发起后台请求"
    history = {"schema": SCHEMA, "status": "ok", "records": {}, "sources": {},
               "auto_source_note": history_note if not source_registry.automatic_history_enabled() else None,
               "calendar": {"status": "missing", "url": CME_URL,
                            "reason": "没有已核验CME黄金休市规则；不把美债休市当黄金休市"}}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [(job[0], pool.submit(_download, *job[1:])) for job in jobs]
        for key, future in futures:
            records, state = future.result()
            history["records"].setdefault(key, []).extend(records)
            # Keep year-specific source diagnostics, including partial failures.
            history["sources"].setdefault(key, {"attempts": []})["attempts"].append(state)
    # 官方日度曲线：一次下载投影 4 个键（2Y/10Y/30Y 名义 + 10Y 实际），优先于券商源
    treasury_records, treasury_sources = _fetch_treasury_curves(years)
    for key, recs in treasury_records.items():
        history["records"].setdefault(key, []).extend(recs)
    for key, state in treasury_sources.items():
        entry = history["sources"].setdefault(key, {"attempts": []})
        entry.setdefault("attempts", []).extend(state["attempts"])
    for key, records in history["records"].items():
        history["records"][key] = _dedupe(records)
        attempts = history["sources"][key]["attempts"]
        successes = [s for s in attempts if s["status"] == "ok"]
        state = dict((successes or attempts)[-1])
        state["attempts"] = attempts
        if successes and len(successes) != len(attempts):
            state["reason"] += "；有其他年份下载失败，参见attempts"
        history["sources"][key] = state
    history = _merge_verified_evidence(history)
    history = _merge_spot_history(history)
    history = _merge_spdr_hist(history)
    history = _merge_comexlive(history)
    history = _merge_broker_hist(history)
    history = _merge_tv_hist(history)
    history = _merge_te_hist(history)
    history = _merge_eia_spot(history)
    # A successfully parsed page provides actual dates within its displayed
    # date range, not an invented exchange-wide holiday calendar.
    gold = [r["date"] for r in history["records"].get("gold", []) if r.get("status") == "ok"]
    if gold:
        history["calendar"] = {"status": "verified", "kind": "downloaded_gold_dates",
                               "source": "Investing XAU/USD 已下载日度历史日期", "url": URLS["gold"],
                               "dates": sorted(set(gold)), "coverage_start": min(gold),
                               "coverage_end": max(gold),
                               "reason": "仅源页显示范围内可核验；范围外日历未核验"}
    # 各 merge 追加的记录不保证有序；统一按日期排序，避免 recs[-1] 被当成"最新"时取错
    for key in list(history["records"]):
        history["records"][key] = sorted(history["records"][key],
                                         key=lambda r: str(r.get("date") or ""))
    history.update(build_compare({"history": history}, now=current))
    # 'ok' means the envelope/diagnostics can be cached, NOT all sources work.
    # Individual failures and quality.complete are the source of truth.
    history["status"] = "ok"
    return history


def fetch_history(force=False):
    """Cache-only on requests; force=True downloads in the background.

    sources.cached is imported ONLY here, avoiding a sources/historical cycle.
    An empty/failed cache never causes a request-path HTTP fetch. Force-refresh
    writes daily_history via the project's cache wrapper (TTL one hour).
    """
    from sources import cached
    result = cached("daily_history", TTL, _fetch_remote if force else _empty_history,
                    force=force, allow_refresh=False)
    # Reproject cached records at request time: yesterday's generated baselines
    # cannot freeze the latest-six window after the next NY 17:00 boundary.
    return dict(result, **build_compare({"history": result}))


def _calendar_dates(history, now):
    """Calendar input:

    history.calendar={status:'verified', kind:'downloaded_gold_dates', dates:
      [ISO,...], coverage_start:ISO, coverage_end:ISO, source:..., url:...}
    Or verified CME rules: {status:'verified', source:'CME ...', url:official,
      verified_at:ISO timestamp, coverage_start:ISO, coverage_end:ISO,
      closed_dates:[ISO,...]} (gold full closures only; early closes still trade).

    Arbitrary holiday arrays, federal holidays, or missing prices aren't rules.
    """
    calendar = history.get("calendar") or {}
    start, end = _date(calendar.get("coverage_start")), _date(calendar.get("coverage_end"))
    downloaded = (calendar.get("status") == "verified" and calendar.get("kind") == "downloaded_gold_dates"
                  and calendar.get("url") == URLS["gold"] and start is not None and end is not None)
    cme = (calendar.get("status") == "verified" and calendar.get("url", "").startswith("https://www.cmegroup.com/")
           and "CME" in calendar.get("source", "") and _timestamp(calendar.get("verified_at")) is not None
           and start is not None and end is not None)
    actual = {_date(x) for x in calendar.get("dates", [])} if downloaded else set()
    actual.discard(None)
    # Presence of an actual valid gold close is evidence of a traded session,
    # including an exceptional explicitly downloaded weekday.
    observed = {_date(r.get("date")) for r in history.get("records", {}).get("gold", [])
                if isinstance(r, dict) and _number(r.get("value")) is not None and r.get("status", "ok") == "ok"}
    observed.discard(None)
    closures = {_date(x) for x in calendar.get("closed_dates", [])} if cme else set()
    day = now.date() if now.timetz().replace(tzinfo=None) >= time(17) else now.date() - timedelta(days=1)
    selected, details = [], {}
    for _ in range(400):
        if len(selected) == 6:
            break
        covered = start is not None and end is not None and start <= day <= end
        if day.weekday() < 5:
            if cme and covered and day in closures:
                pass
            elif downloaded and covered and day not in actual:
                selected.append(day.isoformat())
                details[day.isoformat()]="unverified_candidate"
            else:
                selected.append(day.isoformat())
                verified = (day in observed or (downloaded and covered and day in actual) or (cme and covered))
                details[day.isoformat()] = "verified" if verified else "unverified_candidate"
        day -= timedelta(days=1)
    selected.sort()
    complete = len(selected) == 6 and all(details[d] == "verified" for d in selected)
    return selected, {"status": "verified" if complete else "missing_or_partial",
                      "source": calendar.get("source"), "url": calendar.get("url", CME_URL),
                      "coverage_start": calendar.get("coverage_start"), "coverage_end": calendar.get("coverage_end"),
                      "by_date": details,
                      "reason": ("六个日期均有实际黄金历史或核验规则支持" if complete else
                                 "黄金交易日历缺失/覆盖不足：未核验列为最近已过纽约17点的工作日候选；不能声称已验证交易，未因缺价格或债市休市删列")}


def _source(key, history):
    src = (history.get("sources") or {}).get(key) or {}
    if key == "wgc_gold":
        default_source, default_url = "世界黄金协会 WGC · 官方日度 LBMA PM 定盘价", "https://www.gold.org/goldhub/data/gold-prices"
    elif key in URLS:
        default_source, default_url = "Investing.com 历史数据", URLS[key]
    elif key in ("us02y", "us10y", "us30y", "tips10", "bei10"):
        default_source = ("U.S. Treasury 官方日度实际收益率曲线" if key == "tips10"
                          else "U.S. Treasury 官方日度名义收益率曲线" if key != "bei10"
                          else "名义10Y减实际10Y（同日期派生）")
        default_url = UST_TEMPLATE.format(year=_now().year,
            kind=("daily_treasury_real_yield_curve" if key == "tips10" else "daily_treasury_yield_curve"))
    else:
        default_source = {"cftc_net": "CFTC 官方周度报告", "spdr": "SPDR Gold Trust", "score": "系统当日评分档案"}.get(key, "未接入")
        default_url = {"cftc_net": CFTC_URL, "spdr": SPDR_URL}.get(key)
    return dict(src, source=src.get("source", default_source), url=src.get("url", default_url))


def _metadata(key, day, history, rec=None, status="missing", reason="当日历史缺失；不前值填充、不使用实时快照"):
    src = _source(key, history)
    if key in ("us10y", "tips10", "bei10") and not (history.get("sources") or {}).get(key, {}).get("url"):
        src["url"] = UST_TEMPLATE.format(year=_date(day).year,
            kind="daily_treasury_real_yield_curve" if key == "tips10" else "daily_treasury_yield_curve")
    meta = {"status": status, "source": src["source"], "url": src["url"],
            "asof": None, "close_basis": BASIS[key], "reason": reason,
            "trade_date": day, "cutoff": datetime.combine(_date(day), time(17), NY).isoformat()}
    if rec:
        for field in ("source", "url", "asof", "close_basis", "available_at"):
            if rec.get(field) is not None:
                meta[field] = rec[field]
    return meta


def _daily_cell(key, day, lookup, history):
    src = _source(key, history)
    rec = lookup.get(day)
    d = _date(day)
    # Veterans Day is bond-only. The observed date and weekend date can differ.
    veterans = date(d.year, 11, 11)
    bond_holiday = veterans
    if veterans.weekday() == 5:
        bond_holiday -= timedelta(days=1)
    elif veterans.weekday() == 6:
        bond_holiday += timedelta(days=1)
    if key in ("us10y", "tips10") and d in (veterans, bond_holiday):
        return None, _metadata(key, day, history, status="closed", reason="Veterans Day 美债休市，Treasury无日度曲线；黄金列保留")
    if rec is None:
        failed = src.get("status") == "failed"
        reason = src.get("reason") if failed else "当日历史缺失；不前值填充、不使用实时快照"
        if not failed and key in ("wti", "brent"):
            eia = ((history.get("sources") or {}).get("eia_spot") or {}).get("states") or {}
            nxt = (eia.get("eia_wti" if key == "wti" else "eia_brent") or {}).get("next_release")
            reason = ("EIA 官方日度现货 FOB 尚未发布该日（序列按周更新%s）；"
                      "Trading Economics 与 TradingView 均只有期货（CL1:COM/CO1:COM、NYMEX:CL1!/ICEEUR:BRN1!），"
                      "无 EIA 现货口径，按纪律不用期货或盘中价冒充"
                      % ("，官方下次发布 " + nxt if nxt else ""))
        elif not failed and key in ("tips10", "bei10"):
            reason = ("该日实际收益率未取得（Treasury 官方 CSV 已 404、东财该日断连）；"
                      "TradingView 无 10 年期 TIPS 实际收益率序列，不用名义收益率反推")
        return None, _metadata(key, day, history, status="failed" if failed else "missing",
                               reason=reason)
    status = rec.get("status", "ok")
    source_failed = src.get("status") == "failed" and rec.get("origin") != "raw.usty.history"
    if status not in ("ok", "stale") or source_failed:
        return None, _metadata(key, day, history, rec, status=status if status not in ("ok", "stale") else "failed",
                               reason=rec.get("reason", src.get("reason", "源记录不可用")))
    asof = _date(rec.get("asof", rec.get("date")))
    if asof != d:
        return None, _metadata(key, day, history, rec, status="invalid", reason="asof非同日；拒绝跨日历史/当前快照")
    if rec.get("is_intraday") or rec.get("completed") is False:
        return None, _metadata(key, day, history, rec, status="not_available", reason="盘中/未完成记录不得进入历史日收盘")
    if rec.get("available_at") is not None:
        published = _timestamp(rec["available_at"])
        if published is None or published > datetime.combine(d, time(17), NY):
            return None, _metadata(key, day, history, rec, status="not_available", reason="发布时刻未知或晚于当日17点；禁止前视")
    value = _number(rec.get("value"))
    if value is None:
        return None, _metadata(key, day, history, rec, status="invalid", reason="当日记录不是有限数值")
    stale = bool(history.get("_stale") or history.get("status") == "stale" or status == "stale")
    metadata = _metadata(key, day, history, dict(rec, asof=day), status="stale" if stale else "ok",
                         reason="同日期真实历史；日度值不代表所有市场同刻收盘；未提供available_at时不承诺发布时点已核验")
    return value, metadata


def _cftc_cell(day, raw, history):
    cftc_source = (history.get("sources") or {}).get("cftc_net") or {}
    reports = list((history.get("records") or {}).get("cftc_net", [])) if cftc_source.get("status") != "failed" else []
    cftc = raw.get("cftc") or {}
    if cftc.get("status") != "failed":
        reports.extend(cftc.get("history", []) or [])
    cutoff = datetime.combine(_date(day), time(17), NY)
    eligible = []
    for rec in reports:
        if not isinstance(rec, dict) or rec.get("status", "ok") not in ("ok", "stale"):
            continue
        published = _timestamp(rec.get("available_at"))
        report_date = _date(rec.get("asof", rec.get("date")))
        value = _number(rec.get("value", rec.get("net")))
        if published is not None and report_date is not None and report_date <= _date(day) and published.date() >= report_date and published <= cutoff and value is not None:
            eligible.append((report_date, published, value, rec))
    if not eligible:
        return None, _metadata("cftc_net", day, history, status="not_available",
                               reason="无真实带时区available_at且已于该日17点前发布的CFTC历史；不猜周五发布时间、不倒填周二报告值")
    report_date, published, value, rec = max(eligible, key=lambda x: (x[0], x[1]))
    contradictory = [x for x in eligible if x[:2] == (report_date, published) and x[2] != value]
    if contradictory:
        return None, _metadata("cftc_net", day, history, status="conflict", reason="同一期同一发布时间CFTC数值冲突")
    return value, _metadata("cftc_net", day, history, dict(rec, asof=report_date.isoformat()), status="ok",
                            reason="截至此列17点已公布的最近一期周度数据；并非当日持仓测量")


def build_compare(raw, now=None):
    """Pure six-column projection. Never calls fetch_history or reads old files.

    Normalized input: raw.history.records={gold:[{date:ISO,value:number,...}],
      comex:[...],dxy:[...],us10y:[...],tips10:[...]}. Optional
    raw.usty.history=[{date:ISO,us10y:number,tips10:number,bei10:number,...}].
    BEI is always recomputed from same-day nominal/real cells, never a lone BEI.
    Old raw.history.baselines are deliberately ignored.
    Output remains rows/key/label/dp/unit and baselines/date/tag/key compatible,
    with each baseline.metadata[key] and .meta alias for new UI tooltips.
    """
    raw = raw or {}
    history = raw.get("history") or _empty_history()
    history = dict(history) if isinstance(history, dict) else _empty_history()
    normalized = {k: list(v) for k, v in (history.get("records") or {}).items() if isinstance(v, list)}
    # USDIDX 衍生指数行已删除（无合格源、长期整列缺失）；旧缓存残留不再进入投影。
    normalized.pop("usdidx", None)
    for rec in (raw.get("usty") or {}).get("history", []) or []:
        if not isinstance(rec, dict) or _date(rec.get("date")) is None:
            continue
        rec_day = _date(rec.get("date")).isoformat()
        for key in ("us10y", "tips10"):
            if key in rec:
                # 该日若 history.records 已有记录（核录或东财券商补齐），不重复加入 usty.history，
                # 否则 _dedupe 会把同日两源判为 conflict 而整格作废。券商源优先提供最近交易日。
                if any(_date(r.get("date")) is not None and _date(r.get("date")).isoformat() == rec_day
                       for r in normalized.get(key, [])):
                    continue
                copied = {k: v for k, v in rec.items() if k not in ("us10y", "tips10", "bei10")}
                usty = raw.get("usty") or {}
                copied.update(value=rec[key], asof=rec.get(key + "_asof", rec.get("asof", rec["date"])),
                              origin="raw.usty.history",
                              status=rec.get("status", usty.get("status", "ok")),
                              source=rec.get("source", usty.get("source", "U.S. Treasury 官方日度CSV")),
                              url=rec.get("url", UST_TEMPLATE.format(year=_date(rec["date"]).year,
                                  kind="daily_treasury_real_yield_curve" if key == "tips10" else "daily_treasury_yield_curve")))
                if usty.get("status") == "failed":
                    copied["status"] = "failed"
                normalized.setdefault(key, []).append(copied)
    # Weekly publication events/revisions must survive by available_at: a
    # later correction cannot overwrite the version actually known earlier.
    history["records"] = {k: list(v) if k == "cftc_net" else _dedupe(v) for k, v in normalized.items()}
    current = _now(now)
    dates, calendar = _calendar_dates(history, current)
    lookup = {k: {r["date"]: r for r in v} for k, v in history["records"].items()}
    baselines, counts = [], {}
    for day in dates:
        cutoff = datetime.combine(_date(day), time(17), NY).isoformat()
        row = {"date": day, "tag": "已完成日" if calendar["by_date"][day] == "verified" else "已过17点·日历待核验",
               "completed": True, "calendar_verified": calendar["by_date"][day] == "verified",
               "cutoff": cutoff, "metadata": {}, "deltas": {}, "colors": {}}
        for key in ("gold", "comex", "wgc_gold", "dxy", "us02y", "us10y", "us30y", "tips10"):
            row[key], row["metadata"][key] = _daily_cell(key, day, lookup.get(key, {}), history)
        if row["us10y"] is not None and row["tips10"] is not None:
            row["bei10"] = round(row["us10y"] - row["tips10"], 6)
            row["metadata"]["bei10"] = _metadata("bei10", day, history, {"asof": day},
                                                   status="stale" if "stale" in (row["metadata"]["us10y"]["status"], row["metadata"]["tips10"]["status"]) else "ok",
                                                   reason="同日期名义10Y减实际10Y；未跨日拼接")
            row["metadata"]["bei10"]["inputs"] = [row["metadata"][k] for k in ("us10y", "tips10")]
        else:
            row["bei10"] = None
            closed = row["metadata"]["us10y"]["status"] == "closed"
            row["metadata"]["bei10"] = _metadata("bei10", day, history, status="closed" if closed else "missing",
                                                   reason="美债休市，不计算BEI" if closed else "缺同日名义/实际10Y输入；禁止用前日TIPS或单独BEI补齐")
        row["cftc_net"], row["metadata"]["cftc_net"] = _cftc_cell(day, raw, history)
        # SPDR/Brent/WTI现货 与 WTI/Brent期货 已有可核录的日度历史证据，走与现货金相同的同单元格准入。
        for key in ("spdr", "brent", "wti", "wti_fut", "brent_fut"):
            row[key], row["metadata"][key] = _daily_cell(key, day, lookup.get(key, {}), history)
        # 历史综合评分没有当日模型/输入快照，按设计不回算。
        row["score"] = None
        row["metadata"]["score"] = _metadata("score", day, history, status="not_recorded", reason=BASIS["score"])
        for key, _, _, _ in ROW_DEFS:
            previous = baselines[-1].get(key) if baselines else None
            diff = row[key] - previous if row[key] is not None and previous is not None else None
            row["deltas"][key] = diff
            row["colors"][key] = "red" if diff is not None and diff > 1e-9 else "green" if diff is not None and diff < -1e-9 else "neutral"
            status = row["metadata"][key]["status"]
            counts[status] = counts.get(status, 0) + 1
        missing = [key for key, _, _, _ in ROW_DEFS if row[key] is None]
        row["event"] = "日界：纽约17点；缺失：" + "、".join(missing) + "。美债日度曲线与黄金收盘不同步。"
        row["meta"] = row["metadata"]
        baselines.append(row)
    policy = {
        "timezone": "America/New_York", "cutoff_local": "17:00", "days": 6,
        "now_ny": current.isoformat(), "naive_now_timezone": "Asia/Shanghai",
        "exclude": ["weekends", "verified_gold_full_closures", "unfinished_session", "legacy_snapshots", "intraday_now", "unpublished_reports"],
        "calendar": calendar, "calendar_missing": calendar["status"] != "verified",
        "color_rule": "数值较前一列上涨红、下跌绿；不按黄金利多利空；前列缺值则不着色",
        "close_basis": "纽约17点仅用于交易日期完成截断；源历史收盘与Treasury约15:30曲线不是同刻报价",
        "availability": "CFTC必须真实available_at≤日截止；其他日度历史如无available_at则仅可作日度对照，不能声称发布时间已逐日核验",
        "no_backfill": "仅同日历史；SPDR/历史评分未记录不回算；不从manual/TV/旧三版历史补值",
    }
    core_complete = all(b[k] is not None for b in baselines for k in ("gold", "comex", "dxy", "us10y", "tips10", "bei10")
                        if not (k in ("us10y", "tips10", "bei10") and b["metadata"][k]["status"] == "closed"))
    quality = {"complete": core_complete and calendar["status"] == "verified",
               "status": "complete" if core_complete and calendar["status"] == "verified" else "incomplete",
               "cell_status_counts": counts, "calendar": calendar,
               "cache_stale": bool(history.get("_stale") or history.get("status") == "stale"),
               "source_failures": {k: v for k, v in (history.get("sources") or {}).items() if v.get("status") == "failed"},
               "unrecorded": ["score"], "point_in_time_verified": False,
               "reason": "可验证来源失败保留空值；日度报价收盘及官方曲线发布时刻并非统一17点，不保证历史回测信息集"}
    rows = [{"key": k, "label": label, "dp": dp, "unit": unit,
             "higher_is_bull": True,  # Legacy renderer compatibility: numeric direction ONLY.
             "color_basis": "numeric_change", "close_basis": BASIS[k]}
            for k, label, dp, unit in ROW_DEFS]
    note = ("严格按纽约17点筛选已完成日期，不含盘中或旧版快照。" + calendar["reason"] +
            "；11/11仅美债休市，黄金日期保留。Treasury约15:30曲线与黄金源页日收不同步；缺值不补。美元指数用Investing DX期货核录＋东财即期DXY补齐(非ICE官方基准)；黄金另列WGC官方LBMA PM定盘价(15:00伦敦口径、非17点收盘)作官方基准对照；原油现货取EIA官方、未发布日缺值，WTI/Brent期货另以Investing核录单列，现货与期货口径不混；历史评分不回算；涨红跌绿仅表示数值变化。")
    return {"schema": SCHEMA, "rows": rows, "baselines": baselines, "dates": dates,
            "policy": policy, "quality": quality, "sources": history.get("sources", {}),
            "note": note, "compare_note": note, "asof": dates[-1] if dates else None}
