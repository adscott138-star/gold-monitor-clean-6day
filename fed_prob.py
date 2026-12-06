# -*- coding: utf-8 -*-
"""
FOMC 会议概率自算：用 CBOT 30 天联邦基金期货（ZQ）反推会议后隐含利率，
再按 CME FedWatch 公开方法论映射成「加息 / 维持 / 降息」三分支概率。

为什么要自己算：
  原实现引用的是国内媒体（财联社）转引的 CME FedWatch 截图，既只有「加息25bp」
  单分支、又无法自动更新、还会随观察期过期变成未知。这里改为直接从
  国外公开市场行情推导，三分支齐全、可复算、可自动刷新。

数据源（全部为国外公开数据，不含任何国内自媒体转引）：
  - ZQ 合约价格   ：TradingView Scanner（CBOT 联邦基金期货行情）
  - 目标区间      ：美联储官方声明原文（policy.policy_range）
  - 下一会议日期  ：美联储官方 FOMC 日历（policy.next_meeting_end）
  - 当前有效利率  ：纽约联储 EFFR（official_extra.nyfed_rates）

方法论（CME 公开口径）：
  1. 会议结束日 d 落在当月，当月共 N 天，则当月合约利率 r_m 是整月加权均价：
         r_m = (d * r_before + (N-d) * r_after) / N
     反解会议后利率 r_after。会议当月最后一天开会时 (N-d)=0，改用次月合约。
  2. 以目标区间中值 mid 为基准，把 r_after 折算成 25bp 网格上的偏移：
         shift = (r_after - mid) / 0.25
     落在相邻两档 k 与 k+1 之间，按线性插值分概率（k>0 加息、k=0 维持、k<0 降息）。
"""
import math
import re
import requests
from datetime import date, datetime, timezone

import sources

UA = sources.UA
SCANNER = "https://scanner.tradingview.com/symbol?symbol=%s&fields=close,description,update_mode"
TV_URL = "https://www.tradingview.com/markets/futures/interest-rates/"
CME_DOC = "https://www.cmegroup.com/markets/interest-rates/cme-fedwatch-tool.html"
STEP = 0.25                     # 一个标准加息/降息幅度
MONTH_CODE = {1: "F", 2: "G", 3: "H", 4: "J", 5: "K", 6: "M",
              7: "N", 8: "Q", 9: "U", 10: "V", 11: "X", 12: "Z"}


def parse_target_range(text):
    """把美联储声明的目标区间原文解析成 (下限, 上限)。

    支持 "3-3/4 to 4 percent" / "4 to 4-1/4 percent" / "3.75-4.00 percent" 等写法。
    解析失败返回 (None, None)，由调用方退出，不猜。
    """
    if not text:
        return None, None
    s = str(text).lower().replace("percent", "").strip()
    # 先处理 "a to b" 形式，其次处理 "a-b" 区间（避免把 3-3/4 的连字符当区间符）
    parts = re.split(r"\s+to\s+", s)
    if len(parts) != 2:
        m = re.match(r"^([\d.\-/ ]+?)\s*[-–]\s*([\d.\-/ ]+)$", s)
        if not m:
            return None, None
        parts = [m.group(1), m.group(2)]

    def _one(t):
        t = t.strip()
        # "3-3/4" → 3 + 3/4；"3.75" → 3.75；"4" → 4
        m = re.match(r"^(\d+)\s*-\s*(\d+)\s*/\s*(\d+)$", t)
        if m:
            return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
        m = re.match(r"^(\d+)\s+(\d+)\s*/\s*(\d+)$", t)
        if m:
            return int(m.group(1)) + int(m.group(2)) / int(m.group(3))
        try:
            return float(t)
        except ValueError:
            return None

    lo, hi = _one(parts[0]), _one(parts[1])
    if lo is None or hi is None or hi < lo:
        return None, None
    return round(lo, 4), round(hi, 4)


def zq_symbol(year, month):
    """CBOT 30 天联邦基金期货合约代码，如 2026-12 → CBOT:ZQZ2026。"""
    return "CBOT:ZQ%s%d" % (MONTH_CODE[month], year)


def fetch_zq(symbol):
    """取单个 ZQ 合约最新价。返回 (price, description)，失败抛异常。"""
    import urllib.parse
    url = SCANNER % urllib.parse.quote(symbol, safe="")
    r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
    r.raise_for_status()
    d = r.json()
    if not isinstance(d, dict) or "close" not in d:
        raise ValueError("合约 %s 无报价：%s" % (symbol, str(d)[:80]))
    price = float(d["close"])
    if not math.isfinite(price) or price <= 0:
        raise ValueError("合约 %s 报价非有限数" % symbol)
    return round(price, 3), d.get("description")


def _distribute(r_after, mid):
    """把会议后隐含利率映射为 25bp 网格上的概率分布 {k: 概率}，k 为相对中值的档数。"""
    shift = (r_after - mid) / STEP
    lo = math.floor(shift)
    frac = shift - lo
    probs = {}
    for k, p in ((lo, 1.0 - frac), (lo + 1, frac)):
        if p > 1e-9:
            probs[k] = probs.get(k, 0.0) + p
    return probs


