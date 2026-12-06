# -*- coding: utf-8 -*-
"""
七维评分引擎 + 反转预警引擎 + 情景推演

设计要点：
  1. 每一维都由可观测数据经显式公式计算，公式与阈值全部公开在页面「口径校准」模块。
  2. 评分是可解释启发式，不是经回测校准的预测概率；不以旧报告分数为校准目标。
  3. 任一维度数据缺失时，该维度退出计算并重新归一化其余权重，杜绝用脏值凑分。
"""
import time
import math
import monitoring
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# 维度定义（权重合计 100%）
# ---------------------------------------------------------------------------
DIMENSIONS = [
    {"key": "monetary",  "name": "货币政策与实际利率", "weight": 0.25,
     "desc": "黄金定价第一锚：实际利率越高，持有无息资产的机会成本越高"},
    {"key": "usd",       "name": "美元指数",           "weight": 0.15,
     "desc": "黄金以美元计价，美元强弱构成直接镜像压制"},
    {"key": "centralbank", "name": "央行 / 官方需求",   "weight": 0.20,
     "desc": "全球官方净需求的慢变量；中国单一央行不能代表全球，也不能抵消日内风险"},
    {"key": "flows",     "name": "投资资金流 / 持仓",  "weight": 0.15,
     "desc": "期货端杠杆资金 + ETF 配置盘，决定短期波动的方向与幅度"},
    {"key": "inflation", "name": "通胀环境",           "weight": 0.10,
     "desc": "通胀传导有条件：结合事前预期与实际利率变化，不把通胀水平直接当超预期"},
    {"key": "sovereign", "name": "主权信用与财政",     "weight": 0.10,
     "desc": "财政脆弱性是中长期风险因子，不是迫使政策转向或即时利多的证明"},
    {"key": "technical", "name": "技术面与动量",       "weight": 0.05,
     "desc": "趋势与超卖状态，权重最低但决定入场时点"},
]


def coalesce(a,b):
    return a if a is not None else b


def clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def _safe_ratio(a, b):
    """派生比价：仅当两数有限且分母为正时返回保留2位小数的比值，否则 None（不伪造脏值）。"""
    try:
        if a is None or b is None:
            return None
        if not (math.isfinite(a) and math.isfinite(b)) or b <= 0:
            return None
        return round(a / b, 2)
    except (TypeError, ValueError):
        return None


