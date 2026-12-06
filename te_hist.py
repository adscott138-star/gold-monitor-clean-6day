# -*- coding: utf-8 -*-
"""Trading Economics 日线源：原油期货（WTI/Brent）与美元指数。

背景（2026-12-06）：用户指定 `https://zh.tradingeconomics.com/commodity/crude-oil`
补原油数据。EIA 官方 WTI/Brent 现货日度 XLS 最新只到 2026-12-01，文件头
`Next Release Date: 12/9/2026` —— 12-02~12-04 的现货是**官方尚未发布**，不是抓取失败。
Trading Economics 能补的是**期货口径**（CL1:COM / CO1:COM），以及 DXY 即期指数。

接口事实（实测 2026-12-06）：
  * 图表数据端点 `https://charts-api.tradingeconomics.com/markets/<symbol>?interval=1d&span=1y`，
    必须带 `x-api-key`（页面变量 `TEChartsKey`）。返回体是 **JSON 字符串**，
    内容为 base64 → 与页面变量 `TEObfuscationkey` 逐字节 XOR → zlib(deflate) → JSON。
  * 日线数据在 `series[0].data`，每行 `[毫秒时间戳, 收盘, 涨跌额, 涨跌幅%]`；
    `span=1y` 返回约 250 个交易日，**带真实日期**（不像 TradingView Scanner 只给"第几根 bar"）。
  * 可用标的实测：`CL1:COM`＝Crude Oil（WTI 期货，USD/Bbl）、`CO1:COM`＝Brent（USD/Bbl）、
    `DXY:CUR`＝DXY 即期指数、`XAUUSD:CUR`＝现货金、`XAGUSD:CUR`/`XPTUSD:CUR`。
    `BRN1:COM`、`XTIUSD:CUR`、`USOIL:CUR`、`UKOIL:CUR` 等候选均返回空 series。
  * 官方 API `api.tradingeconomics.com` 的 guest 账号已停用（HTTP 410），不可用。

口径纪律（与全项目一致）：
  * `CL1:COM`/`CO1:COM` 是**期货连续**，只写 `wti_fut`/`brent_fut`，**绝不写 EIA 现货列**
    ——实测与本地核录同日：Brent 12-04 完全一致（91.63）、WTI 差 0.10%（83.15 vs 83.07），
    与 EIA 现货（Cushing FOB）同日差 0.3~0.6%，是不同口径。
  * `DXY:CUR` 为即期指数，与东财 100.UDI 同族（实测同日差 ≤0.11%），可补 dxy 列。
  * 只补本地不存在的日期；同日先核对（期货 ≤0.8%、指数 ≤0.15%），超差记 conflict 不覆盖。
  * 返回的是**完整窗口序列**而非"本轮新增"，因此合并可重放（幂等）：即使本地缓存被重建，
    下一次合并仍能把缺失日补齐，不会像增量源那样因缓存写着"无新增"而永久丢失。
  * 失败继承旧缓存并标 stale，不写空值。
"""
import base64
import json
import math
import zlib
from datetime import datetime, timezone

import requests

import sources

UA = sources.UA
BASE_URL = "https://charts-api.tradingeconomics.com/markets/"
REFERER = "https://tradingeconomics.com/commodity/crude-oil"
# 页面变量 TEChartsKey / TEObfuscationkey（随站点发布变化，失败时需回页面重取）
API_KEY = "20260324:loboantunes"
XOR_KEY = "tradingeconomics-charts-core-api-key"
WINDOW = 40               # 只保留最近 40 个已完成交易日，够六天表与 EMA 用，不多取

# 本地键 -> TE 标的与口径
SPECS = {
    "wti_fut": {
        "symbol": "CL1:COM", "label": "WTI 原油期货（Trading Economics CL1:COM）",
        "unit": "美元/桶", "kind": "futures", "tol_pct": 0.8,
        "basis": ("Trading Economics CL1:COM 原油期货连续日线收盘；期货口径，"
                  "仅写 wti_fut 列，**不进 EIA 现货列**"),
    },
    "brent_fut": {
        "symbol": "CO1:COM", "label": "Brent 原油期货（Trading Economics CO1:COM）",
        "unit": "美元/桶", "kind": "futures", "tol_pct": 0.8,
        "basis": ("Trading Economics CO1:COM Brent 期货连续日线收盘；期货口径，"
                  "仅写 brent_fut 列，**不进 EIA 现货列**"),
    },
    "silver": {
        "symbol": "XAGUSD:CUR", "label": "现货白银 XAG/USD（Trading Economics XAGUSD:CUR）",
        "unit": "美元/盎司", "kind": "spot", "tol_pct": 0.8,
        "basis": ("Trading Economics XAGUSD:CUR 现货白银日线收盘；现货口径，"
                  "只作为金银比的分母派生，不单列为六天表一列、不与 COMEX 期银混用"),
    },
    "dxy": {
        "symbol": "DXY:CUR", "label": "美元指数 DXY（Trading Economics 即期指数）",
        "unit": "指数点", "kind": "index", "tol_pct": 0.15,
        "basis": ("Trading Economics DXY:CUR 即期美元指数日线收盘；与东财 100.UDI 同为即期指数口径，"
                  "非 ICE 官方结算、非 DX 期货连续"),
    },
}