def compute(policy, effr, today=None):
    """主入口：给定 policy（含 policy_range / next_meeting_end）与 EFFR，算三分支概率。

    任何一环缺数据都返回 status=failed 并说明原因，绝不编造概率。
    """
    today = today or datetime.now(timezone.utc).date()
    policy = policy or {}
    meeting_raw = policy.get("next_meeting_end")
    lo, hi = parse_target_range(policy.get("policy_range"))
    base = {"meeting": meeting_raw, "target_range": policy.get("policy_range"),
            "target_low": lo, "target_high": hi,
            "source": "CBOT 30天联邦基金期货(ZQ)自算 · CME FedWatch 方法论",
            "url": CME_DOC, "tier": "P-交易所期货行情派生"}

    if not meeting_raw:
        return dict(base, status="failed", error="缺下一会议日期，无法定位合约月份")
    try:
        meeting = datetime.strptime(str(meeting_raw)[:10], "%Y-%m-%d").date()
    except ValueError:
        return dict(base, status="failed", error="会议日期格式无法解析：%s" % meeting_raw)
    if meeting <= today:
        return dict(base, status="failed", error="下一会议 %s 已到期，概率不再适用" % meeting)
    if lo is None:
        return dict(base, status="failed", error="目标区间原文无法解析：%r" % policy.get("policy_range"))
    mid = (lo + hi) / 2.0
    base["target_mid"] = round(mid, 4)

    # 会议前利率：优先真实 EFFR，缺失时退到目标区间中值（EFFR 通常贴近中值）
    r_before = effr if isinstance(effr, (int, float)) and math.isfinite(effr) else mid
    base["effr"] = r_before
    base["effr_is_fallback"] = not isinstance(effr, (int, float))

    y, m = meeting.year, meeting.month
    n_days = (date(y + (m == 12), (m % 12) + 1, 1) - date(y, m, 1)).days
    d = meeting.day
    rest = n_days - d
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)

    try:
        p_m, desc_m = fetch_zq(zq_symbol(y, m))
        p_n, desc_n = fetch_zq(zq_symbol(ny, nm))
    except Exception as exc:
        return dict(base, status="failed", error="ZQ 合约取价失败：%s" % str(exc)[:120])

    r_m = round(100.0 - p_m, 4)
    r_next = round(100.0 - p_n, 4)
    base["contracts"] = {zq_symbol(y, m): p_m, zq_symbol(ny, nm): p_n}
    base["contract_desc"] = [desc_m, desc_n]

    if rest > 0:
        r_after = (r_m * n_days - r_before * d) / rest
        method = "当月合约按剩余天数反解"
    else:
        r_after = r_next
        method = "会议在月末，取次月合约"
    r_after = round(r_after, 4)

    # 合理性护栏：单次会议隐含变动超过 ±1.00%（4 档）视为合约错配或数据异常
    if abs(r_after - r_before) > 1.0:
        return dict(base, status="failed",
                    error="隐含利率异常：会议后 %.3f%% vs 会前 %.3f%%，偏离超过1个百分点" % (r_after, r_before))

    probs = _distribute(r_after, mid)
    hike = sum(v for k, v in probs.items() if k > 0)
    hold = probs.get(0, 0.0)
    cut = sum(v for k, v in probs.items() if k < 0)

    def _pct(x):
        return round(max(0.0, min(1.0, x)) * 100, 1)

    return dict(base, status="ok",
                implied_after=r_after,
                implied_change_bp=round((r_after - r_before) * 100, 1),
                method=method,
                hike=_pct(hike), hold=_pct(hold), cut=_pct(cut),
                hike_25=_pct(probs.get(1, 0.0)), hike_50=_pct(probs.get(2, 0.0)),
                hike_75=_pct(probs.get(3, 0.0)),
                cut_25=_pct(probs.get(-1, 0.0)), cut_50=_pct(probs.get(-2, 0.0)),
                grid={str(k): _pct(v) for k, v in sorted(probs.items())},
                asof=today.isoformat(),
                note=("由 CBOT 30天联邦基金期货 ZQ 合约反解会议后隐含利率，按 25bp 网格线性插值；"
                      "与 CME FedWatch 同方法论，但不引用其页面数据（CME 禁止自动抓取），"
                      "亦不使用任何国内媒体转引值。期货隐含为市场定价、非预测。"))


def fetch_fomc_prob(force=False):
    """带缓存的入口，供 official_extra.JOBS 挂载。"""
    def run():
        try:
            policy = sources.fetch_policy().copy()
        except Exception as exc:
            return {"status": "failed", "error": "取政策日历失败：%s" % str(exc)[:120]}
        try:
            import official_extra
            ny = official_extra.fetch_nyfed_rates()
            effr = ((ny.get("rates") or {}).get("effr") or {}).get("value")
        except Exception:
            effr = None
        return compute(policy, effr)
    return sources.cached("fomc_prob", 3600, run, force=force)
