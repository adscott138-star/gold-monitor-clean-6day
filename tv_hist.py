# -*- coding: utf-8 -*-
"""TradingView Scanner 日线兜底源：美元指数、美债收益率、原油期货。

背景（2026-12-06）：东方财富 push2his 间歇 RemoteDisconnected，六天表
dxy 的 12-03/12-04、us30y 的 12-03/12-04 长期缺失；EIA 现货 WTI/Brent 自
12-02 起未发布。用 TradingView 公开 Scanner 接口补齐行情类缺口。

接口事实（实测 2026-12-06）：
  * `https://scanner.tradingview.com/global/scan` POST 批量报价，字段
    `close` / `close[1]` / `close[2]` 分别返回最近 3 根日线 bar 的收盘；
    `close[3]` 及更早一律 null —— 即**只能覆盖最近 3 个交易日**，更早的
    历史缺口 TradingView 这条路补不了，不做任何猜测。
  * 数据服务端 `data.tradingview.com/history`（UDF）在本环境 TLS 握手被
    截断，不可用；因此不存在"完整日线序列"的合法路径。
  * 可用标的：TVC:DXY（U.S. Dollar Currency Index，即期指数）、
    TVC:US02Y/US10Y/US30Y（美国政府债收益率）、TVC:GOLD、NYMEX:CL1!
    （WTI 期货，delayed 600s）、ICEEUR:BRN1!（Brent 期货，delayed 600s）。
  * TradingView 无 10 年期 TIPS 实际收益率序列（FRED:DFII10 等候选全部
    symbol_not_exists），故 tips10/bei10 无法由本源补齐。
  * TradingView 无 EIA 现货 FOB 口径（TVC:USOIL/UKOIL 均不存在），故
    wti/brent 现货列**不用期货冒充**，保持缺失。

日期锚定（本模块核心纪律）：
  Scanner 只给"第几根 bar"，不给日期。用 TVC:GOLD 作日历锚，与本地
  gold 已完成日序列逐偏移比对（相对差 ≤0.3%），求出"偏移 0 对应哪个已完成
  交易日"，再把同一偏移映射套到其他标的。锚定不唯一/不成立时整批拒绝，
  绝不按"偏移 0 就是今天"硬编码 —— 盘中运行时偏移 0 是未完成 bar，
  必须整体前移一位（自动防前视）。

口径纪律：
  * 只补本地**不存在**的日期；同日已有核录或东财值时保留原值，不覆盖。
  * 同日重叠值先核对：收益率超 0.02pp、指数超 0.15%、期货超 0.8% 记 conflict
    并拒绝该日写入。
  * TVC:DXY 为即期指数口径（与东财 100.UDI 同族），非 ICE 官方结算、非 DX 期货。
  * 期货标的仅用于交叉核对 wti_fut/brent_fut，不进 EIA 现货列。
  * 失败继承旧缓存并标 stale，不写空、不洗白。
"""
import json
import math
from datetime import datetime, timezone

import requests

import sources

UA = sources.UA
SCAN_URL = "https://scanner.tradingview.com/global/scan"
REFERER = "https://www.tradingview.com/markets/"
ANCHOR_SYMBOL = "TVC:GOLD"
ANCHOR_TOL_PCT = 0.3      # 锚定：TVC:GOLD 与本地 gold 同日相对差上限
MAX_BARS = 3              # 接口实测只提供 close[0..2]