def build_indicators(raw):
    """把各源返回值压平成一张指标表，缺失项置 None。"""
    tv = raw.get("tv", {}).get("values", {}) or {}
    fv = raw.get("fred", {}).get("values", {}) or {}
    mv = (raw.get("manual", {}) or {}).get("values", {}).get("items", {}) or {}
    cf = raw.get("cftc", {}) or {}
    sp = raw.get("spdr",{}) or {}
    us = raw.get("ust", {}) or {}
    usty = raw.get("usty", {}) or {}
    bv = raw.get("bls", {}).get("values", {}) or {}
    ex = raw.get("extra", {}) or {}
    def exv(group, field):
        d = ex.get(group) or {}
        return d.get(field) if d.get("status") in {"ok","stale"} else None

    def nyfed(key):
        d = ((ex.get("nyfed_rates") or {}).get("rates") or {}).get(key) or {}
        return d.get("value") if d.get("status") == "ok" else None

    def cl_rt(key, field):
        """comexlive 实时快照交叉核对（COMEX 期货口径，不参与评分）。"""
        cl = ex.get("comexlive") or {}
        if cl.get("status") not in {"ok", "stale"}:
            return None
        return (((cl.get("realtime") or {}).get(key) or {}).get(field))

    def tvsnap(key, field="price"):
        """TradingView 当日快照（国外主流平台，UTC 日归档；不参与评分/预警）。"""
        tv = ex.get("tv_daily_snapshot") or {}
        if tv.get("status") not in {"ok", "stale"}:
            return None
        return (((tv.get("values") or {}).get(key) or {}).get(field))

    def nyfed_rrp():
        d = ((ex.get("nyfed_rates") or {}).get("rates") or {}).get("rrp") or {}
        return d.get("value_bn") if d.get("status") == "ok" else None

    def exv_wgc_etf():
        d = (ex.get("wgc") or {}).get("global_etf") or {}
        return d.get("value") if d.get("status") == "ok" else None

    def exv_wgc_spot():
        d = (ex.get("wgc") or {}).get("spot") or {}
        return d.get("value") if d.get("status") == "ok" else None

    def exv_group(group, field, statuses=("ok", "stale")):
        d = ex.get(group) or {}
        return d.get(field) if d.get("status") in statuses else None

    def exv_lbma(field):
        d = ex.get("lbma") or {}
        return d.get(field) if d.get("status") == "ok" else None

    def blsv(sid):
        d = bv.get(sid) or {}
        return d.get("value") if raw.get("bls",{}).get("status") in {"ok","stale"} and d.get("status") in {"ok","stale"} else None

    def blsnode(sid):
        """BLS 原始节点（取环比/指数所属月份等附加字段）。"""
        d = bv.get(sid) or {}
        return d if raw.get("bls",{}).get("status") in {"ok","stale"} and d.get("status") in {"ok","stale"} else {}

    def tvv(k, f="price"):
        d = tv.get(k) or {}
        return d.get(f) if d.get("status") in {"ok","stale"} else None

    def fredv(k):
        d = fv.get(k) or {}
        return d.get("value") if d.get("status") in {"ok","stale"} else None

    def fred_staticv(sid):
        """FRED 断连序列的静态核录值（应用出口不可达时的一手源快照）。"""
        d = ex.get("fred_static") or {}
        node = d.get(sid) or {}
        return node.get("value") if d.get("status") in {"ok","stale"} and node.get("status") in {"ok","stale"} else None

    def fred_static_asof(sid):
        d = ex.get("fred_static") or {}
        return (d.get(sid) or {}).get("asof")

    def ustyv(k):
        return usty.get(k) if usty.get("status") in {"ok","stale"} else None

    def manv(k):
        d = mv.get(k) or {}
        return d.get("value")

    g = tv.get("gold_spot") or {}
    tech = g.get("tech") or {}

    ind = {
        # —— 价格与量 ——
        "gold": tvv("gold_spot"),
        "gold_chg": tvv("gold_spot", "chg_pct"),
        "comex": tvv("gold_fut"),
        "silver": tvv("silver"),
        # 52周高低缺失不借用未经核验人工值；保持实际字段来源
        "gold_high52": tech.get("high52"),
        "gold_low52": tech.get("low52"),
        "sma20": tech.get("sma20"), "sma50": tech.get("sma50"), "sma200": tech.get("sma200"),
        "ema20": tech.get("ema20"), "ema50": tech.get("ema50"),
        "rsi": tech.get("rsi"), "rsi7": tech.get("rsi7"),
        "atr": tech.get("atr"), "macd": tech.get("macd"), "macd_signal": tech.get("macd_signal"),
        "perf_w": tech.get("perf_w"), "perf_1m": tech.get("perf_1m"),
        "perf_3m": tech.get("perf_3m"), "perf_ytd": tech.get("perf_ytd"),
        "tv_recommend": tech.get("recommend_all"), "tv_recommend_ma": tech.get("recommend_ma"),
        # —— 利率 ——
        # 优先级：美国财政部每日收益率曲线（官方 CSV，日更且含 TIPS 实利率）> FRED
        "us10y": coalesce(ustyv("us10y"),fredv("DGS10")),
        "us02y": coalesce(ustyv("us02y"),fredv("DGS2")),
        "us30y": coalesce(ustyv("us30y"),fredv("DGS30")),
        "tips10": coalesce(ustyv("tips10"),fredv("DFII10")),
        "bei10": coalesce(ustyv("bei10"),fredv("T10YIE")),
        "us10y_prev5d": ustyv("us10y_prev5d"),
        "tips10_prev5d": ustyv("tips10_prev5d"),
        "yields_asof": usty.get("asof"),
        "fed_funds": coalesce(nyfed("fed_funds_target"), fredv("DFF")),
        "effr": nyfed("effr"), "obfr": nyfed("obfr"), "tgcr": nyfed("tgcr"),
        # —— 汇率 ——
        "dxy": tvv("dxy"), "dxy_chg": tvv("dxy", "chg_pct"),
        "dxy_broad": coalesce(fred_staticv("DTWEXBGS"), fredv("DTWEXBGS")), "usdcnh": tvv("usdcnh"),
        # —— 通胀就业 ——
        # CPI / 失业率优先取 BLS（一手发布方），FRED 为备份
        "cpi_yoy": coalesce(blsv("CUUR0000SA0"),fredv("CPIAUCSL")),
        "core_cpi_yoy": coalesce(blsv("CUUR0000SA0L1E"),fredv("CPILFESL")),
        # CPI 最新指数所属月份与环比：同比可能因上年同月停发而滞后，环比反映最新一期
        "cpi_mom": blsnode("CUUR0000SA0").get("mom"),
        "core_cpi_mom": blsnode("CUUR0000SA0L1E").get("mom"),
        "cpi_index_period": blsnode("CUUR0000SA0").get("index_period"),
        "cpi_yoy_asof": blsnode("CUUR0000SA0").get("asof"),
        # 核心PCE/PCE同比：BEA官方hist.xlsx一手 > FRED备份
        "pce_yoy": coalesce(exv_group("bea_core_pce", "pce_yoy"), fredv("PCEPI")),
        "core_pce_yoy": coalesce(exv_group("bea_core_pce", "core_pce_yoy"), fredv("PCEPILFE")),
        "pce_asof": exv_group("bea_core_pce", "asof"),
        "unrate": coalesce(blsv("LNS14000000"),fredv("UNRATE")),
        "payems": coalesce(fred_staticv("PAYEMS"), fredv("PAYEMS")),
        "payems_asof": fred_static_asof("PAYEMS") or (fv.get("PAYEMS") or {}).get("asof"),
        "core_pce_manual": manv("core_pce_aug"),
        # —— 财政 ——
        # 债务/GDP比：OMB/FRED季度静态核录（应用出口FRED断连）；无值时保持 None
        "debt_gdp": coalesce(fred_staticv("GFDEGDQ188S"), fredv("GFDEGDQ188S")),
        "debt_gdp_asof": fred_static_asof("GFDEGDQ188S") or (fv.get("GFDEGDQ188S") or {}).get("asof"),
        "debt_tn": coalesce(us.get("debt_total_tn"), coalesce(exv("fiscal","debt_tn"), fredv("GFDEBTN"))),
        "net_interest_tn": coalesce(exv("fiscal","net_interest_tn"), fredv("A091RC1Q027SBEA")),
        "debt_now_tn": us.get("debt_total_tn"), "avg_rate": us.get("avg_interest_rate"),
        "wti": coalesce(exv("eia_wti","wti"), fredv("DCOILWTICO")), "vix": coalesce(exv("cboe_vix","vix"), tvv("vix")),
        "vix_cboe": exv("cboe_vix","vix"), "usd_per_eur": exv("ecb_fx","usd_per_eur"),
        "ecb_fx_asof": (ex.get("ecb_fx") or {}).get("asof"),
        # —— 持仓 ——
        "cftc_net": cf.get("net"), "cftc_dd": cf.get("drawdown_pct"),
        "cftc_down_weeks": cf.get("down_weeks"), "cftc_asof": cf.get("asof"),
        "cftc_long": cf.get("long"), "cftc_short": cf.get("short"), "cftc_oi": cf.get("oi"),
        "spdr": sp.get("holding_tonnes"), "spdr_chg": sp.get("change_5_sessions"),
        "global_etf": coalesce(exv_wgc_etf(), manv("global_etf_holding")),
        # cb_monthly_t 保持中国央行语义（前端标注"非全球"）；全球央行净购金用 global_cb_monthly_t
        # 优先外汇局官方 XLSX（自动、可复算），人工核录仅作兜底
        "cb_monthly_t": coalesce(exv_group("pboc_official", "monthly_add_tonnes"),
                                 (mv.get("pboc_gold_reserve") or {}).get("monthly_add_tonnes")),
        "cb_monthly_period": coalesce(exv_group("pboc_official", "period"), exv_group("wgc_cb_monthly", "period")),
        "cb_streak": coalesce(exv_group("pboc_official", "streak_months"),
                              (mv.get("pboc_gold_reserve") or {}).get("streak_months")),
        "cb_reserve_tonnes": coalesce(exv_group("pboc_official", "value_tonnes"),
                                      (mv.get("pboc_gold_reserve") or {}).get("value_tonnes")),
        "cb_reserve_share": manv("gold_share_of_reserves"),
        # —— 政策概率（CBOT 联邦基金期货自算，三分支齐全）——
        "prob_hike": exv_group("fomc_prob", "hike"),
        "prob_hold": exv_group("fomc_prob", "hold"),
        "prob_cut": exv_group("fomc_prob", "cut"),
        "prob_hike_25": exv_group("fomc_prob", "hike_25"),
        "prob_hike_50": exv_group("fomc_prob", "hike_50"),
        "prob_cut_25": exv_group("fomc_prob", "cut_25"),
        "fomc_meeting": exv_group("fomc_prob", "meeting"),
        "fomc_implied_after": exv_group("fomc_prob", "implied_after"),
        "fomc_implied_bp": exv_group("fomc_prob", "implied_change_bp"),
        # 兼容旧字段名：指向新自算的加息概率（不再引用国内媒体转引值）
        "prob_dec_hike": exv_group("fomc_prob", "hike"),
        "prob_oct_hold": manv("fedwatch_oct_hold"),
        # 政策利率预期观察：CBOT ZQ近月联邦基金期货隐含利率（非FedWatch概率）
        "ff_implied_rate": exv_group("ff_futures", "implied_rate"),
        "ff_future_price": exv_group("ff_futures", "future_price"),
        # —— 人工核验价格 ——
        "lbma_am": coalesce(exv_lbma("am"), manv("lbma_am")), "sge_au9999": manv("sge_au9999"),
        "jewelry": manv("jewelry_price"), "recent_low": manv("recent_low"),
        "year_low": manv("year_low"), "brent": manv("brent"),
        "hy_oas":coalesce(exv_group("hy_oas_static","value"), fredv("BAMLH0A0HYM2")), "sofr":coalesce(nyfed("sofr"), fredv("SOFR")),"iorb":coalesce(nyfed("iorb"), fredv("IORB")),
        # NFCI(芝加哥联储一手) / 美联储资产负债表(H.4.1一手)，优先于已退出的FRED
        "nfci": coalesce(exv_group("chicago_nfci", "nfci"), fredv("NFCI")),
        "nfci_credit": exv_group("chicago_nfci", "credit"),
        "nfci_risk": exv_group("chicago_nfci", "risk"),
        "fed_balance": coalesce(exv_group("fed_balance", "total_assets_mn"), fredv("WALCL")),
        "fed_balance_tn": exv_group("fed_balance", "total_assets_tn"),
        # RRP 逆回购余额（十亿美元）：FRED RRPONTSYD 断连时回退纽约联储一手操作结果
        "rrp": coalesce(fredv("RRPONTSYD"), nyfed_rrp()),
        "rrp_bn": nyfed_rrp(), "wgc_spot": exv_wgc_spot(),
        "cftc_up_weeks":cf.get("up_weeks"), "cftc_net_oi_pct":cf.get("net_oi_pct"),
        "spdr_change_basis":sp.get("change_basis"),
        "pce_surprise": coalesce(exv_group("pce_surprise_static", "value"), None),
        "global_cb_monthly_t": coalesce(exv_group("wgc_cb_monthly", "value"), None),
        # —— 跨市场比价（零新增数据源，均由已核验价格派生；分母缺失/非正置 None）——
        "gold_silver_ratio": (_safe_ratio(tvv("gold_spot"), tvv("silver"))),
        "gold_oil_ratio": (_safe_ratio(tvv("gold_spot"), coalesce(exv("eia_wti","wti"), fredv("DCOILWTICO")))),
        # —— 期限溢价（ACM模型估算静态快照；慢变量参考，不参与评分）——
        "term_premium": exv_group("term_premium_static", "value"),
        "term_premium_prev": exv_group("term_premium_static", "prev"),
        "term_premium_asof": exv_group("term_premium_static", "asof"),
        "risk_neutral_rate": exv_group("term_premium_static", "risk_neutral_rate"),
        "risk_neutral_prev": exv_group("term_premium_static", "risk_neutral_prev"),
        # —— comexlive COMEX 期货实时快照（交叉核对，不参与评分/预警）——
        "cl_comex": cl_rt("comex", "price"),
        "cl_comex_chg": cl_rt("comex", "change_pct"),
        "cl_wti_fut": cl_rt("wti_fut", "price"),
        "cl_brent_fut": cl_rt("brent_fut", "price"),
        # —— comexlive 扩展期货品种（替代 Investing 禁用接口的补充覆盖，交叉核对、不评分）——
        "cl_silver_fut": cl_rt("silver_fut", "price"),
        "cl_copper_fut": cl_rt("copper_fut", "price"),
        "cl_platinum_fut": cl_rt("platinum_fut", "price"),
        "cl_palladium_fut": cl_rt("palladium_fut", "price"),
        "cl_natgas_fut": cl_rt("natgas_fut", "price"),
        "cl_gasoline_fut": cl_rt("gasoline_fut", "price"),
        # —— TradingView 当日快照（国外主流平台，UTC 日归档；抓取快照非收盘，不参与评分/预警）——
        "tvsnap_date": (ex.get("tv_daily_snapshot") or {}).get("utc_date"),
        "tvsnap_gold": tvsnap("gold_spot"),
        "tvsnap_gold_fut": tvsnap("gold_fut"),
        "tvsnap_dxy": tvsnap("dxy"),
        "tvsnap_us10y": tvsnap("us10y"),
        "tvsnap_wti": tvsnap("wti"),
        "tvsnap_brent": tvsnap("brent"),
    }
    return ind


