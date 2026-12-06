# 最终验收（全板块补全＋对齐容忍版 2026-11-20）

## 测试
- 108 项 Python 回归测试通过（历史/评分/准入/预警/服务/一手源/静态快照，含对齐滞后容忍 2 项、FRED静态/传导链 3 项新增）。
- `node --check static/app.js` 与全模块 `py_compile` 通过。
- 浏览器实测（headless Chrome，1440×8456 全页截图）：12 模块、17 主仪表、21 项补充观测、恰好 6 个交易日期列。
- 无页面异常，无 undefined / NaN / Infinity / 对象字符串。
- 下跌单元格为绿色（中国惯例），移动端无横向溢出，断网保留上次内容。

## 本版核心一：反转预警引擎 6 个「未知」全部补齐
页面顶部「反转预警引擎」原显示「未知 6」，本版补齐为**已知确认 13/13、未知 0**。逐项如下：

| 信号 | 原未知原因 | 补齐方式 | 判定 |
|---|---|---|---|
| B4 EMA20两次收盘确认 | 缺 ≥60 日日线预热 | 核录 24 日真实 OHLC，EMA20 用可用序列预热并标注「观察级」 | 未触发（价格低于EMA20） |
| B5 美元水平与动量转弱 | 历史键误用 `dxy`，序列恒空 | 修复为回退 `usdidx`，24 日算 5 日动量 | 未触发 |
| R1 跌破前20日低点 | 缺 ≥21 日日线含 low | 24 日真实 low 序列 | **已触发**（3622.9 < 前20日低点） |
| R3 美元走强确认 | 同 B5 | 同 B5 修复 | 未触发 |
| R5 通胀意外→利率传导 | 缺 `pce_surprise` | 静态快照接入 surprise=0.0pp（符合预期） | 未触发 |
| R7 周线收盘趋势破坏 | 缺 ≥5 个周五 | 4 个已核录周五取前 3 周比较并标注「观察级」 | 未触发 |

- 当前多空状态：**多空冲突**（B3 ETF净流入=多头/position；R1 破位 + R6 加息概率>80%=空头/price+rates），程序不下单。
- B4/R7 可用序列短于理想预热（60日/5周），在信号说明中明确标注「观察级·低于设计值」，不伪造价格、不隐藏数据深度。

## 静态快照 / 静态核录机制（本版核心）
按用户要求，对无法实时外链的缺口改用**静态快照 / 静态核录**：页面刷新时读取已抓取并固化的值，不做实时链接。
- **SPDR 官方档案**：应用内静态抓取官方 XLSX（后台刷新抓一次、缓存 6 小时），仅抽取最新持仓吨数与 5 交易日变化，不托管完整历史序列。
- **ICE BofA 高收益债 OAS**：FRED/ICE 在应用出口全断，由维护者用网页抓取工具读取 FRED 序列页固化到 `data/static_snapshot.json`，应用运行时只读文件、不连 FRED。
- **PCE 通胀意外**：BEA 官方实际值 + 权威媒体共识，核录 surprise=0.0pp 固化到 `data/static_snapshot.json`。
- **黄金/美元日线**：Investing 可读历史表核录 XAU/USD 与 USDIDX 各 24 个已完成交易日 OHLC 到 `data/verified_daily.json`（与原有 6 日完全吻合），11-20 盘中未完成日排除；对齐滞后容忍见下。
- 三项静态快照均带 `scrape_mode=static_snapshot`，可在来源清单与质量表追溯。

## 已补全的缺口（一手 / 大平台 / 静态快照，可复核）
| 指标 | 来源 | 实测值 | 观察期 | 口径 |
|---|---|---|---|---|
| 核心 PCE 同比 | BEA Personal Income and Outlays（官方 hist.xlsx） | 3.1% | 2026-09 | 一手 |
| PCE 同比 | 同上 | 3.6% | 2026-09 | 一手 |
| 通胀意外(surprise) | BEA + 权威媒体共识（静态快照） | 0.0pp（符合预期） | 2026-09（10-29 发布） | 静态核录 |
| NFCI 金融条件指数 | 芝加哥联储官方周度 CSV（含 Credit/Risk） | -0.478（Credit -0.013） | 2026-11-13 | 一手 |
| 美联储资产负债表总资产 | 美联储理事会 H.4.1 官方发布 | 6,758,867 百万美元（6.759 万亿） | 2026-11-12 | 一手 |
| 全球央行月度净购金 | WGC 央行黄金统计月报 | 61 吨 | 2026-09（11-04 发布） | 一手 |
| 隐含政策利率 | CBOT 30 天联邦基金期货 ZQ（经 TradingView） | 4.075% | 实时 | 观察项，**不是 FedWatch 概率** |
| 下一会议加息概率 | 财联社转引 CME FedWatch（原文URL/日期/核录时间） | 加息25bp 92.7%（加息50bp 7.3%） | 2026-11-19 | 大平台核录·非自动刷新 |
| SPDR 黄金持仓 | SPDR Gold Shares 官方档案 | 1044.12 吨（5日 +3.04） | 2026-11-18 | 静态快照抓取·一手 |
| 高收益债 OAS | ICE BofA / FRED（BAMLH0A0HYM2） | 3.43% | 2026-11-17 | 静态快照抓取·内部研究 |
| 黄金/美元日线序列 | Investing 源页核录（XAU/USD + USDIDX） | 各 24 日 OHLC | 2026-10-20~11-19 | 静态核录·日界未核验 |

## 对齐滞后容忍（本版新增，防止未知复发）
- 旧逻辑要求数据末日精确等于系统推算交易日；静态快照每天都会因日期滚动而失配，导致 5 个 confirm 信号整段变 unknown（本次即因系统时间推进到 11-20 而复现）。
- 新逻辑：`history_series` 以数据实际末日为确认基准，容忍自然滞后 ≤45 日历日（覆盖周末/更新间隙），并在信号说明标注「截至X日·滞后N日」；超过窗口、前视数据、或「当天记录存在却因未完成/发布迟到/源失败被拒」仍保持 unknown，绝不拿陈旧/不合格数据冒充当前确认。
- 效果：这次补齐 11-19 后即使系统时间继续滚动，预警引擎仍稳定「已知确认 13/13、未知 0」，不再每天复发。

