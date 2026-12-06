"""数据准入、三值预警、去重共振与传导链审计。阈值为公开研究规则，非预测概率。"""
import math
from datetime import datetime, date, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
import source_registry
ALLOWED_DOMAINS = source_registry.allowed_domains()

# 静态核录/快照序列相对系统推算交易日的最大可接受滞后（日历日）。
# 覆盖周末与美国假期造成的更新间隙；超出则保持 unknown，不用陈旧数据冒充当前确认。
HISTORY_SNAPSHOT_MAX_LAG_DAYS = 45


def history_lag_note(series):
    """若确认基于滞后快照，返回可展示的截止日标注；否则空串。"""
    if not series:
        return ""
    last=series[-1]
    asof=last.get("_confirm_asof") if isinstance(last,dict) else None
    lag=last.get("_lag_days",0) if isinstance(last,dict) else 0
    if asof and isinstance(lag,int) and lag>0:
        return f"确认基于截至{asof}的静态快照（较当前推算交易日滞后{lag}日）"
    return ""


def parsedate(value):
    if not value: return None
    value=str(value).replace("-M", "-")
    for form in ("%Y-%m-%d", "%m/%d/%Y", "%Y-%m", "%Y"):
        try: return datetime.strptime(value, form).date()
        except ValueError: pass
    try: return datetime.fromisoformat(value.replace("Z","+00:00")).date()
    except ValueError: return None


def finite(x):
    return isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x)