# ---------------------------------------------------------------------------
# 七个维度
# ---------------------------------------------------------------------------
def score_monetary(i):
    r, p = i.get("tips10"), i.get("prob_dec_hike")
    if r is None:
        return None, "TIPS 实际收益率缺失"
    s1 = clamp(100 - r * 29)                       # 实利率 0%→100 分，3.45%→0 分
    if p is None:
        return round(s1, 1), f"实利率 {r:.2f}% → {s1:.0f} 分（缺加息概率，按实利率单因子）"
    s2 = clamp(100 - p)                            # 加息概率 0%→100 分，100%→0 分
    v = 0.7 * s1 + 0.3 * s2
    return round(v, 1), (f"实利率 {r:.2f}% → {s1:.0f} 分（权重 70%）＋ 下一会议加息概率 "
                         f"{p:.1f}% → {s2:.0f} 分（权重 30%）")


def score_usd(i):
    d, chg = i.get("dxy"), i.get("dxy_chg")
    if d is None:
        return None, "美元指数缺失"
    v = clamp(100 - (d - 96.2) * 12)               # DXY 96.2→100 分，104.5→0 分
    note = f"DXY {d:.2f} → 基准 {v:.0f} 分"
    if chg is not None:
        if chg > 0.3:
            v = clamp(v - 3); note += f"，日涨 {chg:+.2f}% 动量扣分 −3"
        elif chg < -0.3:
            v = clamp(v + 3); note += f"，日跌 {chg:+.2f}% 动量加分 +3"
        else:
            note += f"，日变动 {chg:+.2f}% 未触发动量修正"
    return round(v, 1), note