# 本源结构性无法覆盖的列：前端与文档据此披露，不用别口径顶替
NOT_COVERED = {
    "wti": "Trading Economics 只有 WTI 期货（CL1:COM），无 EIA Cushing 现货 FOB 口径；按纪律不用期货冒充现货",
    "brent": "Trading Economics 只有 Brent 期货（CO1:COM），无 EIA Europe 现货 FOB 口径；按纪律不用期货冒充现货",
    "tips10": "Trading Economics 无 10 年期 TIPS 实际收益率日线",
    "bei10": "盈亏平衡=名义10Y-实际10Y，实际收益率侧本源无覆盖",
    "spdr": "GLD 持仓吨数非行情序列，本源不提供",
    "cftc_net": "CFTC 周度持仓报告，本源不提供",
}


def _num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def decode_payload(body):
    """解 TE 图表响应：JSON 字符串 → base64 → XOR(XOR_KEY) → zlib inflate → dict。

    body 可以是响应文本或已解析的 str；格式不符抛 ValueError（不静默返回空）。
    """
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "ignore")
    try:
        encoded = json.loads(body)
    except (TypeError, ValueError):
        encoded = body
    if not isinstance(encoded, str) or not encoded.strip():
        raise ValueError("Trading Economics 响应不是预期的加密字符串")
    try:
        raw = base64.b64decode(encoded)
    except Exception as exc:
        raise ValueError("Trading Economics 响应 base64 解码失败：%s" % str(exc)[:80])
    key = XOR_KEY.encode()
    plain = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    try:
        text = zlib.decompress(plain, 16 + zlib.MAX_WBITS)
    except zlib.error:
        try:
            text = zlib.decompress(plain)
        except zlib.error as exc:
            raise ValueError("Trading Economics 响应解压失败（密钥可能已轮换）：%s" % str(exc)[:80])
    try:
        return json.loads(text)
    except ValueError as exc:
        raise ValueError("Trading Economics 解密内容不是 JSON：%s" % str(exc)[:80])


def parse_series(payload, today=None, window=WINDOW):
    """从解密后的 payload 取日线序列：[{date, value, change, pct}]，按日期升序。

    纪律：按日去重（同日取后者）、非数值丢弃、**丢弃当日及未来日**（未完成 bar，防前视）、
    只保留最近 window 个已完成交易日。
    """
    series = (payload or {}).get("series")
    if not isinstance(series, list) or not series:
        raise ValueError("Trading Economics 未返回 series（标的可能不存在）")
    rows = series[0].get("data")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Trading Economics series 无 data")
    today = today or datetime.now(timezone.utc).date()
    by_day = {}
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        ts = _num(row[0])
        val = _num(row[1])
        if ts is None or val is None:
            continue
        # 时间戳实测为**秒**级（1796342400 = 2026-12-04Z）；仍兼容毫秒级返回
        ts_sec = ts / 1000.0 if ts > 1e11 else ts
        try:
            day = datetime.fromtimestamp(ts_sec, timezone.utc).date()
        except (ValueError, OSError, OverflowError):
            continue
        if day >= today:      # 当日 bar 未完成；未来日更不可用
            continue
        by_day[day] = (val, _num(row[2]) if len(row) > 2 else None,
                       _num(row[3]) if len(row) > 3 else None)
    if not by_day:
        raise ValueError("Trading Economics 序列无可用已完成日")
    out = []
    for day in sorted(by_day)[-window:]:
        val, chg, pct = by_day[day]
        out.append({"date": day.isoformat(), "value": round(val, 4),
                    "change": chg, "pct": pct})
    return out


def compare_same_day(spec, value, existing):
    """同日核对：返回 (是否一致, 相对差%)。existing 为本地已有值。"""
    if existing is None:
        return True, None
    if not existing:
        return False, None
    diff = abs(value - existing) / abs(existing) * 100.0
    return diff <= spec["tol_pct"], round(diff, 3)