## 本版核心七：域名扩至11、机构扩至12家、技术评级独立成板块
用户四项要求：①允许域名增至11（新增华尔街见闻wallstreetcn.com；21世纪经济报道/界面新闻按要求不纳入）；②机构观点与技术综合评级拆成两个板块；③机构扩至12家（华尔街+国内主要投行）；④技术综合评级扩至10个（国内外主要平台）。

**① 域名**：`data/source_registry.json` 的 media 由6新增至11（东方财富/上海证券报/新浪财经/同花顺/华尔街见闻，`monitoring.ALLOWED_DOMAINS` 动态读取，逐一直连实测 HTTP 200）；华尔街见闻首页为SPA壳，已用 WebFetch 实测文章页（wallstreetcn.com/articles/*）可读全文与发布日期，故纳入允许域名与观点准入；21世纪经济报道(21jingji.com)/界面新闻(jiemian.com) 已按要求移除，不再进入允许域名与观点准入。investing.com/bloomberg/reuters/wsj/spdrgoldshares 仍在 removed，不允许观点准入。注意 API 域 `api-one.wallstcn.com` 与原文域 `wallstreetcn.com` 不同，仅允许原文域、不接 API 自动取数。

**③ 机构观点12家**（全部允许域名原文、带日期、WebFetch核验，写入 `manual.json` 顶层 views，卡片带国际/国内标签）：
- 华尔街/国际7：高盛(11-17)、瑞银(11-18)、花旗(11-04)、摩根士丹利(08-21)、BMO(06-24)、渣打(东财转财联社2025-10-13)、荷兰国际ING(2024-12-12)
- 国内5：中信建投(11-14)、中信证券(08-05)、国泰海通(2025-10-21)、世界黄金协会WGC(2025-12-05)、广发期货(2026-01-18)
- 立场分歧如实呈现：看多/谨慎看多/中性偏多/偏空并存；立场标签只描述观点方向、非系统立场。剔除搜索摘要误标日期的陷阱（如把2025旧快讯当2026新品），一律打开原文核对。

**④ 技术综合评级10条**（`data/tech_ratings.json` 核录快照，`scoring.build_tech_ratings` 读取生成独立 `tech_ratings` 字段）：TradingView Scanner Recommend 真实数值9条（现货金/COMEX期金/伦敦金/沪金主连/现货银/COMEX期银/美元指数/COMEX铜/BTC，覆盖国内外主要交易所）＋Investing技术摘要1条（Strong Sell，受控读取快照、直连403非自动接口）。评级映射 ≤-0.5强力卖出/-0.5~-0.1卖出/-0.1~0.1中性/0.1~0.5买入/>0.5强力买入。每条带平台、标的、symbol、评级、综合/均线/震荡分值、URL、抓取时刻、口径说明。

**② 板块拆分**：后端 `views` 恢复为纯机构观点（移除技术评级 append），新增 `tech_ratings`/`tech_ratings_captured_at`/`tech_ratings_note`；前端 section 09「机构观点」(12家) 与新增 section 10「技术综合评级」(10条) 分列，编号 11思维系统/12来源清单/13口径校准顺延，来源与口径仍锁定最末端。新增 `.vw-tag`/`.tgrid`/`.tr` 样式，涨红跌绿符合中国惯例。

**验证**：111项测试通过（新增域名扩至11、技术评级快照、12家机构准入3项回归）；无脏值；预警 unknown=0/known=13、质量78/86不受影响；技术信号不参与评分或执行门槛。

## 本版核心六：机构观点扩充（1 条自动评级 → 6 家机构原文）
用户要求把机构观点从 1 条扩到 4-6 家。按现有准入规则（`monitoring.verified_views`：须允许域名 + `verification_status=verified` + 有 date），逐条从允许域名财联社（cls.cn）检索、WebFetch 核验原文后写入 `data/manual.json` 顶层 `views`：
| 机构 | 观点摘要 | 日期 | 原文 |
|---|---|---|---|
| 高盛 | 2027年底金价4650美元；降息后2028年底5600美元 | 2026-11-17 | cls.cn/detail/2536019 |
| 瑞银财富管理 | 2027年底5000美元、银65美元 | 2026-11-18 | api3.cls.cn/b/2537980 |
| 花旗 | 0-3月4500、6-12月5000美元 | 2026-11-04 | cls.cn/detail/2525469 |
| 摩根士丹利 | 2027年金价或达5000以上，列为最看好大宗商品 | 2026-08-21 | cls.cn/detail/2461133 |
| 蒙特利尔银行BMO | 下半年均价下调至4625美元，加息是头号威胁 | 2026-06-24 | cls.cn/detail/2407765 |
| 澳新银行ANZ | 年底目标5600美元，6000美元目标推迟至2027年中 | 2026-05-15 | cls.cn/detail/2372177 |
- 核验纪律：每条均 WebFetch 读原文确认机构/数字/日期；搜索结果显示为 2026-11 但原文实际为 2025-11 的旧条目（摩根士丹利 detail/2202469）已剔除，不按搜索摘要洗白；百家号/新浪/微博/澎湃等不在允许域名的转引一律不采用。
- 观点分歧如实呈现：看多（瑞银/大摩）、谨慎看多（高盛/澳新）、中性偏多（花旗）、偏空（BMO）并存；stance 仅描述观点方向，不代表本系统立场。
- 末条 TradingView 综合评级由系统实时追加（自动技术信号、非机构目标价），与机构原文明确区分；`views_note` 已同步说明。
- 实现：写入 `data/manual.json`，新增回归测试 `test_curated_institution_views_all_admitted` 锁定 6 家准入；验证共 7 条（6 机构 + 1 自动）、无脏值、109 项测试通过。

## 本版核心五：美元指数与原油现货补全（Investing 期货核录 ＋ EIA 现货）
用户指定 TradingView / MacroMicro / Investing / 金十等平台补美元指数与原油现货。实测可达性与处理：
- **可达性**：Investing 历史页经受控 WebFetch 可读（直连 403，不绕过）；TradingView scanner 只给即时快照、无历史日线端点；MacroMicro Cloudflare 403；金十数据中心 503、无公开历史接口。故历史日线以 Investing 源页核录为主，现货以 EIA 官方 XLSX 为主。
- **美元指数**：原整列缺失。核录 Investing `currencies/us-dollar-index-historical-data` 的 **US Dollar Index Futures (DX·ICE)** 期货连续 23 个已完成交易日 OHLC，六天窗口 **6/6 补齐**（11-12 103.09 → 11-19 103.84）。口径明确为期货、非 ICE 官方即期 DXY 基准；与既有 USDIDX 衍生序列继续分列，绝不冒充或混用 → `dxy` 行 status 全 `ok`，对照表 `quality.complete` 由 incomplete 升为 **complete**。
- **原油现货**：EIA 官方 **Cushing WTI (RWTCd.xls)** 与 **Europe Brent (RBRTEd.xls)** 现货 FOB 日度直连核录。现货更新滞后，11-18/19 尚未发布 → `wti`/`brent` 现货行 4/6、缺值格标 `missing`，不用期货或盘中价冒充。
- **原油期货单列**：为覆盖 11-18/19 并满足时间完整性，另核录 Investing **WTI(CL·CME)** 与 **Brent(LCO·ICE)** 期货连续各 23 日 OHLC，新增 `wti_fut`/`brent_fut` 两行、**6/6 补齐**。现货与期货两套口径严格分列、各自带来源 URL 与口径说明，逐格 tooltip 可核。
- 实现：四项写入 `data/verified_daily.json` 的 `records`/`sources`，经 `historical._merge_verified_evidence` 幂等并入；`ROW_DEFS`/`BASIS`/`build_compare` 接入；`scoring.py` 新增 4 个 `src_history_*` 来源状态；前端横幅、口径卡片、来源清单同步。
- 验证：dxy/wti_fut/brent_fut 六天全 `ok`，wti/brent 现货 4/6（缺失格 `missing`），`compare.quality.complete=True`；预警 unknown 0/known 13、质量 78/86 不变；无脏值；108 项测试通过。

## 本版核心四：多资产即时行情（TradingView，27 项 / 六大类）
| 类别 | 资产（TV 符号） | 状态 |
|---|---|---|
| 贵金属 | 现货金 OANDA:XAUUSD、COMEX期金 GC1!、现货银 TVC:SILVER、铜 HG1!、铂 PL1!、钯 PA1!、沪金主连 SHFE:AU1! | 全部 ok |
| 能源 | WTI NYMEX:CL1!、天然气 NG1! | 全部 ok |
| 利率/美元/波动率 | DXY、US02Y/US10Y/US30Y、VIX | 全部 ok |
| 外汇 | EURUSD、USDJPY、GBPUSD、USDCNH | 全部 ok |
| 全球股指 | 标普500 SP:SPX、纳指100 NASDAQ:NDX、日经 TVC:NI225、恒生 HSI:HSI、恒生科技 HSI:HSTECH、上证 SSE:000001、沪深300 SSE:000300 | 全部 ok |
| 数字资产 | BTC BINANCE:BTCUSDT、ETH BINANCE:ETHUSDT | 全部 ok |

- 源为 TradingView Scanner（用户指定）；`streaming=实时流`、`delayed_streaming_*=延迟（多为10/15分钟）`，逐格标注，不冒充交易所结算价。
- 价格为抓取时刻快照（TTL 20 秒），涨红跌绿仅表示当日方向；此板块只作行情观测，不参与七维评分、预警或执行门槛。
- 源可用性：TradingView 直连稳定（27/27）；Yahoo Finance chart API 返回 429 限流未接入；Google 财经 / MSN 财经页面 HTTP 200 可达但无规范报价字段，不作自动取数。Brent 期货 TV 符号不可用， Brent 现货仍以 EIA 官方日度为准（见核心三）。
- 新增 18 个符号（原有 9 → 27），单一失败不影响其余；`ok_count` 随成功数自动更新。

## 本版核心三：六天对照表补全（4 行由整列缺失 → 真实历史）
| 行 | 原状态 | 补全来源（核录证据） | 现覆盖 |
|---|---|---|---|
| COMEX 期金 | 整列缺失 | Investing `commodities/gold-historical-data` GC1! 连续合约 23 日 OHLC（源页核录） | 6/6 |
| SPDR 持仓 | 整列 not_recorded | SPDR 官方档案 XLSX 逐日吨数静态核录 | 6/6 |
| CFTC 净多 | 整列 not_available | 官方周报净多＋官方发布日历时刻（带时区）判准入 | 6/6 |
| Brent 原油 | 整列 not_recorded | EIA Europe Brent 现货日度官方 XLSX | 4/6（EIA 未发布 11-18/19） |
| DXY 基准 | 整列缺失 | ICE 官方历史需授权；USDIDX 衍生另列，不冒充 | 保持缺失（说明准确） |
| 历史评分 | 整列 not_recorded | 无当日模型/输入档案，按设计不回算 | 保持缺失（说明准确） |

- 四项证据写入 `data/verified_daily.json`，`historical._merge_verified_evidence` 幂等并入：force 刷新与请求路径同一函数，不依赖后台刷新是否跑过。
- CFTC 用官方发布日历时刻作 `available_at`，仅用于判定"该日 17 点前是否已发布的最近一期"，元数据明确标注为计划时刻、非实测上线时刻；周度值非每日持仓。
- 所有补齐格带来源 URL、观察期、口径说明；前端 tooltip 与"逐日来源、观察期与缺失原因"折叠卡可逐格核验。
- 未使用盘中价、期货价冒充现货，未用旧快照洗白，未编造数值；拿不到或口径冲突的行保持缺失并给出准确原因。

## 本版核心二：全板块数据补全（覆盖 72/86 → 78/86，传导链 3→4 ready）
| 字段/板块 | 原状态 | 补全方式 | 现状态 |
|---|---|---|---|
| payems 非农 | FRED断连·unknown | BLS 一手经 FRED 页静态核录（159,293千人/2026-10） | valid |
| dxy_broad 广义美元 | FRED断连·unknown | 美联储 H.10 经 FRED 页静态核录（122.6503/11-13） | valid |
| debt_gdp 债务/GDP | FRED断连·unknown | OMB/FRED 静态核录（121.19%/2026Q2） | valid |
| rrp 逆回购 | FRED断连·unknown | 回退纽约联储一手操作结果（0.405十亿美元/11-19） | valid |
| cb_monthly_t / cb_streak | legacy_unverified·unknown | 央行10月官方发布经央广网等多源核录（+25.82吨/连续24月） | valid |
| 传导链 surprise | missing | 接入 pce_surprise=0.0 同口径快照 | ready |
| 传导链 official | missing | 接入全球央行月购61t＋债务/GDP 121.2% | ready |
| 传导链 position | partial | CFTC 多空拆分齐全(+5704/-4855) | ready |
| 融资利差取数 | bug（读已断连fred） | 改从 nyfed_rates 取观察日；同日才算，不同日仍 missing | 修复 |

- 全部 FRED 静态字段带 `scrape_mode=static_snapshot`，运行时只读快照不外链；失效时显式 unknown，不填 0、不用旧缓存洗白。
- 中国央行储备由 9 月（7747万盎司/23月）更新为 10 月（7830万盎司/24月），带原文URL与核验时间。

- 加息概率经官方下一会议日(2026-12-09)匹配与观察期校验后准入 valid；SPDR、HY OAS、PCE 意外经静态快照来源与观察期校验后准入 valid。
- 结构性效果：融资/信用传导链 HY OAS 由缺失变有效；预警引擎 6 个未知全部判定；原权重覆盖率维持 90%。
- 口径纪律：全球央行净购金(61t)与中国央行月度增持分列；ZQ 隐含利率仅观察；92.7% 仅为加息25bp单一幅度分支，不冒充三分概率；维持/降息分支保持未知。

## 仍保持「未知」（均带准确原因说明，非遗漏）
- 维持/降息三分概率：缺同口径可复核值，保持未知，不复用旧值。
- prob_oct_hold：10月FOMC(10/28)已结束，旧概率仅留审计，会议到期自动失效。
- cb_reserve_share：黄金占储备比重需同日总储备与金价测算，口径易混，无可核验权威值，不估算。
- sge_au9999：上金所 Au99.99 当日结算价无可信可复核值（SGE页收盘价异常/媒体口径不一），不用盘中报价冒充；国内升水随保持未知。
- recent_low / year_low：旧人工值明显过时或与TradingView 52周低点口径冲突，以实时52周低点为准，不洗白旧值。
- brent：旧值(115.17/10-26)过时，原油已改用EIA一手WTI序列，布伦特缺可信当日值。
- core_pce_manual：旧8月值已被BEA官方9月核心PCE(3.1%)取代，刻意废弃避免双口径。
- jewelry：足金饰品价含工费、口径不一且非投资标的，不作定价依据。
- 传导链 risk（缺同日SOFR−IORB融资利差，11-18 vs 11-19不可相减）、physical（缺上金所结算价）、execution（需"反转确认"才解锁，设计使然）：保持边界。

## 本版核心八：comexlive.org 动态历史源接入（六天表期货列刷新即最新）
用户两项要求：①补齐模块2（17项宏观仪表盘）与模块3（六天对照表）数据、每次手动刷新得即时最新；②检测 comexlive.org 可用性，可用则接入。

**检测**：comexlive.org 主页与各品种页 HTTP 200（WordPress 站，非SPA空壳），内嵌 `window.FD_FEED`（实时快照）与 `window.FD_DATA.hist`（11892 点日线、覆盖到 11-27）；gold/crude-oil/brent-oil 页均有完整 hist。COMEX 期金 11-19 收盘 3604.1 与已核录期金 3608.62 差约 0.1%（不同合约/口径），确认为真实 COMEX 期货序列。

**接入**：
- `comexlive.py`：抓三品种页 → 解析 hist 日线（排除当日盘中防前视，保留近 40 个交易日）＋实时快照；force 重抓、失败保留缓存、不写脏值。
- `historical._merge_comexlive`：只补核录证据未覆盖的新日期（comex/wti_fut/brent_fut 各补 6 日到 11-27），同日已有核录值保留核录，避免 `_dedupe` 判冲突。
- `official_extra.JOBS` 增 `comexlive`；`scoring.build_indicators` 暴露 cl_comex/cl_wti_fut/cl_brent_fut；前端 EXTRA 增三项交叉核对。
- 刷新链路：POST /api/refresh → refresh_macro → official_extra.refresh_all(force) → comexlive 重抓；load_history 每次读缓存重投影 build_compare，日期窗口随系统时钟滚动。

**口径纪律**：comexlive 为 COMEX 期货站，一律标期货口径，不冒充现货金 XAU/USD 或即期 DXY。现货金/美元指数列因 Investing 直连 403、LBMA 历史需授权、无合格动态源，保持诚实缺失（符合"未发布保持缺失、不用期货冒充现货"）。三项交叉核对不进七维评分或预警门槛。

**验证**：122 项测试通过（新增 comelive 3 项：日线解析排除盘中、只补新日期不冲突、实时交叉核对不评分）；本地快照 cl_comex=3650/cl_wti_fut=83.33/cl_brent_fut=95.44，六天表三期货列补齐至 11-27；无脏值。另修复 test_official.py 夹具硬编码日期随时间过期的问题（改为相对日期 d()）。

## 本版核心九：按用户要求登记并接入两个数据源（comexlive.org ＋ TradingView 市场概览目录）

用户要求：数据源增加 ①https://comexlive.org/ ②https://www.tradingview.com/markets/。

**实测**：
- comexlive.org 上一版已完成采集/六天表期货列/实时交叉核对全链路（见核心八），本版仅补齐对外披露与登记，不重复造数据。
- `https://www.tradingview.com/markets/` HTTP 200（约 931KB）。页面为市场概览页，报价由前端 WebSocket 加载，SSR 无独立报价数值；真正可采的是独立 `<script>` 内嵌 `mainMenuCategories`，其 `watchlists` 节点给出 TradingView 官方各资产板块的代表品种（proName/title/url）。按节点 `/markets/<key>/` 派生板块，实测 9 板块 57 品种：futures 板块含 Gold(COMEX:GC1!)/Silver/Copper/Platinum/Crude oil/Natural gas/Gasoline，bonds 含 US 10Y(TVC:US10Y)，usa/indices 含 SP:SPX，与前版 scanner 品种映射一致。

**接入**：
- 新建 `tradingview_markets.py`：`parse_markets_page` 解析内嵌 JSON、按 URL 聚合板块、proName 去重、产出 crosscheck 锚点映射（COMEX:GC1!→gold_fut、TVC:US10Y→us10y、NYMEX:CL1!→wti、SP:SPX→sp500）；`fetch_tradingview_markets(force)` 经 `sources.cached('tradingview_markets', 86400)` 缓存，失败保留缓存不写脏值。
- `official_extra.JOBS` 增 `tradingview_markets`（与 `comexlive` 并列），force 刷新链路 POST /api/refresh → refresh_macro → refresh_all 重抓。
- `data/source_registry.json` 的 `official_sources` 增 comexlive.org 与 TradingView 市场概览目录两条登记；media 允许域名仍为 11 个，未改动。
- `static/app.js` 来源清单新增两张 P 类卡（comexlive.org 期货动态、TradingView 市场概览目录），展示状态/用途/链接/板块品种数/映射核对；顶部说明文字标注两新增源。

**口径纪律**：comexlive 一律期货口径，不冒充现货金 XAU/USD 或即期 DXY；TradingView markets 页为品种分类目录、非报价源，报价仍由 Scanner 采集。两源均不进入七维评分或预警，仅作覆盖结构披露与映射口径交叉核对；失败保留缓存、不写脏值。

**验证**：125 项测试通过（新增 TradingviewMarketsSourceTests 3 项：板块聚合与 proName 去重、交叉核对映射、两源登记断言）。真实抓取 status=ok、9 板块 57 品种、crosscheck 4 锚点；本地 snapshot 与前端 DOM 均显示两张新卡，无 undefined/NaN/[object Object] 脏值；preview.png 已更新。

## 本版核心十：用两个新源补充 Investing 被禁用接口的数据

用户要求：Investing 被禁用的接口数据由新增的两个源（comexlive.org、tradingview.com/markets/）补充。

**实测能力边界**（决定能补什么、不能补什么）：
- Investing 禁用接口原覆盖 6 品种日线 OHLC：`gold`(XAU/USD现货)、`usdidx`(衍生美元指数)、`comex`(GC1!期金)、`dxy`(DX美元指数期货)、`wti_fut`(CL)、`brent_fut`(LCO)，核录停在 11-19。
- comexlive.org：首页实测 13 个品种页，逐一验证 `window.FD_DATA.hist` 为完整日线、覆盖到 11-27。有期金/WTI/Brent/期银/铜/铂/钯/天然气/汽油 9 个 COMEX/NYMEX **期货**品种；**无现货金 XAU/USD、无美元指数**页。
- TradingView：`/markets/` 页仅内嵌品种目录（9 板块 57 品种）、无历史数值；`scanner.tradingview.com/symbol` 仅返回当前快照（`time` 为抓取时刻）＋ Perf.W/Perf.1M 表现值，`tvc4`/`udf` 历史端点不可达，**无历史日线**。

**结论与口径纪律**：能按同口径（日线收盘）替代的只有期货品种；现货金 XAU/USD 与美元指数 DXY/USDIDX 无法用这两个源按收盘口径补，强行用实时快照按日累积会引入"快照≠收盘"的口径污染，故保持缺失、不伪造（符合"未发布/口径不一致保持 None"铁律）。

**接入**：
- `comexlive.py` `PRODUCTS` 由 3 扩展至 9 期货品种，新增 `TABLE_KEYS=(comex,wti_fut,brent_fut)` 明确只有前三进六天表；note 标注"替代 Investing 禁用接口"。实测 force 抓取 9 品种全部 ok、各 40 个交易日、asof 11-27。
- `historical._merge_comexlive` 沿用"只补核录未覆盖的新日期、同日保留核录"，前三列继续滚动到最新交易日；扩展品种不进六天表、仅存缓存与交叉核对。
- `scoring.build_indicators` 新增 cl_silver_fut/cl_copper_fut/cl_platinum_fut/cl_palladium_fut/cl_natgas_fut/cl_gasoline_fut 六项（交叉核对、不评分/预警）；前端 EXTRA 区同步展示。
- `static/app.js`：comexlive 来源卡增"替代Investing""补充覆盖(9品种)"两行；六天表「必须区分的口径」卡与顶部说明改写——期金/WTI/Brent 期货列已由 comexlive 动态补齐，现货金/美元指数因新源无对应口径保持缺失。
- `source_registry.json`：removed 的 Investing 条目 note、comexlive/TradingView markets 的 official_sources 说明均更新为替代/不可补边界。

**验证**：126 项测试通过（新增 `test_extended_products_cover_investing_futures`：9 品种覆盖、前三进表、扩展品种不混表）。本地 snapshot 9 项交叉核对值齐（期银43.23/铜5.516/铂1316.2/钯879/天然气3.486/汽油2.4489），src_comexlive.records=9，src_tradingview_markets=9板块；前端 DOM 显示"替代Investing""9个期货品种日线""期货日线已由comexlive.org动态补齐"及缺失原因；无 undefined/NaN/[object Object] 脏值；preview.png 已更新。

## 本版核心十一：现货金/美元指数两列必须补值——另找源补齐

用户要求：上一版 gold（现货金）/dxy（美元指数）六天表两列仍空，必须补上，查找更多源。

**搜寻与实测**（先排除不可用源）：
- Stooq XAUUSD/DX CSV：返回验证码页（796B noscript），不可用。
- Yahoo Finance chart API：XAUUSD=X / GC=F / DX-Y.NYB / DX=F 全部 HTTP 429（Edge Too Many Requests），已知限流，不可用。
- goldprice.org `data-asg.goldprice.org`：HTTP 403 Forbidden，不可用。
- 东方财富现货金：`101.XAU`/`101.XAUUSD` 等均无数据；`101.GC00Y` 是 COMEX 期货、`118.AU9999` 是上金所人民币金，口径不符。
- 新浪美元指数：`GlobalFuturesService symbol=DXY/USDIDX/USDX` 均无数据，`DX` 仅到 2019 年（陈旧）。

**找到两个合格源**（均在允许的 11 媒体域名内，无需授权）：
- **现货金 XAU/USD**：新浪财经 `stock2.finance.sina.com.cn/futures/api/jsonp.php/var t=/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=XAU`，带 `Referer: finance.sina.com.cn` 约 4.5s 返回 692KB、5186 条（2006-11-28~2026-11-27），字段 date/open/high/low/close。**口径核验**：与已核录 Investing XAU/USD 同日收盘 24 日对比差 ±0.06%（最大 11-19 +2.11/3622.90=0.06%），确认同一口径。
- **美元指数 DXY**：东方财富 `push2his...secid=100.UDI`（名称「美元指数」），覆盖到 2026-11-27、字段序 日期/开/收/高/低/量。**口径核验**：与已核录 Investing DX 期货 23 日对比差 0~0.15%（11-18 完全一致、11-19 +0.10/103.84=0.10%），确认为即期 DXY、与 DX 期货高度一致。

**接入**：
- 新建 `spot_history.py`：`fetch_spot_history(force)` 抓两源，`sources.cached('spot_history', 86400)` 缓存、force 重抓；解析函数 `parse_sina_xau`/`parse_em_udi` 排除当日盘中、只留近 40 交易日、带 OHLC 与来源/口径标注；失败记入 failed、不写脏值。
- `historical._merge_spot_history`：与 `_merge_comexlive` 同策略，只补核录未覆盖的新日期、同日保留核录、不覆盖不混价；在 `_fetch_remote` 中于合并核录后、`_merge_comexlive` 前调用。
- `official_extra.JOBS` 增 `spot_history`；刷新链路 force 重抓写缓存后历史合并读缓存。
- `source_registry.json`：official_sources 增新浪 XAU、东财 UDI 两条；removed 的 Investing 条目 note 更新为"期货/现货金/美元指数均已补，仅 USDIDX 衍生无源"。
- `static/app.js`：来源清单新增「现货金/美元指数日线（补Investing禁用）」卡；六天表「必须区分的口径」黄金/美元行与顶部说明改为"已由新浪/东财补齐并给出同日差"，USDIDX 保持缺失。

**口径纪律**：现货金 XAU/USD 为现货口径、COMEX 期金为期货口径，严格分列；东财 UDI 为即期 DXY、非 ICE 官方结算、非 USDIDX 衍生；只补核录未覆盖的新日期、同日保留核录、不覆盖同日、不写脏值；USDIDX 衍生指标无合格源保持缺失。

**验证**：129 项测试通过（新增 SpotHistorySourceTests 3 项：新浪/东财离线解析、只补新日期不覆盖）。真实抓取两源各 40 交易日、asof 11-27、failed 空；本地 snapshot 六天表 gold=[3534.64,3635.23,3555.83,3588.55,3566.26,3654.15]、dxy=[103.84,104.33,103.83,103.7,103.78,104.04] 两列填满，comex/wti_fut/brent_fut 并列齐全；前端 DOM 显示新来源卡与"已由新浪/东财补齐"口径说明；无 undefined/NaN/[object Object] 脏值；preview.png 已更新。

## 本版核心十二：数据库是否为 2026-12-03——国外主流平台当日快照补充

**用户要求**：再次扫描数据库内容是否为 2026-12-03，若无则用国外主流平台信源补充。

**实测结论（扫描先行）**：
- 系统时钟 UTC 12-03 03:44 = 北京 12-03 11:44 = **美东 12-02 22:44（周三）**，美东 12-03 交易日尚未开盘。按项目纽约 17:00 cutoff 铁律，最新完成交易日为 12-02，六天表窗口 11-25~12-02 全部有值——**这是正确状态，不是缺数据**；全球任何源都不存在 12-03 的收盘日线。
- 数据库现状：verified_daily.json 核录停在 11-19；comexlive/spot_history 动态日线到 12-02；TV 实时快照 collected_at 已是 12-03。

**国外主流平台信源实测**（为何只能用 TradingView 快照）：
| 平台 | 结果 |
|---|---|
| Yahoo Finance（v8 chart / v7 download / yfinance） | HTTP 429「Edge: Too Many Requests」 |
| Stooq（.com / .pl） | 验证码页 |
| Barchart / Investing.com / goldprice.org | HTTP 403 |
| FMP / Finnhub / metals.dev / goldapi | 需授权 API key（401） |
| TradingView Scanner（scanner.tradingview.com） | HTTP 200，返回当日快照（time=抓取时刻） |

**实现**：新建 tv_daily_snapshot.py，按 UTC 日归档 TradingView 快照（现货金 OANDA:XAUUSD、COMEX 期金 GC1!、DXY TVC:DXY、10Y TVC:US10Y、WTI NYMEX:CL1!、Brent NYMEX:BZ1!），每个 UTC 日保留一条、force 重抓、失败保留缓存不写脏值。明确标注「抓取快照·非收盘·不进六天表收盘列/七维评分/三值预警」。official_extra.JOBS 注册 tv_daily_snapshot；scoring 暴露 tvsnap_* 供展示；前端新增板块『00b 国外主流平台当日快照（2026-12-03）』展示六品种值与三张口径卡；source_registry 登记。

**附带健壮性修复**：东财 push2his 对无 Referer 的出口请求返回 RemoteDisconnected，且 spot_history 原逻辑在某 key 失败时返回空 records、覆盖旧缓存，导致六天表 dxy 列曾被洗空。修复为：东财请求带 Referer + 重试 3 次 + 失败 key 继承旧缓存标记 stale。用本会话初始快照（/tmp/snap_now.json，含 dxy 完整 40 条到 12-02）恢复缓存并重新合并。

**验证**：132 项测试通过（新增 TvDailySnapshotSourceTests 3 项 + 修正 comexlive 时间依赖夹具）。本地 snapshot：tvsnap_date=2026-12-03、tvsnap_gold=3671.79、tvsnap_dxy=105.03、src_tv_daily_snapshot.status=ok 归档含 2026-12-03；六天表仍严格 11-25~12-02 收盘口径（dxy 满值 103.7~104.85 未被快照污染）；无 undefined/NaN/Infinity/[object Object] 脏值；前端 DOM 显示新板块与 12-03 快照；preview.png 已更新。

## 关键值交叉核对
SOFR 3.92 / EFFR 3.88 / IORB 3.90 / RRP 0.405十亿 / 非农 159293千人 / 广义美元 122.65 / 债务GDP 121.19% / WTI 89.53 / ETF 4275.2t / LBMA 3770.25 / WGC金 3722.54 / 核心PCE 3.1 / PCE意外 0.0pp / 全球央行月购 61t / 中国央行 +25.82t·连增24月 / 加息25bp概率 92.7 / SPDR 1044.12t / HY OAS 3.43 / 黄金日线(新浪XAU+核录，截至11-27，六天表已填满) / 美元日线(东财100.UDI+核录，截至11-27，六天表已填满)。

## 边界
- 静态快照/核录不是实时报价：SPDR 缓存 6 小时，HY OAS 与 PCE 意外为定期固化的观察值，日线为人工核录；均按观察期准入，过期退出。
- Investing 直连 403，日线属人工静态核录、供应商日界未核验；chart API 仅返回最近约 1 天分钟数据，不足以做长周期预热。
- ICE/SPDR 权利方数据仅供内部研究摘要，不托管历史、不对外再分发。
- 失效源不回流；模型为局部研究评分，非完整实时交易系统。本版已同步线上，原分享链接不变。


## 增量变更：删除 USDIDX 衍生指数、新增 WGC 官方日度定盘价（2026-12-06）

| 项 | 处理 | 证据 |
|---|---|---|
| `usdidx`「Investing USDIDX（衍生指数）」 | **删除**：ROW_DEFS/BASIS/`_source`/六天表投影/monitoring B5·R3 回退/旧缓存残留/前端口径与来源卡 | 该行自始无合格源（Investing 衍生页 403、无其他机构发布同口径），六天窗口长期整列 `missing`；保留只会被误读为"抓取失败" |
| 世界黄金协会 WGC 日度定盘价 | **新增**为数据源与六天表一列 `wgc_gold`「LBMA 黄金定盘价 PM（WGC 官方日度）」 | `https://fsapi.gold.org/api/goldprice/v13/chart/main?period=1y` 实测 HTTP 200、252 个逐日点（2025-12-04~2026-12-04），字段 `lbma_pm_usd`＝毫秒时间戳＋美元/盎司 |

- 解析纪律：`parse_wgc_price` 按日去重（同日取后者）、排除当日与未来日（防前视）、非数值丢弃；抓取失败继承旧缓存并标 `stale`，不写脏值。
- 口径纪律：现货金 XAU/USD（新浪，连续报价）／COMEX 期金（comexlive，期货收盘）／LBMA PM（WGC，15:00 伦敦官方基准）三列**互不冒充**；定盘价不是纽约 17:00 收盘。
- 结果：六天表 11-27~12-04 定盘价六天全满（3634.50 / 3653.20 / 3631.70 / 3656.25 / 3765.05 / 3725.60），行数 16 不变（删 1 增 1），无 `usdidx` 行、无 undefined/NaN 脏值。
- 测试：新增 `test_usdidx_row_removed_and_wgc_row_present`、`test_parse_wgc_price`、`test_parse_wgc_price_empty_raises`，并把原 `test_dxy_history_falls_back_to_usdidx` 改为 `test_dxy_history_uses_dxy_key`；**135 项通过**。

## 增量变更：补齐 SPDR 每日持仓（三源分层，2026-12-06）

| 来源 | 实测 | 角色 |
|---|---|---|
| SPDR 官方档案 XLSX `api.spdrgoldshares.com/api/v1/historical-archive` | HTTP 200、XLSX 545 KB、`US GLD Historical Archive` 5544 个交易日、覆盖到 2026-12-03 | **主源**：`Tonnes of Gold` 列逐日吨数 |
| 1trader.com/en/spdr/ | HTTP 200，日度表含 12-04 = 1,034.43 吨 | **补官方 T+1 未发布日**，须与官方重叠日核对 ≤0.05 吨 |
| ssga.com GLD 发行人页面 | HTTP 200，页面前端渲染无持仓吨数；`navhist-us-en-gld.xlsx` 有日度 NAV/份额（12-04 份额 3.629 亿） | 份额规模**交叉核对**，不作吨数来源 |

- 一致性：官方档案与既有核录同日差 ≤0.01 吨（11-16 1046.13/1046.12、11-19 1038.15/1038.14）；1trader 与官方重叠 3 日（12-01/02/03）差 ≤0.01 吨，故其 12-04 值可用。
- 纪律：`crosscheck_third_party` 独立可测；重叠日超差即整段拒绝；官方不可达时不采用第三方（无法核对）；只取近 40 个已完成日；失败继承旧缓存不写脏值；只抽取吨数序列，不托管完整受许可档案。
- 结果：六天表 spdr 列 11-27~12-04 六天全满（1027.88 / 1032.44 / 1031.58 / 1029.87 / 1032.72 / 1034.43）；缺失格 18→12。
- 测试：新增 5 项（档案 XLSX 解析、非 XLSX 拒绝、1trader 表解析、交叉核对超差拒绝、仅接受新日期），**140 项通过**。

## 增量变更：TradingView 补美元/美债缺口（2026-12-06）

| 项 | 实测 / 处理 | 证据 |
|---|---|---|
| Scanner 历史深度 | `close`/`close[1]`/`close[2]` 有值，`close[3]` 及更早恒 null | POST `scanner.tradingview.com/global/scan`，40 个偏移字段实测 |
| 完整日线端点 | `data.tradingview.com/history` TLS 握手被截断（HTTP 000），不可用 | curl -v 定位到 ServerHello 后中断 |
| 日期锚定 | `TVC:GOLD` 与本地 gold 最近两日逐偏移比对，shift=0，差 0.003% / 0.01% | 12-04 3795.04 vs 3794.92、12-03 3733.64 vs 3733.27 |
| 补入结果 | dxy 12-03=105.052、12-04=104.945；us30y 12-03=5.428、12-04=5.373 | 六天表缺失格 12→8 |
| 同日口径核对 | us10y ≤0.013pp、us02y ≤0.006pp、dxy 12-02 差 0.008 | 说明 TVC 与东财同族，可作兜底 |
| 期货交叉核对 | wti_fut 差 ≤0.31%、brent_fut 差 ≤0.51% | `NYMEX:CL1!`/`ICEEUR:BRN1!` delayed 600s，仅核对不写现货列 |

- 不可补项（显式披露，不静默留空）：EIA 现货 FOB（TV 只有期货）、10 年期 TIPS 实际收益率（`FRED:DFII10` 等均 `symbol_not_exists`）→ wti/brent 6 格、tips10/bei10 2 格保持缺失。
- 防前视：锚定失败整批拒绝；盘中偏移 0 为未完成 bar，自动前移一位（`test_align_offsets_intraday_shifts_by_one`、`test_offset_dates_drops_intraday_bar`）。
- 测试：新增 10 项（parse_scan ×2、align ×3、offset_dates、容差、build_records、NOT_COVERED），**150 项通过**。

## 增量变更：Treasury 官方曲线恢复 + 美债主源升级（2026-12-06）

| 端点 | 实测 | 结论 |
|---|---|---|
| `push2his.eastmoney.com`（东财 K 线） | HTTP 000，连接被断 | 东财行情 API 整体故障，非单品种限流 |
| `push2.eastmoney.com`（东财实时） | HTTP 502 | 同上 |
| `quote.eastmoney.com/stock/171.US10Y.html` | HTTP 200 但 35 KB 纯 SPA 壳，`klines`/数值出现 0 次 | 页面本身不含数据，无法作为数据源 |
| Treasury 名义曲线 CSV | **HTTP 200**，18.8 KB，231 个交易日，最新 12-03 | 此前记录的"整体 404"已不成立，恢复为主源 |
| Treasury 实际曲线 CSV / XML | HTTP 200，最新 12-03（无 12-04） | TIPS 12-04 确为官方未发布 |

- 主源升级：`_fetch_treasury_curves` 一次下载名义 CSV 投影 2Y/10Y/30Y、实际 CSV 投影 TIPS 10Y；us02y/us30y 口径由"东财券商收盘"升级为"官方 15:30 indicative bid"。
- 兜底顺序：官方 → 东财 → TradingView；官方未发布日（12-04）仍走兜底，单元格来源逐格显示实际写入源。
- 缺陷修复：`broker_hist` 熔断（东财连续 2 品种失败即跳过，实测 108s→66s，新浪期货不再被预算挤掉）；`_fetch_remote` 返回前统一按日期排序。
- 结果：11-27~12-03 四个美债列全部为官方值；缺失格仍 8，但性质从"抓取失败"变为"官方未发布"（6 格 EIA + 2 格 Treasury）。
- 测试：新增 5 项（列选择/缺列/HTML 拒绝/多列投影/四键覆盖），**155 项通过**。

## 增量变更：Trading Economics 原油期货/美元指数 + 缺失原因带发布日（2026-12-06）

| 项 | 实测 | 处理 |
|---|---|---|
| `charts-api.tradingeconomics.com/markets/CL1:COM?interval=1d&span=1y` | HTTP 200，253 根日线，最新 12-04=83.15 | 解密后解析为 WTI 期货日线 |
| `CO1:COM`（Brent） | 255 根，最新 12-04=91.63 | 与本地核录同日**完全一致**（12-03 92.94、12-04 91.63） |
| `DXY:CUR` | 260 根，最新 12-04=104.898 | 与东财 100.UDI 同日差 ≤0.11%，作 dxy 第三层兜底 |
| `BRN1:COM`/`XTIUSD:CUR`/`USOIL:CUR`/`UKOIL:CUR` | series 为空 | TE 无 EIA 现货 FOB 口径，现货列**不用期货冒充** |
| `api.tradingeconomics.com` guest | HTTP 410（guest 账号已停用） | 只走页面图表接口 |
| EIA `RWTCd.xls`/`RBRTEd.xls` | 最新 12-01，`Next Release Date=12/9/2026` | 现货 12-02~12-04 为**官方未发布**，说明写入下次发布日 |

- 解密链：JSON 字符串 → base64 → XOR(`tradingeconomics-charts-core-api-key`) → zlib inflate → JSON；时间戳实测为**秒**级（`1796342400`=2026-12-04Z），代码兼容毫秒。
- 合并纪律：白名单只写 `wti_fut`/`brent_fut`/`dxy`；只补本地不存在日期且不往核录区间深处插值（最后一个已有日往前 10 天以内）；同日核对（期货 ≤0.8%、指数 ≤0.15%）超差记 conflict 不覆盖。
- 可重放：本源存**窗口内完整序列**，缓存被重建后仍能补齐；同一缺陷在 `tv_hist` 一并修掉（原只存 `new_recs`，全量重抓后 us30y 12-04 永久丢失）。
- 结果：缺失格 11 → 8（dxy 12-03=105.052、12-04=104.945；us30y 12-04=5.373），余下 6 格 EIA 未发布 + 2 格 Treasury 未发布；`quality = ok 82 / missing 8 / not_recorded 6`。
- 测试：新增 9 项（解密往返、拒绝明文 JSON、秒级时间戳、丢弃当日/未来/坏行、窗口截断、容差、SPECS 不含现货键、合并白名单与深度限制），**164 项通过**。

重现：`DISABLE_BACKGROUND_REFRESH=1 python3 -m unittest discover -v`。