def score_centralbank(i):
    t=i.get("global_cb_monthly_t")
    if t is None:
        return None, "全球官方净需求缺失；中国单一央行观察不能代替全球需求，储备占比缺口不直接加分"
    return round(clamp(50+t*.25),1), f"全球月度官方净需求 {t:+.1f} 吨；启发式慢变量，不能抵消短期破位"


def score_flows(i):
    net, dd, dw = i.get("cftc_net"), i.get("cftc_dd"), i.get("cftc_down_weeks")
    spdr, spdr_chg = i.get("spdr"), i.get("spdr_chg")
    parts, notes = [], []
    if net is not None and dd is not None:
        ratio=i.get("cftc_net_oi_pct")
        s1 = clamp(50 + dd * 1.2)                  # 距峰值回撤 −17.9% → 28.5 分
        note1 = f"CFTC 净多头 {net:,} 手，距峰值 {dd:+.1f}% → {s1:.0f} 分"
        if dw and dw >= 4:
            s1 = clamp(s1 - 5)
            note1 += f"；连降 {dw} 周额外扣分 −5"
        parts.append((s1, 0.55)); notes.append(note1)
    if spdr is not None:
        s2 = clamp(50 + (spdr - 1000) * 0.35)
        note2 = f"SPDR {spdr:.2f} 吨 → {s2:.0f} 分"
        if spdr_chg:
            s2 = clamp(s2 + clamp(spdr_chg * 0.45, -12, 12))
            note2 += f"；同观察窗口 {spdr_chg:+.1f} 吨修正后 {s2:.0f} 分"
        parts.append((s2, 0.45)); notes.append(note2)
    if not parts:
        return None, "持仓数据缺失"
    tw = sum(w for _, w in parts)
    v = sum(s * w for s, w in parts) / tw
    return round(v, 1), " ＋ ".join(notes) + f"（归一化权重 {tw:.2f}）"