def fetch_symbol(spec, timeout=20):
    """抓单个标的的日线（返回 parse_series 结果）。"""
    url = BASE_URL + spec["symbol"] + "?interval=1d&span=1y"
    r = requests.get(url, timeout=timeout, headers={
        "User-Agent": UA, "Referer": REFERER, "Origin": "https://tradingeconomics.com",
        "x-api-key": API_KEY, "Accept": "*/*"})
    r.raise_for_status()
    return parse_series(decode_payload(r.text))


def build_records(spec, series, existing_map):
    """把日线序列转成可写记录，附同日核对结论。

    与增量源不同：这里返回**窗口内全部已完成日**，由合并层决定哪些真正写入，
    因此即使本地缓存被重建也不会漏补（幂等）。
    """
    recs, conflicts = [], []
    for row in series:
        day, val = row["date"], row["value"]
        exist = existing_map.get(day)
        ok, diff = compare_same_day(spec, val, exist)
        if not ok:
            conflicts.append({"date": day, "trading_economics": val,
                              "local": round(exist, 4), "diff": diff, "tol": spec["tol_pct"]})
            continue
        recs.append({
            "date": day, "asof": day, "value": val, "status": "ok", "completed": True,
            "origin": "tradingeconomics", "symbol": spec["symbol"],
            "source": spec["label"],
            "url": "https://tradingeconomics.com/commodity/" + (
                "crude-oil" if spec["symbol"] == "CL1:COM" else
                "brent-crude-oil" if spec["symbol"] == "CO1:COM" else
                "silver" if spec["symbol"] == "XAGUSD:CUR" else "commodities"),
            "close_basis": spec["basis"],
            "same_day_check": ({"local": round(exist, 4), "diff": diff} if exist is not None else None),
            "is_new": exist is None,
        })
    return recs, conflicts


def fetch_te_hist(force=False, budget=60):
    """抓 Trading Economics 的原油期货与美元指数日线（最近 40 个已完成交易日）。"""
    def run():
        import time
        started = time.time()
        out = {
            "status": "ok",
            "source": "Trading Economics 图表数据（charts-api.tradingeconomics.com/markets）",
            "url": REFERER, "tier": "P-专业行情",
            "records": {}, "sources": {}, "conflicts": {},
            "not_covered": NOT_COVERED, "window": WINDOW,
            "note": ("Trading Economics 日线带真实日期、覆盖约 1 年；本源提供期货口径（CL1:COM/CO1:COM）"
                     "与 DXY 即期指数，只写 wti_fut/brent_fut/dxy 三列，不写 EIA 现货列；"
                     "同日先核对（期货 ≤0.8%%、指数 ≤0.15%%）才写入"),
        }
        hist = sources._cache_get("daily_history") or {}
        local = hist.get("records") or {}
        failed = []
        for key, spec in SPECS.items():
            if time.time() - started > budget:
                out["sources"][key] = {"status": "failed", "reason": "超出总预算 %ss" % budget}
                failed.append(key)
                continue
            existing_map = {}
            for r in local.get(key, []) or []:
                v = _num(r.get("value"))
                if v is not None and r.get("date"):
                    existing_map[str(r["date"])] = v
            try:
                series = fetch_symbol(spec)
            except Exception as exc:
                out["sources"][key] = {"status": "failed", "symbol": spec["symbol"],
                                       "reason": str(exc)[:180]}
                failed.append(key)
                continue
            recs, conflicts = build_records(spec, series, existing_map)
            out["records"][key] = recs
            out["conflicts"][key] = conflicts
            out["sources"][key] = {
                "status": "ok", "symbol": spec["symbol"], "label": spec["label"],
                "unit": spec["unit"], "count": len(series),
                "dates": [r["date"] for r in series],
                "new_dates": [r["date"] for r in recs if r["is_new"]],
                "same_day": [{"date": r["date"], "trading_economics": r["value"],
                              "local": (r["same_day_check"] or {}).get("local"),
                              "diff": (r["same_day_check"] or {}).get("diff")}
                             for r in recs if r["same_day_check"]],
                "conflicts": conflicts,
            }
        dates = [r["date"] for rs in out["records"].values() for r in rs]
        out["asof"] = max(dates) if dates else None
        out["captured_at"] = datetime.now(timezone.utc).astimezone().isoformat()
        if failed and len(failed) == len(SPECS):
            out["status"] = "failed"
            out["reason"] = "全部标的抓取失败"
        return out

    return sources.cached("te_hist", 3600, run, force=force)