# 本地键 -> TradingView 标的与口径
SPECS = {
    "dxy": {
        "symbol": "TVC:DXY", "label": "美元指数 DXY（TradingView TVC 即期指数）",
        "unit": "指数点", "kind": "index", "tol_pct": 0.15,
        "basis": ("TradingView TVC:DXY 即期美元指数日线收盘（streaming）；与东财 100.UDI 同为即期指数口径，"
                  "非 ICE 官方结算、非 DX 期货连续；仅补本地缺失日期"),
    },
    "us30y": {
        "symbol": "TVC:US30Y", "label": "美国30年期国债收益率（TradingView）",
        "unit": "%", "kind": "yield", "tol_abs": 0.02,
        "basis": ("TradingView TVC:US30Y 美国政府债 30 年收益率日线收盘；与东财 171.US30Y 同日差 ≤0.02pp 时视为同口径，"
                  "非 U.S. Treasury 官方 indicative bid"),
    },
    "us10y": {
        "symbol": "TVC:US10Y", "label": "美国10年期国债收益率（TradingView）",
        "unit": "%", "kind": "yield", "tol_abs": 0.02,
        "basis": ("TradingView TVC:US10Y 美国政府债 10 年收益率日线收盘；与东财 171.US10Y/Treasury 核录同日差 ≤0.02pp，"
                  "非官方 indicative bid"),
    },
    "us02y": {
        "symbol": "TVC:US02Y", "label": "美国2年期国债收益率（TradingView）",
        "unit": "%", "kind": "yield", "tol_abs": 0.02,
        "basis": ("TradingView TVC:US02Y 美国政府债 2 年收益率日线收盘；与东财 171.US2Y 同日差 ≤0.02pp，"
                  "非官方 indicative bid"),
    },
    "wti_fut": {
        "symbol": "NYMEX:CL1!", "label": "WTI 原油期货（TradingView NYMEX:CL1!）",
        "unit": "美元/桶", "kind": "futures", "tol_pct": 0.8, "crosscheck_only": True,
        "basis": ("TradingView NYMEX:CL1! 原油期货连续（delayed 600s）收盘；期货口径，"
                  "仅作 wti_fut 列交叉核对，**不进 EIA 现货列**"),
    },
    "brent_fut": {
        "symbol": "ICEEUR:BRN1!", "label": "Brent 原油期货（TradingView ICEEUR:BRN1!）",
        "unit": "美元/桶", "kind": "futures", "tol_pct": 0.8, "crosscheck_only": True,
        "basis": ("TradingView ICEEUR:BRN1! Brent 原油期货连续（delayed 600s）收盘；期货口径，"
                  "仅作 brent_fut 列交叉核对，**不进 EIA 现货列**"),
    },
}

# 本源结构性无法覆盖的列：前端与文档据此披露，不用别口径顶替
NOT_COVERED = {
    "wti": "TradingView 只有 WTI 期货（NYMEX:CL1!），无 EIA Cushing 现货 FOB 口径；按纪律不用期货冒充现货",
    "brent": "TradingView 只有 Brent 期货（ICEEUR:BRN1!），无 EIA Europe 现货 FOB 口径；按纪律不用期货冒充现货",
    "tips10": "TradingView 无 10 年期 TIPS 实际收益率序列（FRED:DFII10 / TVC:US10YTIPS 等候选均 symbol_not_exists）",
    "bei10": "盈亏平衡=名义10Y-实际10Y，实际收益率侧本源无覆盖，故同列不可补",
    "spdr": "GLD 持仓吨数非行情序列，TradingView 不提供",
    "cftc_net": "CFTC 周度持仓报告，TradingView 不提供",
}


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _pct_diff(a, b):
    if not a or not b:
        return None
    return abs(a - b) / abs(b) * 100.0


def parse_scan(payload):
    """把 global/scan 响应解析为 {symbol: [close, close[1], close[2]]}。

    None 表示该偏移无 bar（接口只提供最近 3 根）；空/畸形响应抛 ValueError。
    """
    rows = (payload or {}).get("data")
    if not isinstance(rows, list) or not rows:
        raise ValueError("TradingView scan 未返回任何标的")
    out = {}
    for row in rows:
        sym = row.get("s")
        vals = row.get("d")
        if not sym or not isinstance(vals, list):
            continue
        # 前 MAX_BARS 列为 close[0..2]，其余为描述字段
        closes = [_num(v) for v in vals[:MAX_BARS]]
        out[sym] = closes
    if not out:
        raise ValueError("TradingView scan 响应无可用收盘序列")
    return out


def align_offsets(anchor_closes, gold_series, tol_pct=ANCHOR_TOL_PCT):
    """求"偏移 0 对应哪个已完成交易日"：anchor_close[s] 对齐 gold_series 最后一日。

    gold_series: [(date_iso, value), ...] 升序，来自本地已完成日 gold 序列。
    返回 {"status": "ok", "shift": s, "matches": [...]} 或 {"status": 原因}。
    要求至少 2 个连续偏移同时匹配，且候选 shift 唯一 —— 否则整批拒绝。
    """
    if not gold_series or len(gold_series) < 2:
        return {"status": "insufficient_anchor", "reason": "本地 gold 已完成日不足 2 天，无法锚定"}
    if not anchor_closes or all(v is None for v in anchor_closes):
        return {"status": "no_anchor_quote", "reason": "TVC:GOLD 无收盘序列"}
    tail = gold_series[-2:]          # [(date_prev, val_prev), (date_last, val_last)]
    last_val = tail[-1][1]
    prev_val = tail[-2][1]
    candidates = []
    for shift in range(MAX_BARS):
        cur = anchor_closes[shift] if shift < len(anchor_closes) else None
        if cur is None:
            continue
        d0 = _pct_diff(cur, last_val)
        if d0 is None or d0 > tol_pct:
            continue
        nxt = anchor_closes[shift + 1] if shift + 1 < len(anchor_closes) else None
        if nxt is None:
            continue
        d1 = _pct_diff(nxt, prev_val)
        if d1 is None or d1 > tol_pct:
            continue
        candidates.append({"shift": shift, "last_date": tail[-1][0], "last_diff_pct": round(d0, 3),
                           "prev_date": tail[-2][0], "prev_diff_pct": round(d1, 3)})
    if not candidates:
        return {"status": "misaligned",
                "reason": "TVC:GOLD 与本地 gold 最近两日收盘均对不上（可能为盘中未完成 bar 或口径漂移）",
                "anchor_closes": anchor_closes,
                "local_gold": [{"date": d, "value": v} for d, v in tail]}
    if len(candidates) > 1:
        return {"status": "ambiguous", "reason": "锚定存在多个候选偏移，拒绝使用", "candidates": candidates}
    return {"status": "ok", "shift": candidates[0]["shift"], "matches": candidates}