def score_inflation(i):
    pce=i.get("core_pce_yoy")
    if pce is None: pce=i.get("core_pce_manual")
    if pce is None: return None,"核心PCE合格观察期缺失"
    r,prev=i.get("tips10"),i.get("tips10_prev5d")
    if r is None or prev is None: return 50.0,f"核心PCE {pce:.2f}%；缺实际利率传导，不作确定方向"
    if r>prev:
        v=clamp(50-max(pce-2,0)*12)
        return round(v,1),f"核心PCE {pce:.2f}%且实际利率较5观察日前上升；机会成本通道赋条件性压力，不等于超预期"
    if r<prev:
        v=clamp(50+max(pce-2,0)*6,50,65)
        return round(v,1),f"核心PCE {pce:.2f}%且实际利率回落；条件性通胀对冲分支，须资金流/价格再确认"
    return 50.0,f"核心PCE {pce:.2f}%；实际利率无变化，传导中性"


def score_sovereign(i):
    g=i.get("debt_gdp")
    if g is None: return None,"债务/GDP未取得合格观察期；财政压力不等于即时利多"
    r,p=i.get("tips10"),i.get("tips10_prev5d")
    if r is None or p is None: return 50.0,f"债务/GDP {g:.1f}%；缺实际利率传导证据，方向中性"
    if r>=p: return 50.0,f"债务/GDP {g:.1f}%；实际利率未回落，财政存量不直接赋利多"
    v=clamp(50+max(g-100,0)*.3,50,65)
    return round(v,1),f"债务/GDP {g:.1f}%且实际利率回落，条件性慢变量加分；不意味着政策被迫转向"


def score_technical(i):
    p, lo, hi = i.get("gold"), i.get("gold_low52"), i.get("gold_high52")
    mom = i.get("perf_w")
    if p is None or lo is None or hi is None or hi <= lo:
        return None, "价格或 52 周区间缺失"
    pos = (p - lo) / (hi - lo) * 100
    if mom is None:
        return None,"周动量缺失，不按0填充"
    mom_s = clamp(50 + mom * 8)             # 周变动 −3.2% → 24.4 分
    v = clamp(20 + pos * 0.6 + mom_s * 0.5)
    note = (f"现价处于 52 周区间 {pos:.1f}% 分位 → {pos*0.6:.1f} 分；"
            f"周动量 {mom:+.2f}% → {mom_s:.0f} 分（权重 0.5）")
    rsi = i.get("rsi")
    if rsi is not None:
        note += f"；RSI14 {rsi:.1f}"
    return round(v, 1), note


SCORERS = {
    "monetary": score_monetary, "usd": score_usd, "centralbank": score_centralbank,
    "flows": score_flows, "inflation": score_inflation,
    "sovereign": score_sovereign, "technical": score_technical,
}


def compute_score(i):
    dims, tw = [], 0.0
    for d in DIMENSIONS:
        fn = SCORERS[d["key"]]
        try:
            v, note = fn(i)
        except Exception as e:
            v, note = None, f"计算异常：{e}"
        if v is None:
            dims.append({**d, "score": None, "note": note, "active": False})
            continue
        tw += d["weight"]
        dims.append({**d, "score": v, "note": note, "active": True,
                     "contrib": round(v * d["weight"], 2)})
    for d in dims:
        if d["active"]:
            d["norm_weight"] = round(d["weight"] / tw, 4)
            d["contrib"] = round(d["score"] * d["weight"] / tw, 2)
    total = round(sum(d["contrib"] for d in dims if d["active"]), 1) if tw else None
    if total is None:
        verdict,tone="数据不足","unknown"
    elif total >= 62:
        verdict, tone = "偏多", "bull"
    elif total >= 55:
        verdict, tone = "中性偏多", "bull-lean"
    elif total >= 45:
        verdict, tone = "中性均衡", "neutral"
    elif total >= 38:
        verdict, tone = "中性偏空", "bear-lean"
    else:
        verdict, tone = "偏空", "bear"
    if tw and tw<.7: verdict="局部"+verdict+"（覆盖不足）"
    return {"total": total, "verdict": verdict, "tone": tone,
            "dims": dims, "coverage": round(tw, 4),
            "actionable":tw>=.7, "note":"规则分不是概率。少于70%原权重覆盖时仅作局部研究，不据此执行方向动作。"}


# ---------------------------------------------------------------------------
# 反转预警引擎
# ---------------------------------------------------------------------------
def build_alerts(i, quality=None, raw=None):
    return monitoring.build_alerts(i,quality or {},raw or {})


# ---------------------------------------------------------------------------
# 情景推演
# ---------------------------------------------------------------------------
SCENARIOS = [
    {"id":"A","name":"实际利率/美元压力持续","prob":1,"low_ratio":.82,"high_ratio":.96,"mid_ratio":.89,"tone":"bear",
     "trigger":"实际利率与美元同向上行，ETF/杠杆资金减仓，价格破位确认",
     "logic":"金融锚压力＋资金撤离先于慢变量托底；压力区间是假设，非校准预测"},
    {"id":"B","name":"双锚拉锯震荡","prob":1,"low_ratio":.95,"high_ratio":1.05,"mid_ratio":1.0,"tone":"neutral",
     "trigger":"实际利率/美元未同向共振，买卖资金相互抵消",
     "logic":"以当前价为研究基准；没有共振不等于低风险"},
    {"id":"C","name":"宏观＋资金＋价格修复","prob":1,"low_ratio":1.05,"high_ratio":1.20,"mid_ratio":1.125,"tone":"bull",
     "trigger":"实际利率回落、资金净流入与日线修复形成独立确认；流动性不挤压",
     "logic":"避险与流动性必须区分，债务规模或单一央行购金不能独自推出转向"},
]