def admit_indicators(i, raw, now=None):
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None: now=now.replace(tzinfo=timezone.utc)
    today=now.astimezone(NY).date()
    q={}
    def apply(keys, src, obs=None, max_days=5, manual=False, real_time=False):
        sd=parsedate(obs)
        received=src.get("_ts")
        if not finite(received) or received<=0: received=None
        acquisition_age=max(0,now.timestamp()-received) if isinstance(received,(int,float)) else None
        status=src.get("status")
        reason=""
        if manual and src.get("admission_reason"): reason=src.get("admission_reason")
        elif manual and src.get("verification_status")!="verified": reason="旧人工核录缺少可复核证据，未获准入"
        elif status not in {"ok","stale"}: reason="来源待采集或失败"
        elif real_time and (acquisition_age is None or acquisition_age>180): reason="行情抓取已超过3分钟，不能当当前报价"
        elif not real_time and (acquisition_age is None or acquisition_age>172800): reason="来源超过48小时未重新验证"
        elif not real_time and sd is None: reason="数据日期未验证"
        elif sd is not None and sd>today: reason="未来观察期禁止准入"
        elif sd is not None and (today-sd).days>max_days: reason=f"观察期超过{max_days}天准入上限"
        for k in keys:
            val=i.get(k)
            why=reason if reason else ("数值缺失或非有限值" if not finite(val) else "")
            q[k]={"status":"valid" if not why else "unknown","source":src.get("source",src.get("tier","")),
                  "asof":str(obs or ""),"retrieved_at":datetime.fromtimestamp(received,timezone.utc).isoformat() if isinstance(received,(int,float)) else None,
                  "acquisition_age_sec":round(acquisition_age) if acquisition_age is not None else None,
                  "stale":status=="stale" or bool(src.get("_stale")),"reason":why,
                  "original_value":val if why and finite(val) else None}
            if why: i[k]=None
    tv=raw.get("tv",{})
    apply(["gold","gold_chg","comex","silver","dxy","dxy_chg","vix","usdcnh","gold_high52","gold_low52",
           "sma20","sma50","sma200","ema20","ema50","rsi","rsi7","atr","macd","macd_signal","perf_w","perf_1m",
           "perf_3m","perf_ytd","tv_recommend","tv_recommend_ma"],tv,real_time=True)
    usty=raw.get("usty",{})
    fv=raw.get("fred",{}).get("values",{}) or {}
    for k,sid in {"us10y":"DGS10","us02y":"DGS2","us30y":"DGS30","tips10":"DFII10","bei10":"T10YIE"}.items():
        # 最新一手源若完全过期，不偷换为同样过期缓存；备份本身也需过门槛
        if usty.get(k) is not None:
            obs=usty.get("real_asof",usty.get("asof")) if k=="tips10" else usty.get("asof")
            apply([k],usty,obs)
            if k=="bei10" and parsedate(usty.get("asof"))!=parsedate(usty.get("real_asof",usty.get("asof"))):
                i[k]=None; q[k].update(status="unknown",reason="名义与实际收益率非同日，禁止相减")
        else:
            f=raw.get("fred",{}); apply([k],dict(f,source="FRED · "+sid),(fv.get(sid) or {}).get("asof"))
    # 5日变化来自同日官方曲线；没有合格最新值不留陈旧动量
    for k,parent in [("tips10_prev5d","tips10"),("us10y_prev5d","us10y")]:
        q[k]=dict(q.get(parent,{}))
        if i.get(parent) is None: i[k]=None
    b=raw.get("bls",{}); bv=b.get("values",{}) or {}
    for k,sid,fid in [("cpi_yoy","CUUR0000SA0","CPIAUCSL"),("core_cpi_yoy","CUUR0000SA0L1E","CPILFESL"),("unrate","LNS14000000","UNRATE")]:
        child=bv.get(sid,{})
        if b.get("status") in {"ok","stale"} and child.get("status")=="ok" and child.get("value") is not None:
            apply([k],b,child.get("asof"),max_days=95)
            if k=="cpi_yoy":   # 环比与同比同源，但环比观察期是最新指数所属月份
                apply(["cpi_mom"],b,child.get("index_period") or child.get("asof"),max_days=95)
        else:
            backup=raw.get("fred",{})
            apply([k],dict(backup,source="FRED备份 · "+fid),(fv.get(fid) or {}).get("asof"),max_days=95)
    # payems/dxy_broad/debt_gdp/rrp 已由静态核录/纽约联储一手源接管，不在 FRED 实时缓存准入（见下方专用块）
    fred_map={"fed_funds":("DFF",5),
              "net_interest_tn":("A091RC1Q027SBEA",160),"wti":("DCOILWTICO",7),
              "sofr":("SOFR",5),"iorb":("IORB",5)}
    # hy_oas 已由 ICE BofA/FRED 静态快照接管；pce_yoy/core_pce_yoy/nfci/fed_balance
    # 由 BEA/芝加哥联储/H.4.1 一手源接管；均不再走已退出的 FRED 实时准入。
    ex=raw.get("extra",{}) or {}
    def ex_source(group, fallback_sid):
        d=ex.get(group) or {}
        if d.get("status") in {"ok","stale"}:
            return dict(d,source=d.get("source","一手官方源"),asof=d.get("asof")), d.get("asof")
        f=raw.get("fred",{})
        return dict(f,source="FRED · "+fallback_sid), (fv.get(fallback_sid) or {}).get("asof")
    # 一手官方源字段：优先按其自身来源/观察期准入，失败才回退 FRED
    primary={"fed_funds":("nyfed_rates","DFF",5),
             "sofr":("nyfed_rates","SOFR",5),
             "iorb":("nyfed_rates","IORB",5),
             "wti":("eia_wti","DCOILWTICO",7),
             "debt_tn":("fiscal","GFDEBTN",160),
             "net_interest_tn":("fiscal","A091RC1Q027SBEA",160)}
    for k,(grp,sid,days) in primary.items():
        src,obs=ex_source(grp,sid)
        if grp=="nyfed_rates":
            subkey={"fed_funds":"fed_funds_target","iorb":"iorb","sofr":"sofr"}.get(k,k)
            nr=((ex.get("nyfed_rates") or {}).get("rates") or {}).get(subkey) or {}
            obs=nr.get("asof") or obs
        elif grp in ("eia_wti","fiscal"):
            obs=(ex.get(grp) or {}).get("asof") or obs
        apply([k],src,obs,max_days=days)
    for k,(sid,days) in fred_map.items():
        if k in primary: continue
        apply([k],dict(raw.get("fred",{}),source="FRED · "+sid),(fv.get(sid) or {}).get("asof"),max_days=days)
    # FRED 断连序列：值由静态核录快照接管（fred_static），按各自观察期准入；
    # 快照节点带 status=ok/source/asof。观察期用快照自身 asof，失败则保留 unknown。
    fs=ex.get("fred_static") or {}
    static_fred={"dxy_broad":("DTWEXBGS",7),"payems":("PAYEMS",95),
                 "debt_gdp":("GFDEGDQ188S",160)}
    if fs.get("status") in {"ok","stale"}:
        for k,(sid,days) in static_fred.items():
            node=fs.get(sid) or {}
            if node.get("status") in {"ok","stale"}:
                # 继承父级 _ts（快照读取时间戳），否则 apply 会因来源未重验而拒绝
                src=dict(node,_ts=node.get("_ts") or fs.get("_ts"),source=node.get("source","FRED静态核录"))
                apply([k],src,node.get("asof"),max_days=days)
            else:
                # 静态快照中该序列缺失/失败：显式标 unknown，不从准入表消失
                apply([k],dict(fs,status="failed",source=fs.get("source","FRED静态核录")),None,max_days=days)
    else:
        # 整个静态快照失败：三个 FRED 断连字段均显式 unknown
        for k in static_fred:
            apply([k],dict(fs,status="failed",source=fs.get("source","FRED静态核录")),None,max_days=static_fred[k][1])
    # rrp：值由 FRED RRPONTSYD 或纽约联储一手操作结果提供（二者单位均为十亿美元）。
    # 应用出口 FRED 断连时 asof 为空，改按 nyfed rrp 的来源/观察日准入。
    nr_all=(ex.get("nyfed_rates") or {})
    nr_rrp=(nr_all.get("rates") or {}).get("rrp") or {}
    fred_rrp=fv.get("RRPONTSYD") or {}
    if fred_rrp.get("asof"):
        apply(["rrp"],dict(raw.get("fred",{}),source="FRED · RRPONTSYD"),fred_rrp.get("asof"),max_days=5)
    elif nr_rrp.get("status") in {"ok","stale"} and i.get("rrp") is not None:
        src=dict(nr_rrp,_ts=nr_rrp.get("_ts") or nr_all.get("_ts"),source=nr_rrp.get("source","纽约联储逆回购操作"))
        apply(["rrp"],src,nr_rrp.get("asof"),max_days=5)
    else:
        apply(["rrp"],dict(nr_rrp or fred_rrp,status="failed",source=nr_rrp.get("source","纽约联储逆回购")),None,max_days=5)
    # 其余一手官方字段，按各自来源/观察期单独准入
    extra_sources={
        "rrp_bn": ("nyfed_rates","rrp","asof",5),
        "global_etf": ("wgc","global_etf","asof",40),
        "wgc_spot": ("wgc","spot","asof",1),
        "lbma_am": ("lbma",None,"asof",5),
        # 第二批一手源：BEA核心PCE、芝加哥联储NFCI、美联储H.4.1资产、WGC央行月度净购金
        "core_pce_yoy": ("bea_core_pce",None,"asof",100),
        "pce_yoy": ("bea_core_pce",None,"asof",100),
        "nfci": ("chicago_nfci",None,"asof",21),
        "nfci_credit": ("chicago_nfci",None,"asof",21),
        "fed_balance": ("fed_balance",None,"asof",21),
        "global_cb_monthly_t": ("wgc_cb_monthly",None,"asof",70),
        # ICE BofA 高收益债 OAS：静态快照抓取（应用运行时不联网）
        "hy_oas": ("hy_oas_static",None,"asof",7),
        # 通胀意外：BEA实际值减同口径事前共识，静态核录快照；观察期取发布日
        "pce_surprise": ("pce_surprise_static",None,"release_date",45),
    }
    # 这些一手源失败时必须显式标未知（无其他回退路径），不能从准入表消失
    strict_unknown_on_fail={"core_pce_yoy","pce_yoy","nfci","nfci_credit",
                            "fed_balance","global_cb_monthly_t","hy_oas","pce_surprise"}
    for k,(grp,sub,obskey,days) in extra_sources.items():
        d=ex.get(grp) or {}
        node=(d.get(sub) or {}) if sub else d
        if node.get("status") in {"ok","stale"}:
            src=dict(d,source=d.get("source","一手官方源"))
            apply([k],src,node.get(obskey) or d.get(obskey),max_days=days)
        elif k in strict_unknown_on_fail:
            apply([k],dict(d,status="failed",source=d.get("source","一手官方源")),None,max_days=days)
        # 其余字段保留原observe/manual回退准入，不在此改动
    c=raw.get("cftc",{})
    apply(["cftc_net","cftc_dd","cftc_down_weeks","cftc_up_weeks","cftc_long","cftc_short","cftc_oi","cftc_net_oi_pct"],c,c.get("asof"),max_days=12)
    # 旧缓存标错 combined 口径，不允许偷偷当作同系列新值
    if "仅期货" not in c.get("caliber","") and "Futures Only" not in c.get("caliber",""):
        for k in ("cftc_net","cftc_dd","cftc_down_weeks","cftc_up_weeks","cftc_long","cftc_short","cftc_oi","cftc_net_oi_pct"):
            i[k]=None; q[k].update(status="unknown",reason="旧CFTC缓存系列署名错误，需重新从官方仅期货文件采集")
    us=raw.get("ust",{})
    apply(["debt_now_tn"],us,us.get("asof"),max_days=7)
    apply(["avg_rate"],us,us.get("avg_rate_asof",us.get("asof")),max_days=65)
    mv=raw.get("manual",{}).get("values",{}).get("items",{}) or {}
    manual_map={"cb_reserve_share":("gold_share_of_reserves",65),
                "sge_au9999":("sge_au9999",5),"jewelry":("jewelry_price",2),"recent_low":("recent_low",20),
                "year_low":("year_low",400),"brent":("brent",5),"core_pce_manual":("core_pce_aug",95)}
    # 一手源失败的字段回退到人工核验源准入
    fallback_manual={"global_etf":("global_etf_holding",65),"lbma_am":("lbma_am",5)}
    for k,(mk,days) in fallback_manual.items():
        if q.get(k,{}).get("status")=="valid": continue
        item=mv.get(mk,{})
        source=dict(item,status="ok",_ts=raw.get("manual",{}).get("_ts"))
        if item.get("verification_status")=="verified":
            checked=item.get("verified_at")
            try: source["_ts"]=datetime.fromisoformat(checked.replace("Z","+00:00")).timestamp()
            except (ValueError,AttributeError): pass
            if not item.get("url"): source["verification_status"]="unverified"
        apply([k],source,item.get("asof"),max_days=days,manual=True)
    for k,(mk,days) in manual_map.items():
        item=mv.get(mk,{})
        # manual必须有原文URL和核验时间；老记录只显示审计，不继续扮成实时数据
        source=dict(item,status="ok",_ts=raw.get("manual",{}).get("_ts"))
        if item.get("verification_status")=="verified":
            checked=item.get("verified_at")
            try: source["_ts"]=datetime.fromisoformat(checked.replace("Z","+00:00")).timestamp()
            except (ValueError,AttributeError): pass
            if not item.get("url"): source["verification_status"]="unverified"
        apply([k],source,item.get("asof"),max_days=days,manual=True)
    # —— 自动一手源准入：中国央行黄金储备（外汇局官方储备资产 XLSX，月度）——
    pg=ex.get("pboc_official") or {}
    if pg.get("status")=="ok":
        apply(["cb_monthly_t","cb_streak","cb_reserve_tonnes"],pg,pg.get("asof"),max_days=70)
    else:
        # 官方源失败时才回退人工核录，且仍需通过 manual 证据校验
        for k,(mk,days) in {"cb_monthly_t":("pboc_gold_reserve",65),
                            "cb_streak":("pboc_gold_reserve",65)}.items():
            item=mv.get(mk,{})
            source=dict(item,status="ok",_ts=raw.get("manual",{}).get("_ts"))
            if item.get("verification_status")=="verified":
                try: source["_ts"]=datetime.fromisoformat(str(item.get("verified_at")).replace("Z","+00:00")).timestamp()
                except (ValueError,AttributeError): pass
                if not item.get("url"): source["verification_status"]="unverified"
            apply([k],source,item.get("asof"),max_days=days,manual=True)
    # —— 自动一手源准入：FOMC 三分支概率（CBOT 联邦基金期货自算）——
    fpp=ex.get("fomc_prob") or {}
    prob_keys=["prob_hike","prob_hold","prob_cut","prob_hike_25","prob_hike_50","prob_cut_25","prob_dec_hike"]
    apply(prob_keys,fpp,fpp.get("asof"),max_days=45)
    # 概率必须指向尚未到期、且与官方日历一致的下一会议，否则整体置未知
    if any(i.get(k) is not None for k in prob_keys):
        mt=parsedate(fpp.get("meeting"))
        nd=parsedate(raw.get("policy",{}).get("next_meeting_end"))
        bad = mt is None or mt<=today or (nd is not None and mt!=nd)
        for k in prob_keys:
            if bad:
                i[k]=None; q[k].update(status="unknown",
                    reason="概率须匹配官方下一会议且未到期（会议=%s，日历=%s）"%(fpp.get("meeting"),raw.get("policy",{}).get("next_meeting_end")))
            elif not (isinstance(i.get(k),(int,float)) and 0<=i[k]<=100):
                i[k]=None; q[k].update(status="unknown",reason="概率须落在 0–100%")
    sp=raw.get("spdr",{})
    apply(["spdr","spdr_chg"],sp,sp.get("asof"),max_days=5)
    # 旧的单一幅度人工概率已由自算三分支取代；未获准入时保持未知
    for k in ("prob_oct_hold",):
        if i.get(k) is not None:
            i[k]=None; q[k]={"status":"unknown","reason":"旧人工概率未获准入，已由 CBOT 期货自算三分支取代"}
    # 附加一手观测：明确来源/观察期，只作交叉核对，不进入评分覆盖
    nrates=(ex.get("nyfed_rates") or {})
    nr=nrates.get("rates") or {}
    observe={
        "effr": ("纽约联储 EFFR 官方参考利率", nr.get("effr")),
        "obfr": ("纽约联储 OBFR 官方参考利率", nr.get("obfr")),
        "tgcr": ("纽约联储 TGCR 官方参考利率", nr.get("tgcr")),
        "rrp_bn": ("纽约联储逆回购操作余额", nr.get("rrp")),
        "usd_per_eur": ("ECB 官方美元参考汇率", ex.get("ecb_fx")),
        "ff_implied_rate": ("CBOT 联邦基金期货隐含政策利率(非FedWatch概率)", ex.get("ff_futures")),
    }
    for k,(label,node) in observe.items():
        node=node or {}
        ok=node.get("status") in {"ok","stale"} and finite(i.get(k))
        q[k]={"status":"valid" if ok else "unknown",
              "source":label if ok else "暂无合格一手来源",
              "asof":str(node.get("asof") or ""),
              "reason":"" if ok else "一手源未取得或数值缺失",
              "observation_only":True}

    valid=sum(v["status"]=="valid" for v in q.values())
    return {"fields":q,"valid_count":valid,"total_count":len(q),"checked_at":now.isoformat(),
            "note":"抓取时刻不是交易所报价时刻；缓存新鲜不等于观察期新鲜。缺失/过期/口径未核验均为未知，而非未触发。"}


