# -*- coding: utf-8 -*-
"""
黄金实时监控与反转预警系统 —— 数据采集层

数据源分级：
  A 类 · 专业行情平台、自动实时   : TradingView Scanner（用户指定源）
  A 类 · 官方一手、自动日/周更 : FRED(圣路易斯联储) / CFTC / US Treasury fiscaldata
  B 类 · 官方一手、人工核验   : LBMA 定盘价 / 人民银行·外汇局 / 世界黄金协会 / CME FedWatch / 上金所 / SPDR
  X 类 · 已剔除（连通性失败） : 见 RETIRED_SOURCES，不进入任何计算链路

设计原则：任何数据源失效时，返回 status='failed' 且不写脏值，前端标记为「已剔除」。
"""
import csv
import math
import calendar
import io
import json
import os
import time
import zipfile
import urllib.parse
import threading
import re
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout

import requests
import source_registry

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(ROOT, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# ---------------------------------------------------------------------------
# 已剔除数据源（直连实测失败，按用户要求"数据源如果无效，及时删除"处置）
# 保留在此仅用于前端「口径与失效说明」披露，绝不参与计算
# ---------------------------------------------------------------------------
RETIRED_SOURCES = [
    {"name": "Investing.com 历史自动接口", "code": "HTTP 403",
     "note": "自动请求失效；已核录的六日历史证据保留出处，不再后台重取"},
    {"name": "Bloomberg", "code": "HTTP 403 反机器人页",
     "note": "无授权接口，不可读原文不进入观点或行情计算"},
    {"name": "Reuters", "code": "HTTP 401",
     "note": "入口需授权且不可读；不冒充实时观点源"},
    {"name": "WSJ", "code": "HTTP 401",
     "note": "入口需授权且不可读；不冒充实时观点源"},
    {"name": "中证网旧财经栏目 /xwzx/hg/", "code": "HTTP 403",
     "note": "旧栏目失效；中证网首页已恢复可达，观点须逐条原文核验"},
    {"name": "LBMA 官方定盘价 JSON (prices.lbma.org.uk)", "code": "HTTP 403 Cloudflare",
     "note": "直连被拦截，仅保留人工核录审计，不参与计算"},
    {"name": "CME FedWatch 加息概率 (cmegroup.com)", "code": "HTTP 403 Cloudflare",
     "note": "无法自动抓取，且旧概率已过期，不参与计算"},
    {"name": "上海黄金交易所 (sge.com.cn)", "code": "连接超时 HTTP 000",
     "note": "境内站点直连不可达，旧快照不进入计算"},
    {"name": "Stooq XAUUSD CSV", "code": "HTTP 404",
     "note": "第三方且端点失效，剔除"},
    {"name": "FRED 官方 API (需 api_key)", "code": "HTTP 400",
     "note": "无密钥；改用 FRED 公开 CSV 端点"},
]


# ---------------------------------------------------------------------------
# 缓存
# ---------------------------------------------------------------------------
_CACHE_LOCK = threading.RLock()
# 东方财富（push2his）对并发/高频请求敏感，会直接 RemoteDisconnected。
# broker_hist（171 系列美债）与 spot_history（100.UDI 美元指数）共用此锁，
# 保证同一时刻只有一个东财请求在途，避免互相加剧限流。
EM_LOCK = threading.Lock()

def _cache_get(key):
    p = os.path.join(CACHE_DIR, key + ".json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _cache_set(key, val):
    p = os.path.join(CACHE_DIR, key + ".json")
    try:
        with _CACHE_LOCK:
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(val, f, ensure_ascii=False, allow_nan=False)
            os.replace(tmp, p)
    except Exception:
        pass


def cached(key, ttl, fn, force=False, allow_refresh=True):
    """
    带 TTL 的缓存包装。
    allow_refresh=True  → 缓存在请求路径内过期即刷新（仅用于秒级源，如 TradingView）；
    allow_refresh=False → 请求路径内只读缓存，过期仅标记 stale，刷新交给后台线程（慢源：FRED/CFTC/Treasury）。
    """
    hit = _cache_get(key)
    now = time.time()
    if not force and hit and hit.get("status") == "ok":
        age = now - hit.get("_ts", 0)
        if age < ttl:
            return dict(hit, _from_cache=True, _age_sec=round(age, 1))
    if not allow_refresh and not force:
        if hit:
            return dict(hit, status="stale", _from_cache=True, _stale=True,
                        _age_sec=round(now-hit.get("_ts",0),1),
                        _age_min=round((now-hit.get("_ts",0))/60,1))
        return {"status":"pending", "error":"等待后台首次采集；请求线程不抓取慢源"}
    try:
        val = dict(fn(), _ts=now, _from_cache=False)
        if val.get("status") == "ok":
            _cache_set(key, val)
        elif hit:
            val = dict(hit, status="stale", _stale=True, _from_cache=True,
                       error=val.get("error", "本次刷新失败，保留上次观测但限制准入"))
        return val
    except Exception as e:
        if hit:
            return dict(hit, status="stale", _stale=True, _from_cache=True, error=str(e)[:200])
        return {"status": "failed", "error": str(e)[:200], "_ts": now}


# ---------------------------------------------------------------------------
# A 类：TradingView Scanner（用户指定源，实时流式）
# ---------------------------------------------------------------------------
TV_SYMBOLS = {
    # 贵金属 / 金属
    "gold_spot":   ("OANDA:XAUUSD",   "伦敦现货金 XAU/USD",    "USD/oz", 2),
    "gold_fut":    ("COMEX:GC1!",     "COMEX 主力期金",        "USD/oz", 2),
    "silver":      ("TVC:SILVER",     "现货白银 XAG/USD",       "USD/oz", 3),
    "copper":      ("COMEX:HG1!",     "COMEX 铜",              "USD/lb", 4),
    "platinum":    ("NYMEX:PL1!",     "铂金",                  "USD/oz", 2),
    "palladium":   ("NYMEX:PA1!",     "钯金",                  "USD/oz", 2),
    "shfe_gold":   ("SHFE:AU1!",      "上期所沪金主连",         "CNY/g",  2),
    # 能源
    "wti":         ("NYMEX:CL1!",     "WTI 原油",              "USD/bbl", 2),
    "natgas":      ("NYMEX:NG1!",     "天然气",                "USD/MMBtu", 3),
    # 利率 / 美元 / 波动率
    "dxy":         ("TVC:DXY",        "美元指数 DXY",           "点",     2),
    "us10y":       ("TVC:US10Y",      "10年期美债收益率",       "%",      3),
    "us02y":       ("TVC:US02Y",      "2年期美债收益率",        "%",      3),
    "us30y":       ("TVC:US30Y",      "30年期美债收益率",       "%",      3),
    "vix":         ("TVC:VIX",        "VIX 恐慌指数",           "点",     2),
    # 外汇
    "usdcnh":      ("FX_IDC:USDCNH",  "离岸人民币 USD/CNH",     "CNH",    4),
    "eurusd":      ("FX_IDC:EURUSD",  "欧元/美元 EUR/USD",      "USD",    5),
    "usdjpy":      ("FX_IDC:USDJPY",  "美元/日元 USD/JPY",      "JPY",    3),
    "gbpusd":      ("FX_IDC:GBPUSD",  "英镑/美元 GBP/USD",      "USD",    5),
    # 股指
    "sp500":       ("SP:SPX",         "标普500指数",            "点",     2),
    "nasdaq100":   ("NASDAQ:NDX",     "纳斯达克100指数",        "点",     2),
    "nikkei225":   ("TVC:NI225",      "日经225指数",            "点",     2),
    "hangseng":    ("HSI:HSI",        "恒生指数",              "点",     2),
    "hstech":      ("HSI:HSTECH",     "恒生科技指数",           "点",     2),
    "shanghai":    ("SSE:000001",     "上证指数",              "点",     2),
    "csi300":      ("SSE:000300",     "沪深300指数",            "点",     2),
    # 数字资产
    "btc":         ("BINANCE:BTCUSDT", "比特币 BTC/USD",        "USD",    2),
    "eth":         ("BINANCE:ETHUSDT", "以太坊 ETH/USD",        "USD",    2),
}


TV_BASE_FIELDS = "close,change,open,high,low,update_mode"
# 现货金额外拉取技术指标，用于技术位阶梯与超卖判定（全部来自 TradingView 官方计算）
TV_TECH_FIELDS = ("price_52_week_high,price_52_week_low,SMA20,SMA50,SMA200,EMA20,EMA50,"
                  "RSI,RSI7,ATR,MACD.macd,MACD.signal,Perf.W,Perf.1M,Perf.3M,Perf.YTD,"
                  "Recommend.All,Recommend.MA,volume")


def _tv_one(sym, fields=TV_BASE_FIELDS):
    url = ("https://scanner.tradingview.com/symbol?symbol="
           + urllib.parse.quote(sym, safe="") + "&fields=" + fields)
    r = requests.get(url, headers={"User-Agent": UA}, timeout=15)
    r.raise_for_status()
    return r.json()


def _f(d, k):
    v = d.get(k)
    try:
        import math
        return round(float(v), 4) if v is not None and math.isfinite(float(v)) else None
    except (TypeError, ValueError):
        return None


def fetch_tradingview():
    """返回实时行情。任一符号失败不影响其余符号。"""
    def run():
        out, ok, failed = {}, 0, []
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {}
            for k, s in TV_SYMBOLS.items():
                f = TV_BASE_FIELDS + ("," + TV_TECH_FIELDS if k == "gold_spot" else "")
                futs[k] = ex.submit(_tv_one, s[0], f)
            for k, fu in futs.items():
                sym, name, unit, dp = TV_SYMBOLS[k]
                try:
                    d = fu.result()
                    if not isinstance(d, dict) or "close" not in d:
                        raise ValueError(str(d)[:80])
                    if not math.isfinite(float(d["close"])) or not math.isfinite(float(d.get("change") or 0)):
                        raise ValueError("行情返回非有限数值")
                    item = {
                        "symbol": sym, "name": name, "unit": unit,
                        "price": round(float(d["close"]), dp),
                        "chg_pct": round(float(d.get("change") or 0), 3),
                        "high": _f(d, "high"), "low": _f(d, "low"), "open": _f(d, "open"),
                        "mode": d.get("update_mode"),
                        "status": "ok",
                    }
                    if k == "gold_spot":
                        item["tech"] = {
                            "high52": _f(d, "price_52_week_high"),
                            "low52": _f(d, "price_52_week_low"),
                            "sma20": _f(d, "SMA20"), "sma50": _f(d, "SMA50"),
                            "sma200": _f(d, "SMA200"),
                            "ema20": _f(d, "EMA20"), "ema50": _f(d, "EMA50"),
                            "rsi": _f(d, "RSI"), "rsi7": _f(d, "RSI7"),
                            "atr": _f(d, "ATR"),
                            "macd": _f(d, "MACD.macd"), "macd_signal": _f(d, "MACD.signal"),
                            "perf_w": _f(d, "Perf.W"), "perf_1m": _f(d, "Perf.1M"),
                            "perf_3m": _f(d, "Perf.3M"), "perf_ytd": _f(d, "Perf.YTD"),
                            "recommend_all": _f(d, "Recommend.All"),
                            "recommend_ma": _f(d, "Recommend.MA"),
                            "volume": _f(d, "volume"),
                        }
                    out[k] = item
                    ok += 1
                except Exception as e:
                    failed.append({"key": k, "symbol": sym, "error": str(e)[:100]})
                    out[k] = {"symbol": sym, "name": name, "unit": unit, "status": "failed"}
        return {
            "status": "ok" if ok else "failed",
            "source": "TradingView Scanner (scanner.tradingview.com)",
            "tier": "P-专业行情",
            "values": out,
            "ok_count": ok,
            "failed": failed,
        }
    return cached("tradingview", 20, run)


# ---------------------------------------------------------------------------
# A 类：FRED（圣路易斯联储官方 CSV 端点）
# ---------------------------------------------------------------------------
FRED_SERIES = {
    "DGS10":        ("10年期美债名义收益率", "%", 2),
    "DGS2":         ("2年期美债收益率", "%", 2),
    "DGS30":        ("30年期美债收益率", "%", 2),
    "DFII10":       ("10年期TIPS实际收益率", "%", 2),
    "T10YIE":       ("10年期盈亏平衡通胀率", "%", 2),
    "DFF":          ("联邦基金有效利率", "%", 2),
    "DTWEXBGS":     ("广义美元指数(名义)", "点", 2),
    "DTWEXAFEGS":   ("美元指数-发达经济体", "点", 2),
    "CPIAUCSL":     ("CPI 总体(指数)", "idx", 2),
    "CPILFESL":     ("核心CPI(指数)", "idx", 2),
    "PCEPI":        ("PCE 物价指数", "idx", 2),
    "PCEPILFE":     ("核心PCE 物价指数", "idx", 2),
    "UNRATE":       ("失业率", "%", 1),
    "PAYEMS":       ("非农就业总数", "千人", 0),
    "GFDEBTN":      ("联邦债务总额", "万亿美元", 2),
    "GFDEGDQ188S":  ("联邦债务/GDP", "%", 1),
    "A091RC1Q027SBEA": ("联邦净利息支出(年化)", "万亿美元", 3),
    "DCOILWTICO":   ("WTI 原油现货", "USD/bbl", 2),
    "EXCHUS":       ("美元/人民币中间价", "CNY", 4),
    "M2SL":         ("M2 货币供应量", "十亿美元", 1),
    "BAMLH0A0HYM2": ("美国高收益债OAS", "%", 2),
    "SOFR": ("隔夜担保融资利率", "%", 2),
    "IORB": ("准备金利率", "%", 2),
    "NFCI": ("芝加哥联储金融条件指数", "指数", 3),
    "WALCL": ("美联储资产负债表总资产", "百万美元", 0),
    "RRPONTSYD": ("隔夜逆回购余额", "十亿美元", 2),
}


_FRED_SESSION = None


def _fred_session():
    global _FRED_SESSION
    if _FRED_SESSION is None:
        s = requests.Session()
        s.headers.update({
            "User-Agent": UA,
            "Accept": "text/csv,text/plain,*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://fred.stlouisfed.org/",
        })
        _FRED_SESSION = s
    return _FRED_SESSION


def _fred_one(sid, cosd=None, tries=2):
    """FRED 官方 CSV 端点。限流较严：低并发 + 短超时 + 退避重试。"""
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=" + sid
    if cosd:
        url += "&cosd=" + cosd
    last = None
    for n in range(tries):
        try:
            r = _fred_session().get(url, timeout=12)
            r.raise_for_status()
            txt = r.text
            if txt.lstrip().startswith("<"):   # 被拦或系列不存在时返回 HTML
                raise ValueError("non-csv response")
            rows = list(csv.reader(io.StringIO(txt)))
            pts = []
            for row in rows[1:]:
                if len(row) >= 2 and row[1] not in (".", "", "NA"):
                    try:
                        value=float(row[1])
                        if math.isfinite(value): pts.append((row[0],value))
                    except ValueError:
                        continue
            if not pts:
                raise ValueError("empty series " + sid)
            return pts
        except Exception as e:
            last = e
            time.sleep(1.5 * (n + 1))
    raise last


def _yoy(pts):
    """月度序列 → 同比 %"""
    d = dict(pts)
    out = []
    for k in sorted(d):
        y = str(int(k[:4]) - 1) + k[4:]
        if y in d and d[y]:
            out.append((k, round((d[k] / d[y] - 1) * 100, 2)))
    return out


def fetch_fred(force=False, budget=70):
    def run():
        out, failed = {}, []
        started = time.time()

        need_full = ["CPIAUCSL", "CPILFESL", "PCEPI", "PCEPILFE",
                     "GFDEBTN", "GFDEGDQ188S", "A091RC1Q027SBEA", "M2SL", "PAYEMS"]
        need_recent = [k for k in FRED_SERIES if k not in need_full]

        # 硬截止时间：云端 FRED 长期不可达时会逐个系列重试，必须有总预算，
        # 否则单源即可把整轮宏观刷新拖到数分钟（macro_running 长期为 true 的根因之一）。
        ex = ThreadPoolExecutor(max_workers=3)
        try:
            f_full = {k: ex.submit(_fred_one, k) for k in need_full}
            f_rec = {k: ex.submit(_fred_one, k, (datetime.now()-timedelta(days=550)).date().isoformat()) for k in need_recent}

            for k, fu in f_rec.items():
                name, unit, dp = FRED_SERIES[k]
                remain = max(1.0, budget - (time.time() - started))
                try:
                    pts = fu.result(timeout=remain)
                    d, v = pts[-1]
                    prev = pts[-6][1] if len(pts) >= 6 else None
                    out[k] = {"name": name, "unit": unit, "value": round(v, dp),
                              "asof": d, "prev_5d": prev, "status": "ok", "history": [{"date": d0, "value": v0} for d0,v0 in pts[-30:]]}
                except Exception as e:
                    err = ("超出预算 %ss" % budget) if isinstance(e, FuturesTimeout) else str(e)[:100]
                    failed.append({"id": k, "error": err})
                    out[k] = {"name": name, "unit": unit, "status": "failed"}

            for k, fu in f_full.items():
                name, unit, dp = FRED_SERIES[k]
                remain = max(1.0, budget - (time.time() - started))
                try:
                    pts = fu.result(timeout=remain)
                    d, v = pts[-1]
                    y = _yoy(pts)
                    item = {"name": name, "unit": unit, "value": round(v, dp), "asof": d,
                            "status": "ok"}
                    if y:
                        item["yoy"] = y[-1][1]
                        item["yoy_asof"] = y[-1][0]
                    if k == "GFDEBTN":          # 单位：百万美元 → 万亿美元
                        item["value"] = round(v / 1e6, 2)
                    if k == "A091RC1Q027SBEA":  # 十亿 → 万亿
                        item["value"] = round(v / 1000, 3)
                    out[k] = item
                except Exception as e:
                    err = ("超出预算 %ss" % budget) if isinstance(e, FuturesTimeout) else str(e)[:100]
                    failed.append({"id": k, "error": err})
                    out[k] = {"name": name, "unit": unit, "status": "failed"}
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

        # 派生：CPI / 核心CPI / PCE / 核心PCE 同比
        for sid, label in [("CPIAUCSL", "CPI 同比"), ("CPILFESL", "核心 CPI 同比"),
                           ("PCEPI", "PCE 同比"), ("PCEPILFE", "核心 PCE 同比")]:
            if out.get(sid, {}).get("status") == "ok" and "yoy" in out[sid]:
                out[sid]["name"] = label
                out[sid]["unit"] = "%"
                out[sid]["value"] = out[sid]["yoy"]

        return {"status": "ok" if any(x.get("status")=="ok" for x in out.values()) else "failed",
                "source": "FRED · Federal Reserve Bank of St. Louis (fredgraph CSV)",
                "url":"https://fred.stlouisfed.org/",
                "tier": "A-日更",
                "values": out, "failed": failed}
    return cached("fred", 1800, run, force=force, allow_refresh=False)


# ---------------------------------------------------------------------------
# A 类：CFTC 官方持仓（周更）
# ---------------------------------------------------------------------------
def fetch_cftc(force=False):
    def run():
        year = datetime.now().year
        url = f"https://www.cftc.gov/files/dea/history/deacot{year}.zip"
        r = requests.get(url, headers={"User-Agent": UA}, timeout=60)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        name = next(n for n in z.namelist() if n.lower().endswith(".txt"))
        raw = z.read(name).decode("utf-8", "ignore")
        hist=[]
        rd=csv.DictReader(io.StringIO(raw))
        if rd.fieldnames is None: raise ValueError("CFTC缺表头")
        for row in rd:
            row={k.strip():v for k,v in row.items() if k}
            if row.get("CFTC Contract Market Code",row.get("CFTC_Contract_Market_Code","")).strip()!="088691": continue
            d=row.get("As of Date in Form YYYY-MM-DD",row.get("Report_Date_as_YYYY-MM-DD"))
            oi=row.get("Open Interest (All)",row.get("Open_Interest_All"))
            L=row.get("Noncommercial Positions-Long (All)",row.get("NonComm_Positions_Long_All"))
            S=row.get("Noncommercial Positions-Short (All)",row.get("NonComm_Positions_Short_All"))
            if any(v is None for v in (d,oi,L,S)): raise ValueError("CFTC Legacy字段与预期不符，不猜位置")
            hist.append({"asof":d,"oi":int(oi),"long":int(L),"short":int(S),"net":int(L)-int(S)})
        hist=sorted({h["asof"]:h for h in hist}.values(),key=lambda h:h["asof"])
        if not hist: raise ValueError("未找到合同088691的Legacy仅期货记录")
        # 官方发布日历，联邦假日可能延至周一，不能固定周五
        schedule_url="https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm"
        schedule_response=requests.get(schedule_url,headers={"User-Agent":UA},timeout=20)
        schedule_response.raise_for_status()
        soup=BeautifulSoup(schedule_response.content,"html.parser")
        release_days=[]
        text=soup.get_text(" ",strip=True)
        if str(year) not in text: raise ValueError("CFTC发布时间表年份未匹配")
        for tr in soup.select("table tr"):
            cells=tr.find_all(["td","th"])
            if not cells: continue
            month_text=cells[0].get_text(strip=True)
            try: month=datetime.strptime(month_text,"%B").month
            except ValueError: continue
            for td in cells[1:]:
                digits=re.findall(r"\d+",td.get_text(strip=True))
                if digits: release_days.append(datetime(year,month,int(digits[0]),15,30,tzinfo=ZoneInfo("America/New_York")))
        for h in hist:
            obs=datetime.strptime(h["asof"],"%Y-%m-%d").date()
            eligible=[d for d in release_days if 2<=(d.date()-obs).days<=8]
            h["scheduled_release_at"]=min(eligible).isoformat() if eligible else None
            h["release_basis"]="CFTC官方计划；非实测上线时刻，不据此重建当时实时可知值"
            h["caliber"]="Legacy·非商业·仅期货·088691"
        now=datetime.now(timezone.utc)
        hist=[h for h in hist if h.get("scheduled_release_at") and datetime.fromisoformat(h["scheduled_release_at"])<=now]
        if not hist: raise ValueError("没有已经到官方计划发布时间且实际下载存在的CFTC报告")
        cur = hist[-1]
        peak = max(h["net"] for h in hist)
        low = min(h["net"] for h in hist)
        streak = 0
        for i in range(len(hist) - 1, 0, -1):
            if hist[i]["net"] < hist[i - 1]["net"]:
                streak += 1
            else:
                break
        return {
            "status": "ok",
            "source": f"CFTC · Legacy Futures Only (deacot{year}.zip)",
            "url": url,
            "tier": "A-周更",
            "caliber": "非商业持仓·仅期货 (Legacy Futures Only)",
            "net": cur["net"], "long": cur["long"], "short": cur["short"],
            "oi": cur["oi"], "asof": cur["asof"],
            "peak": peak, "trough": low,
            "drawdown_pct": round((cur["net"] / peak - 1) * 100, 2) if peak>0 else None,
            "down_weeks": streak,
            "up_weeks": consecutive_up(hist),
            "net_oi_pct": round(cur["net"]/cur["oi"]*100,2) if cur["oi"] else None,
            "history": hist[-20:],
            "scheduled_release_at":cur.get("scheduled_release_at"),
            "contract_code":"088691", "report_family":"Legacy", "option_scope":"futures_only",
            "release_schedule_url":schedule_url,
        }
    return cached("cftc", 21600, run, force=force, allow_refresh=False)


# ---------------------------------------------------------------------------
# A 类：美国财政部 fiscaldata（日更）
# ---------------------------------------------------------------------------
def fetch_treasury(force=False):
    def run():
        u1 = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/"
              "accounting/od/debt_to_penny?sort=-record_date&limit=40")
        r1 = requests.get(u1, headers={"User-Agent": UA}, timeout=25)
        r1.raise_for_status()
        d1 = r1.json()["data"]
        cur = d1[0]
        total = float(cur["tot_pub_debt_out_amt"])
        week_ago = float(d1[7]["tot_pub_debt_out_amt"]) if len(d1) > 7 else None
        month_ago = float(d1[min(30, len(d1) - 1)]["tot_pub_debt_out_amt"])

        u2 = ("https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/"
              "accounting/od/avg_interest_rates?sort=-record_date&limit=60")
        r2 = requests.get(u2, headers={"User-Agent": UA}, timeout=25)
        r2.raise_for_status()
        d2 = r2.json()["data"]
        avg_rate = None
        for it in d2:
            if it.get("security_type_desc") == "Marketable" and it.get("security_desc") == "Total Marketable":
                avg_rate = float(it["avg_interest_rate_amt"])
                break
        if avg_rate is None:
            avg_rate = None

        return {
            "status": "ok",
            "source": "U.S. Department of the Treasury · Fiscal Data API",
            "url":u1,
            "tier": "A-日更",
            "debt_total_usd": total,
            "debt_total_tn": round(total / 1e12, 3),
            "asof": cur["record_date"],
            "debt_wow_bn": round((total - week_ago) / 1e9, 1) if week_ago else None,
            "debt_mom_bn": round((total - month_ago) / 1e9, 1),
            "avg_interest_rate": avg_rate,
            "avg_rate_asof":d2[0].get("record_date"),
            # 债务 × 平均利率 ≈ 年度利息成本（毛估，用于财政约束压力测试）
            "implied_interest_tn": round(total * (avg_rate or 0) / 100 / 1e12, 3) if avg_rate else None,
        }
    return cached("treasury", 43200, run, force=force, allow_refresh=False)


# ---------------------------------------------------------------------------
# A 类：美国财政部 每日收益率曲线（名义 + TIPS 实际）
# 官方 CSV，日更，含 10Y 名义与 10Y 实利率 —— 黄金定价的两个核心锚
# ---------------------------------------------------------------------------
UST_YIELD_URL = ("https://home.treasury.gov/resource-center/data-chart-center/"
                 "interest-rates/daily-treasury-rates.csv/{yr}/all"
                 "?type={kind}&field_tdr_date_value={yr}&page&_format=csv")


def _ust_curve(kind, year):
    """返回 [(date_MM/DD/YYYY, {tenor: float})]，按日期倒序（最新在前）。"""
    url = UST_YIELD_URL.format(yr=year, kind=kind)
    r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    txt = r.text
    if txt.lstrip().startswith("<"):
        raise ValueError("non-csv response")
    rows = list(csv.reader(io.StringIO(txt)))
    if len(rows) < 2:
        raise ValueError("empty curve")
    hdr = [h.strip().strip('"') for h in rows[0]]
    out = []
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        rec = {}
        for i in range(1, min(len(row), len(hdr))):
            try:
                rec[hdr[i]] = float(row[i])
            except (ValueError, IndexError):
                continue
        if rec:
            out.append((row[0].strip(), rec))
    return sorted(out, key=lambda x: datetime.strptime(x[0], "%m/%d/%Y"), reverse=True)


def fetch_ust_yields(force=False):
    """名义曲线 + TIPS 实利率曲线；并派生 10 年期盈亏平衡通胀率 BEI。"""

    def run():
        yr = datetime.now().year
        nom = _ust_curve("daily_treasury_yield_curve", yr)
        real = _ust_curve("daily_treasury_real_yield_curve", yr)
        if not nom:
            raise ValueError("empty nominal curve")

        def pick(curve, col, n=1):
            vals = [(d, r.get(col)) for d, r in curve if r.get(col) is not None]
            return vals[:n]

        n10 = pick(nom, "10 Yr"); n2 = pick(nom, "2 Yr"); n30 = pick(nom, "30 Yr")
        r10 = pick(real, "10 YR"); r5 = pick(real, "5 YR"); r30 = pick(real, "30 YR")
        if not n10 or not r10:
            raise ValueError("missing 10Y tenor")

        nd = {datetime.strptime(d,"%m/%d/%Y").date().isoformat():r for d,r in nom}
        rd = {datetime.strptime(d,"%m/%d/%Y").date().isoformat():r for d,r in real}
        hist = []
        for day in sorted(set(nd)|set(rd)):
            n, r = nd.get(day,{}), rd.get(day,{})
            ny, ry = n.get("10 Yr"), r.get("10 YR")
            hist.append({"date":day, "us10y":ny, "us02y":n.get("2 Yr"),
                         "us30y":n.get("30 Yr"), "tips10":ry,
                         "bei10": round(ny-ry,2) if ny is not None and ry is not None else None})
        bei = round(n10[0][1] - r10[0][1], 2) if n10[0][0] == r10[0][0] else None
        # 5 日前对比
        def prev(curve, col):
            v = [(d, r.get(col)) for d, r in curve if r.get(col) is not None]
            return round(v[5][1], 2) if len(v) > 5 else None

        common=[h for h in hist if h.get("us10y") is not None and h.get("tips10") is not None]
        prior_common=common[-6] if len(common)>=6 else None
        return {
            "status": "ok",
            "source": "U.S. Department of the Treasury · Daily Treasury Yield Curve (官方 CSV)",
            "tier": "A-日更",
            "asof": datetime.strptime(n10[0][0], "%m/%d/%Y").date().isoformat(),
            "real_asof": datetime.strptime(r10[0][0], "%m/%d/%Y").date().isoformat(),
            "history": hist[-260:],
            "url": UST_YIELD_URL.format(yr=yr,kind="daily_treasury_yield_curve"),
            "us10y": round(n10[0][1], 2), "us10y_prev5d": prior_common["us10y"] if prior_common and n10[0][0]==r10[0][0] else None,
            "us02y": round(n2[0][1], 2) if n2 else None,
            "us30y": round(n30[0][1], 2) if n30 else None,
            "tips10": round(r10[0][1], 2), "tips10_prev5d": prior_common["tips10"] if prior_common and n10[0][0]==r10[0][0] else None,
            "prev5d_asof":prior_common["date"] if prior_common else None,
            "tips5": round(r5[0][1], 2) if r5 else None,
            "tips30": round(r30[0][1], 2) if r30 else None,
            "bei10": bei,
            "note": "BEI = 10Y 名义 − 10Y TIPS 实利率（财政部官方曲线派生）",
        }

    return cached("ust_yields", 21600, run, force=force, allow_refresh=False)


# ---------------------------------------------------------------------------
# A 类：美国劳工统计局 BLS 官方 API（CPI / 核心 CPI / 失业率的一手发布方）
# ---------------------------------------------------------------------------
BLS_SERIES = {
    "CUUR0000SA0":     "CPI 同比（非季调官方同比）",
    "CUUR0000SA0L1E":  "核心 CPI 同比（非季调）",
    "LNS14000000":     "失业率",
}


def fetch_bls(force=False):
    """BLS Public API v1（无需密钥）。CPI 类序列返回指数，此处换算同比。"""

    def run():
        yr = datetime.now().year
        payload = {"seriesid": list(BLS_SERIES), "startyear": str(yr - 2), "endyear": str(yr)}
        r = requests.post("https://api.bls.gov/publicAPI/v1/timeseries/data/",
                          json=payload, headers={"User-Agent": UA}, timeout=25)
        r.raise_for_status()
        j = r.json()
        if j.get("status") != "REQUEST_SUCCEEDED":
            raise ValueError(j.get("message") or ["BLS 返回异常"])

        out = {}
        for s in (j.get("Results", {}).get("series") or []):
            sid = s.get("seriesID")
            pts = []
            for x in s.get("data") or []:
                try:
                    if x["period"] == "M13":
                        continue
                    pts.append((x["year"] + "-" + x["period"], float(x["value"])))
                except (TypeError, ValueError, KeyError):
                    continue
            if not pts:
                continue
            d = dict(pts)
            label = BLS_SERIES.get(sid, sid)
            latest_k, latest_v = sorted(pts, reverse=True)[0]
            # asof 记为「该数据月份的月末」：月度统计覆盖整月，记月初会让准入窗口凭空多算近一个月
            def _monthend(k):
                try:
                    y, m = k.split("-")[0], k.split("-")[1]
                    yi, mi = int(y), int(m.lstrip("M"))
                    return "%04d-%02d-%02d" % (yi, mi, calendar.monthrange(yi, mi)[1])
                except (ValueError, IndexError):
                    return k
            if sid == "LNS14000000":          # 失业率本身即百分比
                out[sid] = {"name": label, "unit": "%", "status": "ok",
                            "value": round(latest_v, 1), "asof": _monthend(latest_k),
                            "index": latest_v}
            else:
                yoy = None
                for k in sorted(d, reverse=True)[:13]:
                    prev = str(int(k[:4]) - 1) + k[4:]
                    if prev in d:
                        yoy = round((d[k] / d[prev] - 1) * 100, 2)
                        latest_k, latest_v = k, d[k]
                        break
                # 环比：最新月 vs 上月（仅在连续月份时计算，避免跨缺口错比）
                mom = None
                kd = sorted(d, reverse=True)
                if len(kd) >= 2:
                    a, b = kd[0], kd[1]
                    try:
                        def _mi(x):
                            y, m = x.split("-")[0], x.split("-")[1]
                            return int(y) * 12 + int(m.lstrip("M"))
                        gap = _mi(a) - _mi(b)
                        if gap == 1:
                            mom = round((d[a] / d[b] - 1) * 100, 2)
                    except (ValueError, IndexError):
                        pass
                out[sid] = {"name": label, "unit": "%", "status": "ok",
                            "value": yoy, "asof": _monthend(latest_k),
                            "index": round(latest_v, 3), "mom": mom,
                            "index_period": _monthend(kd[0]) if kd else None}
        if not out:
            raise ValueError("BLS 无有效序列")
        return {"status": "ok", "source": "U.S. Bureau of Labor Statistics · Public API v1",
                "tier": "A-月更", "values": out, "url":"https://www.bls.gov/cpi/",
                "note": ("CPI 为一手发布方口径；失业率 U-3 全国口径。"
                         "同比取「最近一个可算同比的月份」：某月若上一年同月停发（如 2025年10月美国政府停摆，"
                         "BLS 该月值为「-」），则该月同比不可得，自动回退到上一个可算月份并在此披露。"
                         "index_period 为最新指数所属月份，mom 为最新月环比。")}
    return cached("bls", 43200, run, force=force, allow_refresh=False)


# ---------------------------------------------------------------------------
# B 类：人工核验快照（官方一手页面，WebFetch/WebSearch 核录，标注核验时间）
# ---------------------------------------------------------------------------
def load_manual():
    p = os.path.join(ROOT, "data", "manual.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def fetch_manual():
    try:
        m = load_manual()
        return {"status": "ok", "tier": "B-人工核验", "values": m}
    except Exception as e:
        return {"status": "failed", "error": str(e)[:200]}


def load_history():
    import historical
    return historical.fetch_history()




def consecutive_up(hist):
    count=0
    for pos in range(len(hist)-1,0,-1):
        gap=(datetime.strptime(hist[pos]["asof"],"%Y-%m-%d")-datetime.strptime(hist[pos-1]["asof"],"%Y-%m-%d")).days
        if gap==7 and hist[pos]["net"] > hist[pos-1]["net"]:
            count+=1
        else:
            break
    return count




def fetch_spdr(force=False):
    """SPDR 官方公开档案：静态抓取，仅抽取研究所需的最新持仓值。

    设计（用户授权静态快照模式）：
      - 每次后台刷新抓取一次官方 XLSX，缓存 6 小时；请求路径只读缓存，不实时外链。
      - 只暴露最新持仓吨数与 5 交易日变化，不托管/再分发完整历史档案。
      - 保留来源、观察日与权利方许可声明，定位为内部研究摘要。
    """
    def run():
        from openpyxl import load_workbook
        url="https://api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en"
        r=requests.get(url,headers={"User-Agent":UA},timeout=30); r.raise_for_status()
        if not r.content.startswith(b"PK"): raise ValueError("SPDR并未返回XLSX，禁止把PDF等内容当CSV")
        book=load_workbook(io.BytesIO(r.content),read_only=True,data_only=True)
        sheet=book["US GLD Historical Archive"] if "US GLD Historical Archive" in book.sheetnames else book.active
        it=sheet.iter_rows(values_only=True); header=next(it)
        # 官方表头可能含换行；精确找Date和Tonnes of Gold
        names=[re.sub(r"\s+"," ",str(x or "")).strip().lower() for x in header]
        di=next((n for n,x in enumerate(names) if x=="date"),None)
        ti=next((n for n,x in enumerate(names) if "tonnes of gold" in x),None)
        if di is None or ti is None: raise ValueError("SPDR档案表头变化，停止采集")
        rows=[]
        for row in it:
            d=row[di]; value=row[ti]
            if not d or not isinstance(value,(float,int)): continue
            if isinstance(d,datetime): day=d.date().isoformat()
            else:
                try: day=datetime.strptime(str(d),"%d-%b-%Y").date().isoformat()
                except ValueError: continue
            rows.append({"date":day,"value":round(value,4)})
        rows=sorted({x["date"]:x for x in rows}.values(),key=lambda x:x["date"])
        if not rows: raise ValueError("SPDR档案无数值")
        latest=rows[-1]
        diff=round(latest["value"]-rows[-6]["value"],4) if len(rows)>=6 else None
        return {"status":"ok","source":"SPDR Gold Shares 官方持仓档案（静态快照抓取）","url":url,"tier":"A-官方日更",
                "asof":latest["date"],"holding_tonnes":latest["value"],"change_5_sessions":diff,"change_basis":"5_sessions",
                "scrape_mode":"static_snapshot","license_note":"静态抓取官方档案仅抽取研究所需最新数值；不公开再托管完整受许可约束的历史XLSX，完整历史再分发需权利方书面许可。",
                "publication_note":"档案没有逐条实际上线时间；历史持仓列注明观察日，不当作严格时点回测证据"}
    return cached("spdr_official",21600,run,force=force,allow_refresh=False)


MEDIA_CATALOG = source_registry.configured_media()


def fetch_media(force=False):
    def run():
        out = []
        for item in source_registry.configured_media():
            it = dict(item)
            domain = it['domain']
            if source_registry.browser_evidence_valid(it):
                ev = it['browser_evidence']
                it.update(status='browser_verified_link', http_status=ev['http_status'],
                          note='公开入口已由浏览器读取；仅表示入口可达，数值/观点仍需逐条原文核验')
            else:
                try:
                    r = requests.get(it['url'], headers={'User-Agent': UA}, timeout=15)
                    txt = r.text[:20000].lower()
                    challenge = any(w in txt for w in ['are you a robot', 'verify you are human',
                                                       'just a moment', 'access denied'])
                    it['http_status'] = r.status_code
                    it['status'] = 'public_page' if r.status_code == 200 and not challenge else 'restricted'
                    it['note'] = ('入口可达；仅表示网站可用，观点须原文核验' if it['status'] == 'public_page'
                                  else '入口本次不可读；停用自动取数，不绕过访问限制')
                except Exception as exc:
                    it.update(status='unavailable', note=str(exc)[:120])
            out.append(it)
        return {'status': 'ok', 'source': '有效来源目录与入口连通性核验', 'catalog': out,
                'removed': source_registry.removed_sources(),
                'checked_at': datetime.now().astimezone().isoformat()}
    result = cached('media_registry', 21600, run, force=force, allow_refresh=False)
    return source_registry.sanitize_media(result)


def fetch_policy(force=False):
    def run():
        url="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
        r=requests.get(url,timeout=20,headers={"User-Agent":UA}); r.raise_for_status()
        soup=BeautifulSoup(r.content,"html.parser")
        today=datetime.now(timezone.utc).date()
        links=[]
        for a in soup.select("a[href]"):
            href=a["href"]
            match=re.search(r"/newsevents/pressreleases/monetary(\d{8})a\.htm$",href)
            if match:
                day=datetime.strptime(match[1],"%Y%m%d").date()
                if day<=today:
                    links.append((day,urllib.parse.urljoin(url,href)))
        if not links:
            raise ValueError("官方日历未发现可核验已发布决议")
        day,statement_url=max(links)
        rr=requests.get(statement_url,timeout=20,headers={"User-Agent":UA}); rr.raise_for_status()
        statement=BeautifulSoup(rr.content,"html.parser").get_text(" ",strip=True)
        # 只提取原文，不从旧报告硬编码政策区间
        m=re.search(r"target range for the federal funds rate (?:at|to) ([^.]+?)(?: percent)",statement,re.I)
        policy_range=m.group(1)+" percent" if m else None
        upcoming=[]
        for panel in soup.select(".panel"):
            heading=panel.find(["h4","h3"])
            if not heading: continue
            yy=re.search(r"(20\d{2}) FOMC Meetings",heading.get_text())
            if not yy: continue
            year=int(yy[1])
            for meeting in panel.select(".fomc-meeting"):
                mo=meeting.select_one(".fomc-meeting__month")
                dd=meeting.select_one(".fomc-meeting__date")
                if not mo or not dd: continue
                month_text=mo.get_text(" ",strip=True)
                digits=re.findall(r"\d+",dd.get_text(" ",strip=True))
                try:
                    month=datetime.strptime(month_text,"%B").month
                    end=datetime(year,month,int(digits[-1])).date()
                    if end>today: upcoming.append(end.isoformat())
                except (ValueError,IndexError): continue
        return {"status":"ok","source":"Federal Reserve 官方决议与FOMC日历", "url":url,
                "statement_url":statement_url,"asof":day.isoformat(),"policy_range":policy_range,
                "statement_excerpt":statement[statement.find("The Committee decided"):statement.find("The Committee decided")+550],
                "next_meeting_end":min(upcoming) if upcoming else None,
                "note":"已结束会议概率不再展示；下一会议市场概率缺失时显示未知"}
    return cached("fed_policy",21600,run,force=force,allow_refresh=False)


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def collect_all(realtime_only=True):
    """
    realtime_only=True  → 只刷新 TradingView（秒级），宏观源读缓存，保证请求不阻塞；
    realtime_only=False → 强制刷新全部宏观源（慢，由后台线程执行）。
    """
    jobs = {"tv":fetch_tradingview, "fred":lambda:fetch_fred(not realtime_only),
            "cftc":lambda:fetch_cftc(not realtime_only), "ust":lambda:fetch_treasury(not realtime_only),
            "usty":lambda:fetch_ust_yields(not realtime_only), "bls":lambda:fetch_bls(not realtime_only),
            "policy":lambda:fetch_policy(not realtime_only),
            "media":lambda:fetch_media(not realtime_only), "spdr":lambda:fetch_spdr(not realtime_only)}
    with ThreadPoolExecutor(max_workers=8) as ex:
        fs = {key:ex.submit(fn) for key,fn in jobs.items()}
        result = {key:f.result() for key,f in fs.items()}
    import official_extra
    result["extra"] = official_extra.collect(force=False)
    result.update(manual=fetch_manual(), history=load_history(), retired=RETIRED_SOURCES,
                  source_registry=source_registry.config(),
                  collected_at=datetime.now().astimezone().isoformat())
    return result


def refresh_macro(job_timeout=120, total_budget=300):
    """各源独立刷新；历史放在最后（依赖前面各源缓存），失败不影响其余源。

    每个源设单源超时与总预算，官方源与官方扩展源并行执行；
    避免串行叠加把一轮刷新拖到 3 分钟以上（macro_running 长期为 true 的根因）。
    """
    import official_extra
    jobs = {"fred":fetch_fred, "cftc":fetch_cftc, "ust":fetch_treasury,
            "usty":fetch_ust_yields, "bls":fetch_bls, "policy":fetch_policy, "media":fetch_media, "spdr":fetch_spdr}
    summary = {}
    started = time.time()
    ex = ThreadPoolExecutor(max_workers=6)
    try:
        fs = {k:ex.submit(fn, True) for k,fn in jobs.items()}
        extra_f = ex.submit(official_extra.refresh_all)   # 与官方源并行，不再串行叠加
        for k,f in fs.items():
            remain = max(1.0, total_budget - (time.time() - started))
            try:
                d=f.result(timeout=min(job_timeout, remain))
                summary[k]={"status":d.get("status"), "ts":d.get("_ts"), "asof":d.get("asof"),
                            "failed":len(d.get("failed",[]) or [])}
            except FuturesTimeout:
                summary[k]={"status":"timeout", "error":"%ss 未返回" % job_timeout}
            except Exception as e:
                summary[k]={"status":"failed", "error":str(e)[:120]}
        try:
            exr=extra_f.result(timeout=max(1.0, total_budget - (time.time() - started)))
            for k,v in exr.items():
                if isinstance(v,dict) and k!="collected_at":
                    summary["extra_"+k]={"status":v.get("status"),"asof":v.get("asof")}
        except FuturesTimeout:
            summary["extra"]={"status":"timeout","error":"%ss 未返回" % job_timeout}
        except Exception as e:
            summary["extra"]={"status":"failed","error":str(e)[:120]}
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    import historical
    try:
        h=historical.fetch_history(force=True)
        summary["history"]={"status":h.get("status"), "ts":h.get("_ts")}
    except Exception as e:
        summary["history"]={"status":"failed", "error":str(e)[:120]}
    summary["at"]=datetime.now().astimezone().isoformat()
    return summary



if __name__ == "__main__":
    import pprint
    d = collect_all()
    print("=== TV ===")
    pprint.pprint(d["tv"].get("values", {}).get("gold_spot"))
    pprint.pprint(d["tv"].get("values", {}).get("dxy"))
    print("ok_count:", d["tv"].get("ok_count"), "failed:", d["tv"].get("failed"))
    print("=== FRED DGS10/DFII10/T10YIE ===")
    for k in ["DGS10", "DFII10", "T10YIE", "DFF", "DTWEXBGS", "CPIAUCSL", "PCEPILFE", "UNRATE"]:
        print(k, d["fred"]["values"].get(k))
    print("=== CFTC ===")
    c = d["cftc"]
    print({k: c.get(k) for k in ["status", "net", "asof", "peak", "down_weeks", "drawdown_pct"]})
    print("=== UST ===")
    u = d["ust"]
    print({k: u.get(k) for k in ["status", "debt_total_tn", "asof", "avg_interest_rate", "implied_interest_tn"]})
    print("=== 历史 ===")
    print(json.dumps(d["history"], ensure_ascii=False)[:300])