def scenario_weighted(probs=None,spot=None):
    probs={} if probs is None else probs
    if not isinstance(probs,dict): raise ValueError("权重必须为对象")
    allowed={s["id"] for s in SCENARIOS}
    if set(probs)-allowed: raise ValueError("不支持的情景键")
    vals={s["id"]:probs.get(s["id"],s["prob"]) for s in SCENARIOS}
    for value in vals.values():
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not 0<=value<=100:
            raise ValueError("各权重必须是0至100的有限数")
    total=sum(vals.values())
    if total<=0: raise ValueError("情景权重不可全部为零")
    price_ok=isinstance(spot,(int,float)) and not isinstance(spot,bool) and math.isfinite(spot) and spot>0
    out=[]
    for s in SCENARIOS:
        pr=vals[s["id"]]/total
        out.append({**s,"prob":vals[s["id"]],"eff_prob":round(pr*100,4),
                    "low":round(spot*s["low_ratio"],2) if price_ok else None,
                    "high":round(spot*s["high_ratio"],2) if price_ok else None,
                    "mid":round(spot*s["mid_ratio"],2) if price_ok else None,
                    "contrib":spot*s["mid_ratio"]*pr if price_ok else None})
    return {"rows":out,"target":round(sum(r["contrib"] for r in out),2) if price_ok else None,
            "reference_spot":spot if price_ok else None,"basis":"用户研究权重；默认等权主观先验，不是市场概率或回测预测",
            "horizon":"3–6个月假设压力区间，未校准，不作为执行依据"}


def build_fomc(raw,i):
    p=raw.get("policy",{}) or {}
    fp=(raw.get("extra") or {}).get("fomc_prob") or {}
    ok = fp.get("status")=="ok"
    next_day=i.get("fomc_meeting") or p.get("next_meeting_end")
    hike,hold,cut=i.get("prob_hike"),i.get("prob_hold"),i.get("prob_cut")
    implied=i.get("fomc_implied_after"); bp=i.get("fomc_implied_bp")
    h25,h50,c25=i.get("prob_hike_25"),i.get("prob_hike_50"),i.get("prob_cut_25")
    src="CBOT 联邦基金期货(ZQ)自算" if ok else "无合格市场概率"

    def _fmt(v):
        return f"{v:.1f}%" if isinstance(v,(int,float)) else "未知"

    detail_tail=(f"隐含会议后利率 {implied:.3f}%（较当前 {bp:+.1f}bp），"
                 f"按 25bp 网格插值。来源为 CBOT ZQ 合约自算，非引用 CME 页面、非国内媒体转引。"
                 ) if ok and isinstance(implied,(int,float)) and isinstance(bp,(int,float)) else \
                (fp.get("error") or "缺有效市场概率时显示未知，不以单一幅度反推整体。")

    return [
        {"id":"F1","label":"下一会议：加息","prob":hike,"market":hike,
         "range":"先观察实际利率与美元反应","tone":"bear",
         "detail":(f"{src}：整体加息 {_fmt(hike)}（其中 25bp {_fmt(h25)}、50bp {_fmt(h50)}）。"+detail_tail)
                  if hike is not None else f"会议结束日 {next_day or '待官方核验'}；{detail_tail}"},
        {"id":"F2","label":"下一会议：维持","prob":hold,"market":hold,
         "range":"鹰派/中性措辞需原文核验","tone":"neutral",
         "detail":(f"{src}：维持不变 {_fmt(hold)}。三分支概率由同一组期货合约一次性导出，合计为 100%。")
                  if hold is not None else "维持概率缺失，显示未知；不从加息分支反推。"},
        {"id":"F3","label":"下一会议：降息","prob":cut,"market":cut,
         "range":"政策宽松 vs 流动性危机区分","tone":"bull",
         "detail":(f"{src}：整体降息 {_fmt(cut)}（其中 25bp {_fmt(c25)}）。降息通常减机会成本，"
                   "但危机初期美元挤压可压制黄金。")
                  if cut is not None else f"会议结束日 {next_day or '待官方核验'}；缺合格降息概率来源，显示未知。"},
    ]


def build_levels(i):
    """技术位阶梯：全部使用 TradingView 实时均线与 52 周区间，不写死数字。"""
    p = i.get("gold")
    rows = []
    for name, v, kind in [
        ("52 周高点", i.get("gold_high52"), "res"),
        ("SMA200 长期趋势线", i.get("sma200"), "res"),
        ("SMA50", i.get("sma50"), "res"),
        ("EMA50", i.get("ema50"), "res"),
        ("EMA20", i.get("ema20"), "res"),
        ("SMA20", i.get("sma20"), "res"),
        ("心理关口", 4000.0, "mid"),
        ("近期盘中低点", i.get("recent_low"), "sup"),
        ("年内低点", i.get("year_low"), "sup"),
        ("52 周低点", i.get("gold_low52"), "sup"),
    ]:
        if v is None:
            continue
        dist = (v / p - 1) * 100 if p else None
        kind="res" if p and v>p else "sup" if p and v<p else "mid"
        rows.append({"name": name, "level": round(v, 2), "kind": kind,
                     "dist_pct": round(dist, 2) if dist is not None else None})
    # 按类型排序：阻力从高到低、支撑从高到低
    res = sorted([r for r in rows if r["kind"] == "res"], key=lambda x: -x["level"])
    sup = sorted([r for r in rows if r["kind"] == "sup"], key=lambda x: -x["level"])
    return {"resistance": res, "support": sup, "spot": p}