def verified_views(raw):
    views=[]
    for v in raw.get("manual",{}).get("values",{}).get("views",[]) or []:
        domain=urlparse(v.get("url","")).hostname or ""
        allowed=any(domain==d or domain.endswith("."+d) for d in ALLOWED_DOMAINS)
        if allowed and v.get("verification_status")=="verified" and v.get("date"):
            views.append(v)
    return views


def history_series(raw,key):
    """与六日表共用逐条准入；未完成、发布晚于日截止或失败源不能升级为确认。"""
    import historical
    hist=raw.get("history",{})
    series=hist.get("records",{}).get(key,[]) if isinstance(hist.get("records"),dict) else []
    if not series:
        series=hist.get("series",{}).get(key,[]) if isinstance(hist.get("series"),dict) else []
    current=datetime.now(timezone.utc).astimezone(NY)
    dates,_=historical._calendar_dates(hist,current)
    expected=dates[-1] if dates else None
    # 数据集中原始最大日期（不管是否被逐条准入）：用于区分"数据自然截止"与
    # "当天记录存在但被准入拒绝"。后者不能退回旧数据冒充当前确认。
    raw_max=None
    for r in series:
        d=parsedate(r.get("date"))
        if d is not None and (raw_max is None or d.isoformat()>raw_max): raw_max=d.isoformat()
    out=[]
    for r in series:
        day=parsedate(r.get("date"))
        # 前视防御：核录数据不得晚于系统推算的当前交易日。
        if day is None or day.isoformat()>expected: continue
        normalized=dict(r,asof=r.get("asof",day.isoformat()),value=r.get("value",r.get("close",r.get(key))))
        value,meta=historical._daily_cell(key,day.isoformat(),{day.isoformat():normalized},hist)
        if value is not None:
            out.append(dict(normalized,date=day.isoformat(),value=value,admission_status=meta["status"]))
    out=sorted(out,key=lambda r:r["date"])
    if not out: return []
    actual_end=out[-1]["date"]
    # 当天记录本应存在却被逐条准入拒绝（未完成/发布迟到/源失败）→ 不接受旧数据补位。
    if expected is not None and raw_max is not None and raw_max>=expected and actual_end!=expected:
        return []
    lag=(parsedate(expected)-parsedate(actual_end)).days if expected else 0
    # 陈旧超限：超出容忍窗口仍保持 unknown，绝不拿过期数据冒充当前确认。
    if lag>HISTORY_SNAPSHOT_MAX_LAG_DAYS: return []
    # 同一天矛盾记录也不能在告警路径中择一
    dedup=historical._dedupe(out)
    if any(r.get("status") in {"conflict","invalid"} for r in dedup): return []
    # 让下游信号能标注"数据截至哪天、相对当前交易日滞后多久"，避免静态快照被误读为实时。
    if lag>0:
        for rec in dedup:
            rec["_confirm_asof"]=actual_end
            rec["_lag_days"]=lag
    return dedup