def offset_dates(shift, gold_dates, bars=MAX_BARS):
    """偏移 k -> 已完成交易日日期。k<shift 的 bar 是未完成日（盘中），丢弃。"""
    out = {}
    for k in range(bars):
        idx = len(gold_dates) - 1 - (k - shift)
        if 0 <= idx < len(gold_dates):
            out[k] = gold_dates[idx]
    return out


def compare_same_day(spec, value, existing):
    """同日核对：existing 为本地已有值。返回 (ok, diff) 。"""
    if existing is None:
        return True, None
    if spec["kind"] == "yield":
        diff = abs(value - existing)
        return diff <= spec["tol_abs"], round(diff, 4)
    diff = _pct_diff(value, existing)
    if diff is None:
        return False, None
    return diff <= spec["tol_pct"], round(diff, 3)


def build_records(spec, closes, shift, gold_dates, existing_map):
    """把某标的的 close[0..2] 转成日度记录，附同日核对结论。

    只输出"本地不存在该日期"或"同日一致"的记录；同日冲突标 conflict 且不写值。
    """
    mapping = offset_dates(shift, gold_dates)
    recs, conflicts, skipped = [], [], []
    for k, day in sorted(mapping.items()):
        val = closes[k] if k < len(closes) else None
        if val is None:
            continue
        if k < shift:
            skipped.append({"date": day, "reason": "偏移小于锚定 shift，疑似盘中未完成 bar"})
            continue
        exist = existing_map.get(day)
        ok, diff = compare_same_day(spec, val, exist)
        if not ok:
            conflicts.append({"date": day, "tradingview": round(val, 4),
                              "local": round(exist, 4), "diff": diff,
                              "tol": spec.get("tol_abs", spec.get("tol_pct"))})
            continue
        recs.append({
            "date": day, "asof": day, "value": round(val, 4), "status": "ok",
            "completed": True, "origin": "tradingview", "symbol": spec["symbol"],
            "source": spec["label"], "url": "https://www.tradingview.com/symbols/%s/" % spec["symbol"].replace(":", "-"),
            "close_basis": spec["basis"], "same_day_check": ({"local": round(exist, 4), "diff": diff} if exist is not None else None),
            "is_new": exist is None,
        })
    return recs, conflicts, skipped