def build_tech_ratings(indicators, raw):
    """技术综合评级独立板块：国内外主流平台的技术信号快照。

    与机构观点严格分开——这是平台算法给出的买卖信号，不是机构目标价。
    数据源为核录快照（data/tech_ratings.json），带平台、标的、评级、
    URL、抓取时刻与口径说明；缺失/失败不编造、不冒充实时接口。
    """
    import json as _json
    from pathlib import Path as _Path
    out = []
    captured = None
    try:
        p = _Path(__file__).parent / "data" / "tech_ratings.json"
        if p.exists():
            snap = _json.loads(p.read_text(encoding="utf-8"))
            captured = snap.get("captured_at")
            for r in snap.get("ratings", []):
                if not isinstance(r, dict) or not r.get("target"):
                    continue
                out.append({
                    "platform": r.get("platform", ""),
                    "target": r.get("target", ""),
                    "category": r.get("category", ""),
                    "symbol": r.get("symbol", ""),
                    "rating": r.get("rating", ""),
                    "stance": ("偏多" if str(r.get("rating", "")).startswith(("买入", "强力买入"))
                               else "偏空" if str(r.get("rating", "")).startswith(("卖出", "强力卖出"))
                               else "中性"),
                    "score": r.get("score"),
                    "ma_score": r.get("ma_score"),
                    "osc_score": r.get("osc_score"),
                    "last": r.get("last"),
                    "chg_pct": r.get("chg_pct"),
                    "url": r.get("url", ""),
                    "asof": r.get("asof"),
                    "basis": r.get("basis", ""),
                })
    except Exception:
        pass
    # 若快照不可用，退化为实时 TradingView 综合信号一条（仍诚实标注单源）
    if not out and indicators.get("tv_recommend") is not None:
        v = indicators["tv_recommend"]
        out.append({"platform": "TradingView", "target": "现货黄金 XAU/USD",
                    "category": "国际现货金", "symbol": "OANDA:XAUUSD",
                    "rating": "买入" if v > 0.1 else "卖出" if v < -0.1 else "中性",
                    "stance": "偏多" if v > 0.1 else "偏空" if v < -0.1 else "中性",
                    "score": round(v, 3), "ma_score": indicators.get("tv_recommend_ma"),
                    "osc_score": None, "last": indicators.get("gold"), "chg_pct": None,
                    "url": "https://www.tradingview.com/symbols/OANDA-XAUUSD/technicals/",
                    "asof": raw.get("collected_at"),
                    "basis": "技术评级快照暂不可用，退化为TradingView单一综合信号；非机构目标价"})
    return out, captured