def build_alerts(i,quality,raw):
    signals=[]
    def add(k,name,group,cur,op,thr,unit,desc,condition=None,required=(),kind="confirm",reason_override=None):
        known=all(i.get(x) is not None for x in required)
        fired=bool(condition) if known and condition is not None else None
        status="triggered" if fired is True else "clear" if fired is False else "unknown"
        default_reason="缺少合格序列、收盘确认或原文预期；不计作未触发" if fired is None else "公开规则满足" if fired else "公开规则未满足"
        signals.append({"id":k,"name":name,"group":group,"current":cur,"op":op,"threshold":thr,"unit":unit,"desc":desc,
                        "fired":fired,"status":status,"kind":kind,"counts":kind=="confirm",
                        "reason":reason_override or default_reason})
    tips=i.get("tips10"); prev=i.get("tips10_prev5d"); t_hist=raw.get("usty",{}).get("history",[]) or []
    ts=[r.get("tips10") for r in t_hist if finite(r.get("tips10"))][-2:]
    add("B1","实际利率持续回落","rates",tips,"<",2.5,"%","连续2个官方观察日低于2.50%，且较5观察日前下降至少10bp；水平与动量同时确认",
        tips<2.5 and tips-prev<=-0.10 and all(x<2.5 for x in ts) if tips is not None and prev is not None and len(ts)==2 else None,("tips10","tips10_prev5d"))
    up=i.get("cftc_up_weeks")
    add("B2","期货净多头两周回升","position",up,">=",2,"周","仅期货同口径连续两周净多头增加；额外区分新增多头与空头回补",up>=2 if up is not None else None,("cftc_up_weeks",))
    e=i.get("spdr_chg")
    add("B3","ETF持续净流入","position",e,">",0,"吨","需官方同口径5交易日累计份额/吨数净增；旧月度变化不替代5日确认",e>0 if e is not None and i.get("spdr_change_basis")=="5_sessions" else None,("spdr_chg",))
    gold=history_series(raw,"gold")
    gold_note=history_lag_note(gold)
    above=[]
    ema_warm=0
    # EMA20(α=2/21)在约20个交易日种子影响即衰减到可忽略；理想60日预热更稳。
    # 已核录真实序列达21~59日时用可用长度预热并标注深度，仍不足20日则保持未知，
    # 不用盘中/回算假数据填充。>=60日时与原有设计完全一致。
    if len(gold)>=21:
        ema=gold[0]["value"]; alpha=2/21
        for row in gold:
            ema=row["value"]*alpha+ema*(1-alpha); above.append(row["value"]>ema)
        ema_warm=len(gold)
    b4_reason=("公开规则满足" if all(above[-2:]) else "公开规则未满足") if len(above)>=2 else \
              "缺少合格日线序列；不计作未触发"
    if 21<=ema_warm<60 and len(above)>=2:
        b4_reason+=f"；EMA20以{ema_warm}个已核录日预热（低于60日设计值，判定为观察级）"
    add("B4","EMA20两次收盘确认","price",i.get("gold"),">",i.get("ema20"),"美元",
        f"连续2个已完成日收盘高于各自EMA20（预热{ema_warm}日；设计60日），盘中站上仅观察{gold_note}",
        all(above[-2:]) if len(above)>=2 else None,("gold",),reason_override=b4_reason)
    # 历史序列的美元指数键为 dxy（DX 期货核录 + 东财即期 DXY 补齐）。
    # 原 usdidx 衍生指数行已删除（无合格源、长期整列缺失），不再作回退，避免用死键掩盖缺数。
    dx = history_series(raw,"dxy")
    dm=(dx[-1]["value"]/dx[-6]["value"]-1)*100 if len(dx)>=6 else None
    add("B5","美元水平与动量转弱","fx",i.get("dxy"),"<",101,"点","DXY低于101并较5交易日前下跌至少0.5%；不能只盯固定水平",
        i["dxy"]<101 and dm<=-.5 if i.get("dxy") is not None and dm is not None else None,("dxy",))
    pr=i.get("prob_dec_hike")
    add("B6","下一会议紧缩概率下降","rates",pr,"<",40,"%","有效下一会议加息概率低于40%；必须标注会议、核验时间与市场概率口径",pr<40 if pr is not None else None,("prob_dec_hike",))
    rsi=i.get("rsi")
    add("B7","RSI超卖观察（不计确认）","price",rsi,"<",30,"RSI","RSI<30只说明超卖，不等于底部，更不能与EMA重复投票触发加仓",rsi<30 if rsi is not None else None,("rsi",),kind="observe")
    prior=gold[:-1][-20:] if len(gold)>=21 else []
    lows=[r.get("low") for r in prior if finite(r.get("low"))]
    prior_low=min(lows) if len(lows)==20 else None
    last=gold[-1]["value"] if gold else None
    add("R1","跌破前20日低点（日收盘）","price",last,"<",prior_low,"美元","参考低点排除触发当日；日收盘跌破才确认，修复滚动52周低点会自我更新的不可触发问题"+gold_note,
        last<prior_low if last is not None and prior_low is not None else None,())
    add("R2","实际利率上行共振","rates",tips,">",3,"%","实际利率>3.00%或5个观察日上行≥20bp；不与同组政策概率重复累计共振",
        tips>3 or tips-prev>=.20 if tips is not None and prev is not None else None,("tips10","tips10_prev5d"))
    add("R3","美元走强确认","fx",i.get("dxy"),">",104,"点","DXY>104或5日涨幅≥1%；利率/美元共同走强比单一水平更重要",
        i["dxy"]>104 or dm>=1 if i.get("dxy") is not None and dm is not None else None,("dxy",))
    np=i.get("cftc_net_oi_pct")
    add("R4","期货去杠杆","position",np,"<",20,"%净多/OI","用净多/OI比例及连续下降替代15万手绝对阈值，避免历史制度口径漂移",
        np<20 and i.get("cftc_down_weeks",0)>=2 if np is not None and i.get("cftc_down_weeks") is not None else None,("cftc_net_oi_pct","cftc_down_weeks"))
    surprise=i.get("pce_surprise")
    add("R5","通胀意外→利率传导","rates",surprise,">",0.1,"百分点","需实际值减同口径事前共识≥0.1pp，并实际利率上行；PCE水平>3.2%不能冒充超预期",
        surprise>=.1 and tips>prev if surprise is not None and tips is not None and prev is not None else None,("pce_surprise","tips10","tips10_prev5d"))
    add("R6","紧缩预期强化","rates",pr,">",80,"%","有效下一会议加息概率>80%，与R2/R5同组去重",pr>80 if pr is not None else None,("prob_dec_hike",))
    # 周末已经结束的上周收盘；比较基准取已核录的已完成周（不含进行中的本周）。
    # 理想为5个周五（取前4周）；已核录序列仅4个周五时以前3周为基准并标注，
    # 少于4个周五仍保持未知，不把盘中报价当周线收盘。
    weeks={}
    for row in gold:
        day=parsedate(row["date"])
        if day.weekday()==4: weeks[day]=row["value"]
    ws=sorted(weeks)
    wk_note="前4周"
    if len(ws)>=5:
        base=ws[-5:-1]; wk_note="前4周"
    elif len(ws)==4:
        base=ws[:-1]; wk_note="前3周（少于5个已核录周五，观察级）"
    else:
        base=[]
    wklevel=min(weeks[d] for d in base) if base else None
    wk=weeks[ws[-1]] if ws else None
    add("R7","周线收盘趋势破坏","price",wk,"<",wklevel,"美元",
        f"最新已结束周收盘低于{wk_note}周收盘低点（已核录{len(ws)}个周五）；不把盘中报价当周线收盘{gold_note}",
        wk<wklevel if wk is not None and wklevel is not None else None,())
    previous_low=gold[-1].get("low") if gold and finite(gold[-1].get("low")) else None
    add("O1","盘中跌破上一已完成日低点","price",i.get("gold"),"<",previous_low,"美元",
        "盘中价低于上一供应商已完成日低点，仅为风险观察；不冒充日/周收盘确认"+gold_note,
        i["gold"]<previous_low if i.get("gold") is not None and previous_low is not None else None,("gold",),kind="observe")
    bull=[s for s in signals if s["id"].startswith("B") and s["counts"] and s["fired"] is True]
    bear=[s for s in signals if s["id"].startswith("R") and s["counts"] and s["fired"] is True]
    bg=set(s["group"] for s in bull); rg=set(s["group"] for s in bear)
    nb,nr=len(bull),len(bear)
    conflict=bool(bull and bear)
    essential=all(i.get(k) is not None for k in ("gold","tips10","dxy"))
    known=sum(s["status"]!="unknown" for s in signals if s["counts"])
    unknown=sum(s["status"]=="unknown" for s in signals if s["counts"])
    if conflict:
        level,action="多空冲突","两侧确认同时触发；暂停方向性加仓，先检查传导与时间尺度。"
    elif not essential:
        level,action="数据不足","关键行情/实际利率/美元不全；未知不等于中性，不生成方向性执行建议。"
    elif len(rg)>=2:
        level,action="下行警戒","至少两个独立因子组恶化；先控制风险，不用慢变量托底抵消短线破位。"
    elif len(bg)>=3 and "price" in bg and ("rates" in bg or "fx" in bg) and "position" in bg:
        level,action="反转确认（规则）","价格＋宏观＋资金三个独立组确认；仍须通过事件、流动性和风险预算门槛。"
    elif bg:
        level,action="反转观察","部分因子改善，但未构成价格＋宏观＋资金完整链条。"
    elif rg:
        level,action="单因子警戒","单一独立组恶化，不把相关信号数当独立证据。"
    elif unknown:
        level,action="条件待确认","已知条件未共振，但仍有缺失条件；不能宣称全部信号未触发或方向中性。"
    else:
        level,action="暂无共振","有效已知条件未形成独立共振，不代表风险消失。"
    return {"signals":signals,"bull_count":nb,"bear_count":nr,"bull_total":6,"bear_total":7,
            "bull_names":[s["name"] for s in bull],"bear_names":[s["name"] for s in bear],
            "bull_groups":sorted(bg),"bear_groups":sorted(rg),"level":level,"action":action,
            "known_count":known,"unknown_count":unknown,"conflict":conflict,
            "note":"13项确认＋2项风险观察（超卖/盘中破位）；实际利率/政策/通胀同组去重，CFTC/ETF同组去重，价位/周线同组去重。"}