def fetch_tv_hist(force=False, budget=40):
    """抓取 TradingView 最近 3 个已完成交易日的美元/美债/原油期货收盘。

    records 含窗口内全部可用日（合并层据此补缺，可重放）；sources 内附锚定、
    同日核对、冲突与未覆盖说明。
    """
    def run():
        import time
        started = time.time()
        out = {
            "status": "ok",
            "source": "TradingView Scanner（scanner.tradingview.com/global/scan）",
            "url": SCAN_URL, "tier": "P-专业行情",
            "records": {}, "sources": {}, "conflicts": {}, "skipped": {},
            "not_covered": NOT_COVERED, "max_bars": MAX_BARS,
            "note": ("TradingView 只提供最近 %d 根日线 bar（close[0..2]），仅能补最近 3 个交易日的行情类缺口；"
                     "以 TVC:GOLD 作日历锚自动对齐日期，锚定不成立即整批拒绝；"
                     "只补本地不存在日期、同日先核对口径，不覆盖核录值" % MAX_BARS),
        }
        # 本地已完成日 gold 序列作日历锚（daily_history 优先，冷启动回退 spot_history）
        hist = sources._cache_get("daily_history") or {}
        gold = [r for r in (hist.get("records") or {}).get("gold", [])
                if r.get("value") is not None and r.get("status") == "ok"]
        if not gold:
            spot = sources._cache_get("spot_history") or {}
            gold = [r for r in (spot.get("records") or {}).get("gold", [])
                    if r.get("value") is not None and r.get("status") == "ok"]
        gold.sort(key=lambda r: r["date"])
        gold_series = [(r["date"], float(r["value"])) for r in gold]
        gold_dates = [d for d, _ in gold_series]
        if not gold_series:
            raise ValueError("本地 gold 已完成日序列为空，无法锚定 TradingView 日期")

        tickers = [ANCHOR_SYMBOL] + [s["symbol"] for s in SPECS.values()]
        tickers = list(dict.fromkeys(tickers))
        cols = ["close"] + ["close[%d]" % i for i in range(1, MAX_BARS)] + ["description", "update_mode"]
        body = json.dumps({"symbols": {"tickers": tickers, "query": {"types": []}},
                           "columns": cols}).encode("utf-8")
        last_err = None
        for attempt in range(3):
            if time.time() - started > budget:
                raise TimeoutError("TradingView 抓取超出预算 %ss" % budget)
            try:
                r = requests.post(SCAN_URL, data=body, timeout=18,
                                  headers={"Content-Type": "application/json", "User-Agent": UA,
                                           "Origin": "https://www.tradingview.com", "Referer": REFERER,
                                           "Accept": "*/*"})
                r.raise_for_status()
                quotes = parse_scan(r.json())
                break
            except Exception as exc:
                last_err = exc
                quotes = None
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
        if not quotes:
            raise ValueError("TradingView scan 抓取失败：%s" % str(last_err)[:120])

        align = align_offsets(quotes.get(ANCHOR_SYMBOL), gold_series)
        out["anchor"] = {"symbol": ANCHOR_SYMBOL, "local_gold_tail": [{"date": d, "value": v} for d, v in gold_series[-3:]],
                         "tradingview_closes": quotes.get(ANCHOR_SYMBOL), **align}
        if align.get("status") != "ok":
            # 锚定不成立：整批拒绝，但保留旧缓存（由 cached 层处理），并明确写原因
            out["status"] = "anchor_failed"
            out["reason"] = align.get("reason")
            out["sources"]["_anchor"] = {"status": "failed", "reason": align.get("reason")}
            out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
            return out

        shift = align["shift"]
        for key, spec in SPECS.items():
            closes = quotes.get(spec["symbol"])
            if not closes or all(v is None for v in closes):
                out["sources"][key] = {"status": "failed", "reason": "该标的无收盘序列", "symbol": spec["symbol"]}
                continue
            existing = [r for r in (hist.get("records") or {}).get(key, []) if r.get("value") is not None]
            existing_map = {}
            for r in existing:
                try:
                    existing_map[r["date"]] = float(r["value"])
                except (TypeError, ValueError):
                    pass
            recs, conflicts, skipped = build_records(spec, closes, shift, gold_dates, existing_map)
            new_recs = [r for r in recs if r["is_new"]]
            # crosscheck_only 的期货标的只作核对，不写入历史（避免与 comextive 期货列重复口径）
            if spec.get("crosscheck_only"):
                out["sources"][key] = {
                    "status": "crosscheck_only", "symbol": spec["symbol"], "label": spec["label"],
                    "closes": closes, "dates": offset_dates(shift, gold_dates),
                    "same_day": [{"date": r["date"], "tradingview": r["value"],
                                  "local": (r["same_day_check"] or {}).get("local"),
                                  "diff": (r["same_day_check"] or {}).get("diff")} for r in recs],
                    "conflicts": conflicts, "note": "期货口径仅作交叉核对，不写入现货列",
                }
                out["conflicts"][key] = conflicts
                continue
            # 存**全部**可用日（含同日已一致的），让合并层自己判断缺失 —— 增量源若只存
            # "本轮新增"，一旦本地缓存被重建（如全量重抓）就会永久丢数（实测 us30y 12-04 曾因此丢失）。
            out["records"][key] = recs
            out["conflicts"][key] = conflicts
            out["skipped"][key] = skipped
            out["sources"][key] = {
                "status": "ok" if recs else "no_new_date",
                "symbol": spec["symbol"], "label": spec["label"], "unit": spec["unit"],
                "closes": closes, "dates": offset_dates(shift, gold_dates),
                "new_dates": [r["date"] for r in new_recs],
                "same_day": [{"date": r["date"], "tradingview": r["value"],
                              "local": (r["same_day_check"] or {}).get("local"),
                              "diff": (r["same_day_check"] or {}).get("diff")} for r in recs],
                "conflicts": conflicts, "skipped": skipped,
            }
        dates = [r["date"] for rs in out["records"].values() for r in rs]
        out["asof"] = max(dates) if dates else None
        out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        return out

    return sources.cached("tv_hist", 3600, run, force=force)