def build_all(raw):
    i=build_indicators(raw)
    quality=monitoring.admit_indicators(i,raw)
    sc=compute_score(i)
    al=build_alerts(i,quality,raw)
    import historical
    compare=historical.build_compare(raw)
    views=monitoring.verified_views(raw)
    tech_ratings, tech_captured_at=build_tech_ratings(i,raw)
    hist = raw.get("history", {}) or {}
    mv = (raw.get("manual",{}).get("values",{}) or {}).get("items",{}) or {}
    hist_records = hist.get("records", {}) or {}
    hist_src = {
        "status": "ok" if hist.get("status") == "ok" and len(hist_records.get("gold") or []) >= 21 else "partial",
        "asof": (hist_records.get("gold") or [{}])[-1].get("date") if hist_records.get("gold") else None,
        "source": "Investing.com XAU/USD 源页核录 + 新浪XAU/东财DXY动态补齐（非自动在线接口）",
        "url": "https://www.investing.com/currencies/xau-usd-historical-data",
        "note": f"黄金{len(hist_records.get('gold') or [])}日/美元{len(hist_records.get('dxy') or [])}日已完成交易日日线；供EMA20/前20日低点/周线/美元动量判定；供应商日界未核验。",
    }
    pboc=(mv.get("pboc_gold_reserve") or {})
    pboc_src={
        "status":"ok" if pboc.get("verification_status")=="verified" else "pending",
        "asof":pboc.get("asof"),"source":pboc.get("source"),"url":pboc.get("url"),
        "note":pboc.get("note",""),
    }
    def _hist_src(key, min_n, source, url, note):
        recs = hist_records.get(key) or []
        return {"status": "ok" if hist.get("status") == "ok" and len(recs) >= min_n else "partial",
                "asof": recs[-1].get("date") if recs else None, "source": source, "url": url,
                "note": note + f"（{len(recs)}条）"}
    hist_comex_src = _hist_src("comex", 20, "Investing.com 源页核录（COMEX期金GC1!连续合约）",
        "https://www.investing.com/commodities/gold-historical-data",
        "COMEX黄金期货日Price核录，非交易所结算价、日界未核验")
    hist_spdr_src = _hist_src("spdr", 20, "SPDR Gold Shares 官方档案（日度吨数，官方T+1未发布日由1trader聚合补）",
        "https://api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en",
        "官方档案 `Tonnes of Gold` 列逐日吨数；档案无逐条上线时刻，仅作日度对照；完整历史再分发须权利方许可")
    hist_spdr_src["crosscheck"] = ((hist.get("sources") or {}).get("spdr_hist") or {}).get("detail")
    hist_cftc_src = _hist_src("cftc_net", 8, "CFTC 官方周度持仓报告（Legacy 仅期货088691）",
        "https://www.cftc.gov/MarketReports/CommitmentsofTraders/index.htm",
        "官方周报净多，按官方发布日历时刻判定该日17点前已发布的最近一期")
    hist_brent_src = _hist_src("brent", 10, "U.S. EIA · Europe Brent Spot Price FOB（官方XLSX核录）",
        "https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls",
        "EIA官方Brent现货日度；未发布日保持缺失")
    hist_wti_src = _hist_src("wti", 10, "U.S. EIA · WTI Spot Price FOB（官方XLSX核录）",
        "https://www.eia.gov/dnav/pet/hist_xls/RWTCd.xls",
        "EIA官方WTI现货日度；未发布日保持缺失、不用期货冒充")
    hist_dxy_src = _hist_src("dxy", 20, "Investing.com US Dollar Index Futures(DX·ICE)源页核录 + 东财即期 + TradingView 兜底",
        "https://www.investing.com/currencies/us-dollar-index-historical-data",
        "美元指数期货连续、非即期DXY基准；即期口径另由东财100.UDI补齐，东财断连时由 TradingView TVC:DXY 即期指数兜底")
    tv_src = _hist_src("dxy", 5, "TradingView Scanner（scanner.tradingview.com/global/scan）",
        "https://www.tradingview.com/markets/",
        "最近3根日线 bar 兜底：TVC:DXY/US02Y/US10Y/US30Y 补东财断连缺口；日期由 TVC:GOLD 锚定，同日核对后才写入")
    tv_src["anchor"] = ((hist.get("sources") or {}).get("tv_hist") or {}).get("anchor")
    tv_src["detail"] = ((hist.get("sources") or {}).get("tv_hist") or {}).get("detail")
    tv_src["not_covered"] = ((hist.get("sources") or {}).get("tv_hist") or {}).get("not_covered")
    tv_src["added"] = ((hist.get("sources") or {}).get("tv_hist") or {}).get("added")
    hist_wgc_src = _hist_src("wgc_gold", 20, "世界黄金协会 WGC · fsapi 官方日度 LBMA PM 定盘价",
        "https://www.gold.org/goldhub/data/gold-prices",
        "15:00伦敦PM定盘价，官方基准价；非纽约17点收盘、非现货连续报价，与现货/期货分列")
    hist_wti_fut_src = _hist_src("wti_fut", 20, "Investing.com WTI Crude Oil Futures(CL·CME)源页核录 + Trading Economics CL1:COM 补新日期",
        "https://www.investing.com/commodities/crude-oil-historical-data",
        "WTI期货连续、与EIA现货分列，口径不混；滚动窗口新日期由 Trading Economics 期货日线补齐（同日与核录差≤0.31%）")
    hist_brent_fut_src = _hist_src("brent_fut", 20, "Investing.com Brent Oil Futures(LCO·ICE)源页核录 + Trading Economics CO1:COM 补新日期",
        "https://www.investing.com/commodities/brent-oil-historical-data",
        "Brent期货连续、与EIA现货分列，口径不混；滚动窗口新日期由 Trading Economics 期货日线补齐（同日与核录完全一致）")
    te_src = _hist_src("wti_fut", 5, "Trading Economics 图表数据（charts-api.tradingeconomics.com/markets）",
        "https://zh.tradingeconomics.com/commodity/crude-oil",
        "日线带真实日期、覆盖约1年：CL1:COM(WTI期货)/CO1:COM(Brent期货)/DXY:CUR(即期指数)；只写期货与即期指数列，不写EIA现货列")
    te_detail = (hist.get("sources") or {}).get("te_hist") or {}
    te_src["added"] = te_detail.get("added")
    te_src["same_day"] = te_detail.get("same_day")
    te_src["not_covered"] = te_detail.get("not_covered")
    te_src["window"] = te_detail.get("window")
    return {"indicators":i,"score":sc,"alerts":al,"levels":build_levels(i),
            "scenarios":scenario_weighted(spot=i.get("gold")),"fomc":build_fomc(raw,i),
            "compare":compare,"collected_at":raw.get("collected_at"),"quality":quality,
            "transmission":monitoring.build_transmission(i,raw,al,sc),
            "policy":raw.get("policy",{}),"sources":dict({k:raw.get(k,{}) for k in ["tv","fred","cftc","ust","usty","bls","manual","media","policy","spdr"]},
             **{"src_"+k:v for k,v in (raw.get("extra") or {}).items() if isinstance(v,dict)},
             src_history_gold=hist_src,src_pboc_gold=pboc_src,
             src_history_comex=hist_comex_src,src_history_wgc=hist_wgc_src,src_history_spdr=hist_spdr_src,
             src_history_cftc=hist_cftc_src,src_history_brent=hist_brent_src,
             src_history_wti=hist_wti_src,src_history_dxy=hist_dxy_src,
             src_history_wti_fut=hist_wti_fut_src,src_history_brent_fut=hist_brent_fut_src,
             src_history_tv=tv_src,src_history_te=te_src),
            "retired":raw.get("retired",[]),"views":views,
            "views_note":"机构观点为准入允许域名(11家财经媒体)的公开原文，逐条带URL与发布日期核验、含华尔街投行与国内主要券商，仅为信息摘要非投资建议；分歧如实呈现(看多/看空并存)，不按媒体名洗白旧值，旧无出处观点已退出。平台技术信号已拆分为独立的「技术综合评级」板块，不混入机构观点。",
            "tech_ratings":tech_ratings,"tech_ratings_captured_at":tech_captured_at,
            "tech_ratings_note":"技术综合评级为国内外主流平台算法信号快照(TradingView Scanner Recommend/Investing技术摘要)，覆盖黄金及驱动资产；买入/卖出为技术信号方向、涨红跌绿仅表示数值变化，非机构目标价、非投资建议。快照带平台、标的、URL与抓取时刻，不冒充实时接口、失败不编造。",
            "manual_verified_at":raw.get("manual",{}).get("values",{}).get("verified_at",""),
            "manual_items":raw.get("manual",{}).get("values",{}).get("items",{})}