def build_transmission(i,raw,al,sc):
    def delta(a,b): return round((i[a]-i[b])*100,1) if i.get(a) is not None and i.get(b) is not None else None
    rate=delta("tips10","tips10_prev5d"); nominal=delta("us10y","us10y_prev5d")
    bei_delta=round(nominal-rate,1) if nominal is not None and rate is not None else None
    basis=round(i["comex"]-i["gold"],2) if i.get("comex") is not None and i.get("gold") is not None else None
    cn=round(i["gold"]*i["usdcnh"]/31.1034768,2) if i.get("gold") is not None and i.get("usdcnh") is not None else None
    premium=round((i["sge_au9999"]/cn-1)*100,2) if cn and i.get("sge_au9999") is not None else None
    # SOFR/IORB 实际值来自纽约联储一手源(extra.nyfed_rates)，非 FRED 实时缓存
    # （应用出口 FRED 断连，raw.fred.values 长期为空）。必须从真实数据源取观察日：
    # 同观察日才相减；不同日时尝试用 IORB 历史序列匹配 SOFR 当日，取不到仍保持 missing。
    nrates=((raw.get("extra") or {}).get("nyfed_rates") or {}).get("rates") or {}
    sf,ir=nrates.get("sofr") or {},nrates.get("iorb") or {}
    if not sf or not ir:
        # 回退：兼容以 fred.values 提供 SOFR/IORB 的数据源（历史/测试路径）
        fv=raw.get("fred",{}).get("values",{})
        sf=sf or fv.get("SOFR",{}); ir=ir or fv.get("IORB",{})
    funding=None
    funding_asof=None
    if i.get("sofr") is not None and i.get("iorb") is not None:
        sa,ia=sf.get("asof"),ir.get("asof")
        # 统一为 ISO 观察日再比较（IORB 的 asof 可能是 MM/DD/YYYY）
        def _iso_asof(x):
            if not x: return None
            d=parsedate(x)
            return d.isoformat() if d else None
        sa_i,ia_i=_iso_asof(sa),_iso_asof(ia)
        if sa_i and sa_i==ia_i:
            funding=round((i["sofr"]-i["iorb"])*100,1); funding_asof=sa_i
        else:
            # 尝试用 IORB 历史序列匹配 SOFR 当日（同日相减规则不放松）
            ihist=ir.get("history") or (ir.get("series") or [])
            iorb_day={_iso_asof(r.get("date") or r.get("asof")):r.get("value")
                      for r in ihist if isinstance(r,dict) and finite(r.get("value"))}
            matched=iorb_day.get(sa_i)
            if matched is not None:
                funding=round((i["sofr"]-matched)*100,1); funding_asof=sa_i
            else:
                # IORB 是美联储理事会设定的"阶梯式政策利率"：在生效日(effective_date)到
                # 下一调整日之间恒定，不是每日报价；PRATES 的 asof=LastUpdated 是发布日、
                # for_date 是前瞻计息期，均非该数值真正生效日。SOFR 观察日落在
                # [effective_date, for_date] 区间内时，IORB 现值就是 SOFR 当日生效利率，
                # 属同一政策状态、可以相减（对齐到 SOFR 观察日），不是拿两个不同日快照硬凑。
                # 生效日缺失或 SOFR 观察日早于生效日则仍保持 missing，不伪造同日口径。
                eff=_iso_asof(ir.get("effective_date"))
                fwd=_iso_asof(ir.get("for_date"))
                if eff and sa_i and eff<=sa_i and (not fwd or sa_i<=fwd):
                    funding=round((i["sofr"]-i["iorb"])*100,1); funding_asof=sa_i
    cf=raw.get("cftc",{}).get("history",[])
    flow_detail="持仓序列不足"
    if len(cf)>=2 and i.get("cftc_net") is not None:
        dl=cf[-1]["long"]-cf[-2]["long"]; ds=cf[-1]["short"]-cf[-2]["short"]
        flow_detail=f"最新周多头变化 {dl:+,} 手、空头变化 {ds:+,} 手；净多回升来源需区分新增多头和空头回补"
    # 宏观意外→政策预期：PCE 同比实际值减事前共识已由静态核录快照接入(pce_surprise)，
    # 同口径共识+发布日+来源齐备即视为该链环节可用；FedWatch 会议概率由 policy 事件树单列。
    ps=i.get("pce_surprise")
    # surprise 环节的核心是"有同口径意外值"；实际利率传导由 rates 环节单独判定，
    # 不作为本环节是否接通的前置条件（否则 pce_surprise 有效却被 rates 缺失连带隐藏）。
    surprise_ready=ps is not None
    surprise_reading=(f"PCE同比实际−共识 {ps:+.1f}pp（同口径已核录）；实际利率5观察日 {rate if rate is not None else '—'} bp"
                      if ps is not None else "缺同口径事前共识；不直接以通胀水平判方向")
    # 期限溢价(ACM模型估算静态快照)：名义利率的另一路分解——名义 = 风险中性利率 + 期限溢价。
    # 用于区分长端上行由政策利率预期驱动还是财政/久期风险补偿驱动；慢变量、不参与三值判定。
    tp=i.get("term_premium")
    tp_reading=""
    if finite(tp):
        parts=[f"ACM期限溢价 {tp:.2f}%"]
        if finite(i.get("term_premium_prev")):
            parts.append(f"(前值{i['term_premium_prev']:.2f}%)")
        if finite(i.get("risk_neutral_rate")):
            parts.append(f"；风险中性利率 {i['risk_neutral_rate']:.2f}%")
            if finite(i.get("risk_neutral_prev")):
                parts.append(f"(前值{i['risk_neutral_prev']:.2f}%)")
        if i.get("term_premium_asof"):
            parts.append(f"；截至{i['term_premium_asof']}")
        parts.append("·模型估算非实时、不评分")
        tp_reading="".join(parts)
    rows=[
        {"key":"surprise","name":"宏观意外→政策预期","path":"CPI/PCE/非农实际−事前共识 → 下一会议路径 → 2Y/实际利率 → 黄金",
         "status":"ready" if surprise_ready else "missing","reading":surprise_reading,"condition":"公布值/共识均带时间和指标单位，超预期后再观察市场反应，不直接以通胀水平判方向"},
        {"key":"rates","name":"利率拆分与动量","path":"10Y名义 = 10Y实际＋BEI；另有 ACM 口径：名义 = 风险中性利率＋期限溢价，先判上行由谁驱动",
         "status":"ready" if rate is not None and bei_delta is not None else "missing","reading":f"5观察日实际变化 {rate if rate is not None else '—'} bp；名义 {nominal if nominal is not None else '—'} bp；BEI {bei_delta if bei_delta is not None else '—'} bp"+(f"。{tp_reading}" if tp_reading else ""),
         "condition":"同日曲线相减，名义上行不必然利空；实际利率上行通常构成机会成本压力，期限溢价上行则偏财政/久期风险补偿、对黄金抗主权信用风险偏支撑，但均不证明单次金价变化原因"},
        {"key":"risk","name":"避险需求与美元流动性挤压","path":"风险冲击 → VIX/HY OAS/SOFR−IORB → 初期卖金补保证金 vs 后期避险增配",
         "status":"ready" if funding is not None and i.get("hy_oas") is not None else "missing","reading":f"VIX {i.get('vix') if i.get('vix') is not None else '—'}；HY OAS {i.get('hy_oas') if i.get('hy_oas') is not None else '—'}%；融资利差 {funding if funding is not None else '—'} bp",
         "condition":"VIX不是融资流动性的替代；SOFR与IORB必须同观察日再相减，需信用利差/融资利差共同确认，流动性缺失时不自动批准执行"},
        {"key":"position","name":"配置流入 vs 空头回补","path":"CFTC多空拆分/OI归一化＋ETF份额净流 → 价格收盘确认",
         "status":"ready" if (i.get("cftc_net") is not None and len(cf)>=2) else ("partial" if i.get("cftc_net") is not None else "missing"),"reading":flow_detail,
         "condition":"COT是周二观察、之后公布；没有实际公布时间不得回填过去交易日。ETF持仓上涨需拆份额而非价格推升AUM"},
        {"key":"official","name":"央行与财政慢变量","path":"全球央行净购金/售金＋债务/实际财政约束 → 中长期风险溢价",
         "status":"ready" if (i.get("global_cb_monthly_t") is not None or i.get("debt_gdp") is not None) else "missing",
         "reading":"；".join([x for x in [
             (f"全球央行月度净购金 {i['global_cb_monthly_t']:g} 吨" if i.get("global_cb_monthly_t") is not None else None),
             (f"联邦债务/GDP {i['debt_gdp']:.1f}%" if i.get("debt_gdp") is not None else None)] if x]) or "中国单一央行不能代理全球央行；债务存量高不意味着政策被迫转向",
         "condition":"补全球央行净需求与卖方供应、期限溢价/政策可承受性；季度/月度数据不替代日内反转条件"},
        {"key":"physical","name":"实物与期现价差","path":"期现基差/合约月份＋人民币汇率 → 国内基础金价/同时间实物升贴水",
         "status":"partial" if basis is not None else "missing","reading":f"GC连续合约−XAU报价差 {basis if basis is not None else '—'} 美元；国际价换算 {cn if cn is not None else '—'} 元/克；国内升水 {premium if premium is not None else '—'}%",
         "condition":"连续合约报价不是固定到期结算；不同时间/地点价格不可声称套利。汇率敏感度dln人民币金价≈dln美元金价＋dlnUSD/CNY"},
        {"key":"execution","name":"信号→执行→失效复核","path":"质量门槛 → 独立因子确认 → 事件冷静期 → ATR/风险预算 → 止损与复核",
         "status":"blocked" if al['level']!="反转确认（规则）" or sc.get("coverage",0)<.7 else "conditional",
         "reading":f"模型原始权重覆盖 {sc.get('coverage',0)*100:.0f}%；{al['unknown_count']}个确认条件未知；{al['level']}",
         "condition":"默认不执行。只有共振、覆盖≥70%、无冲突、事件日历完整且流动性已验证后才评估仓位；加仓不由目标价高于现价批准"},
    ]
    return {"rows":rows,"rate_change_bp":rate,"bei_change_bp":bei_delta,"funding_spread_bp":funding,"funding_asof":funding_asof,
            "cny_gold_per_g":cn,"basis_usd":basis,"domestic_premium_pct":premium,
            "execution_allowed":False,"execution_note":"研究工具不下单；事件/预期或融资数据缺失时，执行门槛保持关闭。",
            "risk_formula":"在用户确认风险预算、合约单位及止损后：最大盎司数 = 可承受亏损(美元) ÷ (止损距离(美元/盎司)+预估滑点)。参考止损距离不小于2×ATR；人民币预算须先用有效汇率换算，另计跳空/杠杆/相关敞口。",
            "audit_note":"已补条件分支与数据接口；标记missing的是尚未取得合格证据，不会以静态判断冒充数据已接通。"}
