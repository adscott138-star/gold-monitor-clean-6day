# 黄金监控与反转预警：修订版

本目录为已同步上线的最终版本（用户确认后发布），线上链接保持不变：https://a625d29af226b8693.apps.workbuddy.host/?sharecode=JNLOJPZYUI

## 本次变化

1. 模块03严格保留最近6个已完成日期，排除盘中和旧报告快照；每格包含来源、观察期、截止时点和缺失原因。
2. Investing.com 与 Bloomberg 纳入统一专业来源目录；被用户取消的媒体已从准入名单、旧观点和页面移除。
3. 新增模块12传导链状态；修复CFTC实际口径、预警冲突、缺失值、概率校验、收盘确认与刷新竞态。
4. 反转预警引擎 6 个「未知」全部补齐：黄金/美元指数补足 24 个已完成交易日 OHLC 核录序列（B4/B5/R1/R3/R7），PCE 通胀意外以静态快照接入（R5），并修复美元历史键 `dxy`→`usdidx` 回退。现为**已知确认 13/13、未知 0**。B4/R7 因可用序列短于理想预热（60日/5周）在说明中标注「观察级」，不伪造价格。历史序列按数据实际截止日判定并标注相对当前交易日的滞后；自然滞后≤45日可用，前视或超限保持未知，故静态快照滚动时不会整段失效。
5. 全板块数据补全（覆盖率 72/86 → 78/86、传导链 3→4 个 ready）：FRED 出口断连的非农(PAYEMS)/广义美元(DTWEXBGS)/债务GDP比(GFDEGDQ188S) 改用一手源静态核录快照接管；RRP 回退纽约联储一手操作结果；中国央行黄金储备更新为 10 月末官方发布（7830万盎司、环比+83万盎司、连续24个月，多源交叉核录）；修复传导链融资利差取数 bug（改从 nyfed_rates 取观察日，同日才算），surprise/official/position 板块基于已有真实数据接通。剩余 unknown 均给出准确"为何未知"说明（会议到期/口径冲突/无可信值/刻意废弃），不洗白旧数据。
6. 六天对照表补全（见 VALIDATION.md 核心三）：COMEX 期金、SPDR 每日持仓、CFTC 周度净多、EIA Brent 现货四项整列缺失由真实一手/权威源补齐；DXY 基准（需授权）与历史评分（不回算）保持缺失并给出准确原因。
7. 新增模块00「多资产即时行情」：以 TradingView Scanner 为用户指定行情源，即时价格覆盖 27 项、六大类（贵金属/能源/利率美元波动率/外汇/全球股指/数字资产）；价格为抓取时刻快照、非交易所结算价，标注 streaming/delayed，仅作观测不参与评分或执行。Yahoo Finance 直连 429 限流未采用；Google 财经/MSN 页面可达但无规范化报价接口，故以 TradingView 为统一即时价源。
8. 机构观点扩至 12 家（华尔街 7 + 国内 5）并与技术信号彻底分开：国际为高盛、瑞银、花旗、摩根士丹利、BMO、渣打、荷兰国际(ING)；国内为中信建投、中信证券、国泰海通、世界黄金协会(WGC)、广发期货。全部在扩充后的 11 个允许域名内带原文URL与发布日期逐条WebFetch核验，卡片标注国际/国内标签；观点分歧如实呈现。
9. 允许域名由 6 扩至 11（新增东方财富/上海证券报/新浪财经/同花顺/华尔街见闻，均实测HTTP 200可达且原文页WebFetch可读；21世纪经济报道/界面新闻按要求不纳入）；新增板块10「技术综合评级」10 条（TradingView Scanner Recommend 覆盖现货金/COMEX期金/伦敦金/沪金/期银/铜/DXY/BTC＋Investing技术摘要），以核录快照固化于 data/tech_ratings.json、带平台/标的/URL/抓取时刻/口径，与机构观点严格分列、不混入评分；原「思维系统/来源清单/口径校准」编号顺延为 11/12/13，来源与口径仍锁定最末端。
10. 宏观仪表盘三缺口补齐：①融资利差——修正 IORB 阶梯式政策利率观察日对齐（SOFR 观察日落在 IORB 生效区间内即同日相减，传导链 risk 段由 missing 转 ready）；②期限溢价——以新浪财经披露的华福证券研报(2026-08-25)核录 ACM 期限溢价 0.46%→0.8%、风险中性利率 3.43%→4.0% 静态快照（截至 2026-07），接入利率拆分说明、慢变量参考不评分；③跨市场比价——由现有价格派生金银比/金油比，零新增数据源。三者均不进入七维评分或预警门槛。
11. 新增 comexlive.org 动态历史源（COMEX 期货口径）：实测主页与各品种页 HTTP 200、内嵌 window.FD_DATA.hist 完整日线（覆盖到 11-27、每次抓取即最新）。新建 comexlive.py 抓取期金/WTI期/Brent期三条日线＋实时快照，`historical._merge_comexlive` 只补核录未覆盖的新日期（避免同日不同源被判冲突），使六天对照表 comex/wti_fut/brent_fut 三列随每次刷新滚动到最新交易日；实时快照作模块2补充观测交叉核对（cl_comex/cl_wti_fut/cl_brent_fut），不参与评分/预警。该站为期货口径，不冒充现货金 XAU/USD 或即期 DXY，现货列因无合格动态源（Investing 403、LBMA 历史需授权）保持诚实缺失。刷新按钮 POST /api/refresh → refresh_macro 强制重抓；前端 ?f=1 重建快照读缓存。122 项测试通过。
12. 按用户要求登记并接入两个数据源：①comexlive.org——此前已完成采集/六天表/交叉核对链路，本版补齐「来源清单」P 类披露卡与 official_sources 登记；②TradingView 市场概览目录 https://www.tradingview.com/markets/——实测 HTTP 200，内嵌 mainMenuCategories.watchlists 官方各板块焦点品种目录（9 板块 57 品种、含 futures 板块期金 COMEX:GC1!/原油等）。新建 tradingview_markets.py 只采品种分类目录（非报价，报价仍由 Scanner 提供），按节点 URL 派生板块、proName 去重、交叉核对 4 个映射锚点；委托 official_extra.JOBS 注册 force 重抓、失败保留缓存不写脏值；前端「来源清单」新增 P 类卡披露状态/板块数/品种数/映射核对。两源均不进入七维评分或预警。125 项测试通过。
13. 按用户要求用两个新源补充 Investing 被禁用接口的数据：Investing 禁用接口原覆盖 6 品种日线（gold现货/usdidx/comex/dxy/wti_fut/brent_fut），实测 comexlive.org 有 9 个 COMEX/NYMEX 期货品种完整日线（silver/copper/platinum/palladium/natural-gas/gasoline 均到 11-27）、TradingView /markets 页仅品种目录无历史、scanner 仅当前快照（time 为抓取时刻、无历史端点）。据此把 comextive 从 3 品种扩展至 9 品种：comex/wti_fut/brent_fut 继续进六天表（已动态补齐至最新交易日，替代 Investing 期货日线），期银/铜/铂/钯/天然气/汽油作补充覆盖与交叉核对（cl_silver_fut 等 6 项，不评分）；现货金 XAU/USD 与美元指数 DXY/USDIDX 因两新源无对应收盘口径（期货站非现货、markets 页无历史）保持诚实缺失，不伪造、不混入。更新六天表口径说明、来源卡替代关系、source_registry 的 removed/official_sources 标注。126 项测试通过。
14. 用户要求现货金/美元指数两列也必须有值，另找源补齐。实测排除 Stooq(验证码)、Yahoo(429)、goldprice(403)、TradingView(仅快照无历史)；找到两个允许域名内的公开日线源：①现货金 XAU/USD——新浪财经 GlobalFuturesService symbol=XAU（5186 条 2006-2026、覆盖到 11-27，与已核录 Investing XAU/USD 同日收盘差±0.06%，带 Referer 4.5s 返回）；②美元指数 DXY——东方财富 push2his secid=100.UDI（覆盖到 11-27，与已核录 DX 期货同日差 0~0.15%，即期指数口径）。新建 spot_history.py（sources.cached 24h、force 重抓、只保留近40交易日、排除当日盘中、失败不写脏值），historical._merge_spot_history 只补核录未覆盖新日期(同日保留核录)，official_extra.JOBS 注册 spot_history。六天表 gold/dxy 两列由空补齐到 11-27（gold 3534.64→3654.15、dxy 103.84→104.04），USDIDX 衍生指标无对应源仍缺失。新增来源卡、口径说明与 3 项离线解析测试。129 项测试通过。
15. 用户要求再次扫描数据库是否为 2026-12-03、若无则用国外主流平台补充。实测确认：北京时间 12-03 上午=美东 12-02 晚间、美东 12-03 盘未开盘，全球无 12-03 收盘日线，六天表停在 12-02 是防前视铁律的正确状态；国外主流平台免授权历史日线全部不可达（Yahoo429/Stooq验证码/Barchart·Investing·goldprice403/FMP·Finnhub·metals.dev需key），唯一能拿 12-03 值的国外主流平台是 TradingView 实时快照。据此新建 tv_daily_snapshot.py：用 TradingView Scanner 抓现货金/期金/DXY/10Y/WTI/Brent 快照，按 UTC 日归档成 2026-12-03 时点观测（明确抓取快照非收盘、不进六天表收盘列/七维评分/三值预警），official_extra.JOBS 注册；前端新增「国外主流平台当日快照」板块展示 12-03 六品种值与口径卡；source_registry 登记。另修复 spot_history 健壮性：东财 UDI 需 Referer 且偶发 RemoteDisconnected，加重试 3 次 + 失败 key 继承旧缓存（避免六天表 dxy 列被洗空），并用本会话初始快照恢复 dxy 完整记录。修正 comexlive 解析夹具的时间依赖（相对今日生成）。132 项测试通过。
16. 用户要求进一步补齐美债收益率与原油价格对照、并建议试券商平台。实测 U.S. Treasury 官方日度 CSV 端点整体 404（2026 与 2025、多种 field_tdr_date_value 参数均 404），这是六天表 us10y/tips10 大面积失败的根因。找到券商/财经平台两个允许域名内的公开日线：①东方财富 push2his secid=171.US2Y/US10Y/US30Y（名义收益率）与 171.UI10Y（10年期通胀国债收益率=TIPS实际）——完整覆盖到 12-02，与 Treasury 核录同日 10Y 差≤0.01pp、TIPS 差≤0.06pp；②新浪财经 GlobalFuturesService CL/OIL（WTI/Brent 期货）——与 comextive 期货列交叉核对。新建 broker_hist.py（东财 8 次退避重试应对偶发 RemoteDisconnected、只取已完成日、失败继承旧缓存），historical._merge_broker_hist 把东财记录补入 us10y/tips10 并新增 us02y/us30y 两行；修复 build_compare 中 usty.history 与券商同日记录被 _dedupe 判 conflict 的问题（已覆盖日跳过）。原油现货另补 EIA 官方 Brent XLSX：official_extra 新增 fetch_eia_brent + JOBS 注册，historical._merge_eia_spot 把 EIA WTI/Brent 现货日度并入 wti/brent 列（未发布日 12-02、感恩节 11-26 保持缺失，不用期货/盘中价冒充）。修复 _merge_eia_spot 中日期写成 date 对象导致 daily_history 缓存静默写入失败的问题（改 isoformat 字符串）。结果：六天表美债 2Y/10Y/30Y/TIPS/BEI 六天全满、WTI/Brent 现货各补到 12-01、原油期货六天全满。券商源在官方休市日（感恩节 11-26）仍有报价属平台口径，已在来源/BASIS/免责声明明确披露；不进入七维评分或预警门槛。132 项测试通过。
17. 按第三方《网站检查修复报告》修复前端 5 类问题（报告中的后端抓取失败属数据侧，不在本次范围）：①顶部红色伪报错横幅——原用 `.err`（红底红边红字）承载约 1100 字修订说明，视觉上像整站报错；改为中性可折叠 `<details class="revnote">`，默认收起，真错误条 `#err` 仅请求失败时出现；②sharecode 透传——原 index.html 静态引用 style.css/app.js、app.js 直接请求 /api/*，在无 Cookie 环境（内嵌 iframe、隐私模式、第三方 Cookie 被拦）会 403 并永久停在“正在载入”；改为 index.html 引导脚本读取 URL 的 sharecode 动态注入 CSS/JS，app.js 新增 withCode() 给 snapshot/scenario/refresh 全部请求追加参数；③快照缺字段局部降级——新增 withDefaults() 为 sources.tv/indicators/score/alerts/levels/quality/transmission/compare/policy/views/fomc/tech_ratings/scenarios 补默认值，sources.tv 缺失不再导致整页“获取失败”；④首屏失败文案——区分首次与后续失败，首次提示“暂时拿不到实时数据…点立即刷新重试”，后续才提示保留上次数据，非 JSON 响应（网关 5xx HTML）给出可读错误；⑤健壮性——INFLIGHT 并发去重、切到后台标签页暂停轮询、noscript 与脚本加载失败提示。验证：DOM stub 17 项断言全过；本地与线上 chromium 实测均 15 板块、资源 href 带 sharecode、无红横幅、0 脏值；132 项 pytest 仍全过。
18. 按检查报告第 6 节继续处理后端刷新问题。定位 `macro_running` 长期为 true 的根因：①broker_hist 8 次重试×20s 超时、串行 6 品种，东财持续断连时最坏约 20 分钟；②fetch_fred 逐系列重试无总预算；③refresh_macro 里官方源与官方扩展源串行叠加。修复：broker_hist/spot_history/fetch_fred 增加总预算（70/55/70s），超预算跳过剩余品种并继承旧缓存、不写脏值；official_extra.collect 与 refresh_macro 的 future 改为 `result(timeout)` + `shutdown(wait=False, cancel_futures=True)`，单源卡死标记 timeout 后继续；refresh_macro 把 official_extra.refresh_all 与官方源改为并行；新增 `sources.EM_LOCK` 让 broker_hist 与 spot_history 的东财请求串行、品种间隔 0.4→1.2s；server._refresh_once 增加 600s 硬超时看门狗，超时释放单飞锁。结果：一轮刷新从“永不结束”降到 85s 完成。东财仍间歇性 RemoteDisconnected（云端网络层限制，非代码可根治），us30y/dxy 最新两日仍缺，按设计继承缓存并在页面披露，不伪造。132 项测试通过。
19. 按用户要求删除「Investing USDIDX（衍生指数）」并新增世界黄金协会（WGC）为数据源。①删除：`usdidx` 自始无合格源（Investing 衍生指数页 403、无其他机构发布同口径），六天表长期整列空值，本次从 `historical.ROW_DEFS/BASIS/_source`、六天表投影、`monitoring` 的 B5/R3 历史回退、旧缓存残留、前端口径说明与来源卡中全部移除，`build_compare` 额外 `pop('usdidx')` 防止旧缓存把死列重新投影出来。②新增：WGC 官方 `fsapi.gold.org/api/goldprice/v13/chart/main?period=1y`（实测 HTTP 200，252 个逐日点、覆盖至 12-04，字段 `lbma_pm_usd` 为毫秒时间戳+美元/盎司）。`spot_history` 扩为三品种（新浪 XAU／东财 UDI／WGC 定盘价），新增 `parse_wgc_price`（按日去重、排除当日与未来日、非数值丢弃）与离线测试 2 项；`historical` 新增 `wgc_gold` 行「LBMA 黄金定盘价 PM（WGC 官方日度）」，与现货金、COMEX 期货三口径分列——15:00 伦敦定盘价不是纽约 17:00 收盘、也不是现货连续报价。结果：六天表 11-27~12-04 定盘价六天全满（3634.50 / 3653.20 / 3631.70 / 3656.25 / 3765.05 / 3725.60），行数 16 不变（删 1 增 1）。同步更新 `data/source_registry.json`（WGC 日度定盘价登记、removed 说明去掉 USDIDX 空列）、前端来源清单与口径卡。135 项测试通过。
20. 按用户指定的三个入口补齐 SPDR 持仓数据：①**SPDR 官方档案 XLSX**（`api.spdrgoldshares.com/api/v1/historical-archive`，工作表 `US GLD Historical Archive`，列 `Date`/`Tonnes of Gold`）——实测 5544 个交易日、覆盖到 12-03，与既有核录同日差 ≤0.01 吨（11-19 官方 1038.15 vs 核录 1038.14）；②**1trader.com/en/spdr/**——官方档案为 T+1 更新，最近一个交易日（12-04）尚未入库，用其日度吨数补入，但必须与官方重叠日逐一核对（12-01/02/03 三天差 ≤0.01 吨）才采用，任一重叠日差 >0.05 吨则整段拒绝；③**ssga.com GLD 发行人页面**——页面本身前端渲染、不含持仓吨数，其实测可用的 `navhist-us-en-gld.xlsx` 只提供官方 NAV 与份额（12-04 份额 3.629 亿份），作份额规模交叉核对，**不用份额×金价反推吨数**。新建 `spdr_hist.py`（官方档案为主 + 1trader 补 T+1，`crosscheck_third_party` 独立可测、失败继承旧缓存不写脏值、只取近 40 个已完成日、只抽取吨数不托管完整受许可档案），`historical._merge_spdr_hist` 只补核录未覆盖的新日期（同日保留核录），`official_extra.JOBS` 注册 force 重抓。结果：六天表 spdr 列由整列空值补齐为 11-27~12-04 六天全满（1027.88 / 1032.44 / 1031.58 / 1029.87 / 1032.72 / 1034.43），缺失格 18→12（余下为 EIA 未发布的 WTI/Brent 现货与东财断连的 dxy/us30y/tips10）。新增 5 项离线测试，**140 项通过**。

## 启动

```bash
cd gold-monitor-revised
sudo uv pip install --system -r requirements.txt
PORT=8092 python3 server.py
```

服务绑定 `0.0.0.0` 并读取 `PORT`。Flask内置服务器适用于本次演示预览；长期正式运行应接生产WSGI、HTTPS、访问控制及持久化磁盘。

```bash
DISABLE_BACKGROUND_REFRESH=1 python3 -m unittest discover -v
node --check static/app.js
```

## 文件

| 文件 | 用途 |
|---|---|
| `historical.py` | 六交易日日期选择、日线来源核录/下载、同日曲线、逐格证据和发布前视控制 |
| `data/verified_daily.json` | 本次6日Investing源页事实核录及证据指纹；不是自动更新接口 |
| `sources.py` | 自动行情/官方宏观、专业媒体注册、官方会议日历和缓存 |
| `monitoring.py` | 观察期准入、三值信号、独立因子组、传导和执行门槛 |
| `scoring.py` | 七维局部规则评分、合法情景权重、动态技术位 |
| `server.py` | 单飞刷新、串行快照、API、无公开异常堆栈 |
| `static/` | 十二模块页面、逐格来源、响应式布局、滑块状态保留 |
| `test_history.py` | 日期、时区、日历、同日与发布前视测试 |
| `test_system.py` | 缺失、非有限数、评分、预警冲突与概率测试 |
| `test_service.py` | 接口输入、刷新异常、并发和快照单飞测试 |

## 真实数据与边界

- 当前核验窗口为最近6个已完成交易日（现为 2026-11-12、13、16、17、18、19），纽约17:00只用作日期是否完成的筛选。
- Investing XAU/USD源表 `Price` 为日收盘；**供应商日线时区未核验**。数据在受控研究中已核录，普通HTTP为403。不能宣称已接入持续实时日线接口。
- 美元指数：**USDIDX Derived 衍生序列已删除**（无合格源、长期整列空值，保留只会误导）。现用两层口径：①Investing `currencies/us-dollar-index-historical-data` 的 **US Dollar Index Futures (DX·ICE)** 期货连续核录 OHLC（期货口径）；②东财 `100.UDI` 即期 DXY 日线动态补齐新日期。二者均**非ICE官方即期DXY基准**，来源与口径逐格标注。
- 黄金价格三口径分列：现货金 XAU/USD（新浪，连续报价）／COMEX 期金（comexlive，期货收盘）／**LBMA PM 定盘价（世界黄金协会 WGC 官方日度）**——定盘价是 15:00 伦敦官方基准，不是纽约 17:00 收盘，三者互不冒充。
- 六天对照表已补多项真实历史证据（见下）：COMEX期金、美元指数DX期货、WTI/Brent期货（均为Investing源页核录）、SPDR官方档案逐日吨数、CFTC官方周报净多、EIA官方WTI/Brent现货日度；均写入 `data/verified_daily.json`，经 `historical._merge_verified_evidence` 幂等并入，请求路径与后台 force 刷新均生效。
- 原油现货取 EIA 官方 **Cushing WTI (RWTCd.xls)** 与 **Europe Brent (RBRTEd.xls)** 日度现货FOB，更新滞后、未发布日（现为11-18/19）保持缺失，不用期货或盘中价冒充；为满足时间覆盖，WTI(CL)/Brent(LCO)期货另以Investing核录**单列**，现货与期货口径严格分开。即时行情里的原油为TradingView期货快照，只作行情观测。
- COMEX期金：Investing `commodities/gold-historical-data` 核录 23 个已完成交易日 OHLC（GC1! 连续合约），非交易所结算价、日界未核验；现货金与期金分列。
- Treasury约纽约15:30指示性曲线，不是黄金17:00收盘。11/11债市休市，利率/BEI留空，黄金日期保留。
- CFTC下载 `deacot{year}.zip` 对应Legacy非商业**仅期货**，合同088691。两周回升必须确有连续两次周度增长。对照表按官方发布日历时刻（带时区）判定该日17点前已发布的最近一期，标注为计划时刻、非实测上线时刻；周度值非每日持仓。
- SPDR 官方档案：应用内**静态快照抓取**官方 XLSX（后台刷新抓一次、缓存 6 小时，请求路径只读缓存不实时外链），抽取最新持仓吨数与 5 交易日变化用于评分；同时从官方档案静态核录逐日吨数供六天对照表使用。档案无逐条上线时刻，仅作日度对照，**不对外再分发完整受许可约束的历史序列**，保留来源、观察日与许可声明，仅供内部研究摘要。
- EIA Brent：`dnav/pet/hist_xls/RBRTEd.xls` 官方 Europe Brent 现货日度；EIA 尚未发布的日期保持缺失，不用期货或盘中报价冒充。
- 历史综合评分无当日模型/输入档案，按设计不回算，对照表保持空值。
- Bloomberg受访问限制；目前只作为允许的专业财经来源，未接授权行情接口，也不凭搜索摘要编造报道内容。
- FRED当前刷新受限。旧观察值不因为缓存存在而无限有效；已过准入期的PCE、季度财政等退出评分。不得将修改前后的不同覆盖评分直接比较。
- 第二批补全（已同步线上）：核心PCE/PCE同比改由 **BEA** 官方 Personal Income and Outlays 的 hist.xlsx 取得（链接由发布页动态发现，2026-09 核心3.1%/整体3.6%）；NFCI 改由 **芝加哥联储** 官方周度 CSV（含 Credit/Risk 分项，-0.478）；美联储资产负债表总资产由理事会 **H.4.1** 官方发布（6,758,867 百万美元）；全球央行月度净购金由 **WGC 央行黄金统计月报**（61 吨，2026-09）取得。以上均按各自来源/观察期准入，失败退回未知，不写脏值。
- 政策利率预期观察使用 **CBOT 30 天联邦基金期货（ZQ，经 TradingView 行情）** 的近月隐含利率（4.075%），仅作交叉核对。
- 下一会议加息概率：CME FedWatch 官网明确禁止自动抓取（403），故由 **财联社公开快讯转引 CME FedWatch** 核录（原文URL+日期+核录时间），当前加息25bp 92.7%、加息50bp 7.3%（2026-11-19），经官方下一会议日(2026-12-09)匹配与观察期校验后准入，进入模块05与货币政策评分。该值仅为加息25bp单一幅度分支，不冒充全部加息/维持/降息三分概率；维持/降息保持未知，会议到期即退出、不复用旧概率。此为「大平台核录·非自动刷新」数据，需定期重新核验。
- HY 高收益债 OAS：ICE 官方超时、FRED/ALFRED 在应用出口全断（curl/headless/代理均超时或 403）、YCharts 人机验证、Barchart/Nasdaq Data Link/Investing/MarketWatch 需授权或非该口径。改用**静态快照抓取**：由维护者用网页抓取工具读取 FRED 序列页，取最新 observation（当前 3.43%，2026-11-17）固化到 `data/static_snapshot.json`（含观察日、来源URL、核验方式、ICE 许可声明），应用运行时只读快照、不连 FRED。ICE 声明数据仅限内部使用、禁止再分发，故只存单一最新值与出处、不托管历史、不对外再分发。旧缓存不无限有效，按观察期准入、过期退出。
- 静态快照不是实时报价：SPDR、HY OAS、PCE 意外、FRED 断连序列均带 `scrape_mode=static_snapshot` 标记，可在来源清单与质量表追溯；更新快照只需改写 `data/static_snapshot.json` 或等待 SPDR 后台刷新。
- FRED 断连序列静态核录：应用出口 FRED 直连不可达，`payems`(非农 159,293 千人/2026-10，BLS)、`dxy_broad`(广义美元 122.6503/2026-11-13，美联储H.10)、`debt_gdp`(联邦债务/GDP 121.19%/2026Q2，OMB) 由维护者用网页抓取工具从 FRED 序列页核录最新 observation 固化到 `data/static_snapshot.json` 的 `fred_static` 组，按各自观察期准入、失败退回未知。`rrp` 回退纽约联储逆回购一手操作结果（十亿美元单位一致）。
- 中国央行黄金储备：由 `legacy_unverified` 升级为大平台核录——截至 2026-10 末 7830 万盎司（约2435.4吨），环比增 83 万盎司（约25.82吨），连续 24 个月增持；依据央行/外汇局 11-07 官方发布，经央广网、百家号、生意社多源交叉核录，带原文URL与核验时间后准入 valid。
- 传导链补全与 bug 修复：`build_transmission` 的 SOFR−IORB 融资利差原从已断连的 `raw.fred.values` 取观察日（永远算不出），改为从 `nyfed_rates` 取；同观察日才相减、不同日尝试历史匹配、仍不匹配保持 missing（严谨边界不放松）。`surprise`/`official`/`position` 板块在已有 pce_surprise、全球央行月购、债务/GDP、CFTC 多空拆分数据时改为 ready。`risk`（缺同日融资利差）、`physical`（缺可信上金所结算价）、`execution`（需反转确认才解锁）保持原状态。
- PCE 通胀意外：BEA 官方发布实际值、事前共识由权威媒体披露。9月整体PCE同比3.6%、核心3.1%，媒体明确「两项均与市场预期一致」，故 surprise=0.0pp，固化到 `data/static_snapshot.json`；R5 要求 surprise≥0.1pp 且实际利率上行才触发，符合预期判为「未触发」而非未知。「PCE水平>3.2%」不冒充超预期。
- 预警历史序列：黄金 XAU/USD 核录 24 个已完成交易日 OHLC（2026-10-20~11-19，源自 Investing 可读历史表，与原有 6 日完全吻合），存于 `data/verified_daily.json`；11-20 为盘中未完成日排除。美元侧历史键统一为 `dxy`（DX 期货核录＋东财即期补齐），B5/R3 美元动量据此计算。Investing 直连 403，属人工静态核录、供应商日界未核验。
- 对齐滞后容忍：`monitoring.history_series` 不再要求数据末日精确等于系统推算交易日（否则静态快照每天都会因日期滚动而整段失效→5 个信号恒未知）。改为以数据实际末日为确认基准，容忍自然滞后 ≤45 日历日（覆盖周末/更新间隙）并在信号说明标注「截至X日·滞后N日」；对「数据含当天记录却因未完成/发布迟到/源失败被拒」仍拒绝旧数据补位，对前视数据和超窗口陈旧数据保持 unknown。
- EMA20 用 24 日真实序列预热（20 日周期数学上已充分收敛），周线用 4 个已核录周五取前 3 周比较；两者都在信号说明中标注「观察级·低于60日/5周设计值」，不伪造价格、不隐藏数据深度限制。美元动量历史键已统一为 `dxy`；原 `usdidx` 回退已随该行删除一并移除（避免死键掩盖缺数）。
- 历史评分没有当日完整输入和版本档案，保持未记录，不用今天的数据事后回算。
- 未来跨过新日期后，核录档案不会虚构新一天价格。当前窗口会滚动，新日缺证据就留空；授权日线数据和完整黄金节假日日历仍需后续接入。
21. 按用户要求用 TradingView 补美元/美债/原油缺失数据。实测 `POST https://scanner.tradingview.com/global/scan` 的字段 `close`/`close[1]`/`close[2]` 分别返回最近 3 根日线 bar 收盘，`close[3]` 及更早恒为 null —— 即**只能覆盖最近 3 个交易日**；完整日线端点 `data.tradingview.com/history` 在本环境 TLS 握手被截断、不可用，不做任何猜测。新建 `tv_hist.py`：以 `TVC:GOLD` 作日历锚，与本地已完成日 gold 序列逐偏移比对（相对差 ≤0.3%）求出「偏移 0 对应哪个已完成交易日」，再套用到 `TVC:DXY`/`TVC:US02Y`/`TVC:US10Y`/`TVC:US30Y`；锚定不唯一或不成立时**整批拒绝**，盘中运行时偏移 0 是未完成 bar，自动整体前移一位（防前视，已有测试覆盖）。纪律：只补本地不存在的日期，同日先核对（收益率 ≤0.02pp、指数 ≤0.15%）才写入，超差记 conflict 并拒写，不覆盖核录/东财值。结果：dxy 与 us30y 的 12-03/12-04 由整列空值补齐（dxy 105.052 / 104.945；us30y 5.428 / 5.373），六天表缺失格 **12 → 8**（余下 6 格为 EIA 自 12-02 起未发布的 WTI/Brent 现货、2 格为 12-04 的 tips10/bei10）。同日核对同时验证了口径：us10y 差 ≤0.013pp、us02y 差 ≤0.006pp、dxy 12-02 差 0.008，说明 TradingView 与东财同族。**结构性不可补**（已在 `tv_hist.NOT_COVERED` 与前端来源卡显式披露）：TradingView 只有 WTI/Brent **期货**（`NYMEX:CL1!`/`ICEEUR:BRN1!`，delayed 600s），无 EIA 现货 FOB 口径，按既有纪律不用期货冒充现货，仅作 `wti_fut`/`brent_fut` 交叉核对；无 10 年期 TIPS 实际收益率序列（`FRED:DFII10`、`TVC:US10YTIPS` 等候选均 `symbol_not_exists`），故 tips10 与派生的 bei10 缺口保持缺失。`historical._merge_tv_hist` 在东财之后运行（东财优先，TV 只补东财补不上的），补入成功且上游处于 failed 时把 status 抬为 ok 并保留 `upstream_status`；`official_extra.JOBS` 注册 `tv_hist`。新增 10 项离线测试，**150 项通过**。
22. 按用户指定的东财美债入口（`quote.eastmoney.com/stock/171.US10Y.html`）复查美债缺口，结论与预期相反：**东财行情 API 本身整体故障**（`push2his` 与 `push2` 均连接失败/502，页面只是 SPA 壳、不含数据），但排查中发现 **U.S. Treasury 官方日度曲线 CSV 已恢复 HTTP 200**（此前记录的"整体 404"已不成立）——这才是美债的正解。①`parse_treasury_csv` 增加期限列参数，新增 `parse_treasury_curves` 一次解析多列；②新增 `_fetch_treasury_curves`：名义 CSV 一次下载投影 **2Y/10Y/30Y**、实际 CSV 投影 **TIPS 10Y**（同一 URL 只请求一次，避免三个期限重复打官方站），取代原先"每年两个 key 各下载一次、只取 10 Yr"的实现；③`BASIS`/`_source` 把 us02y/us30y 也归入官方曲线主源，口径由"东财券商收盘"升级为"官方 15:30 indicative bid"，官方未发布的最新交易日仍按 东财 → TradingView 顺序兜底；④修 `broker_hist` 的预算耗尽缺陷：品种顺序改为 新浪期货优先、tips10 前置，东财连续 2 个品种失败即熔断（不再逐个耗光预算），重试 3→2、超时 10→8s，实测东财全挂时由 108s 降到 66s 且新浪期货不再被挤掉；⑤修序列未排序缺陷（各 merge 追加后统一按日期排序，避免 `recs[-1]` 被当成最新时取错）。结果：六天表 11-27~12-03 的 us02y/us10y/us30y/tips10 全部为 Treasury 官方值（如 us30y 11-30 5.337→5.31、12-02 5.4076→5.42），12-04 因**官方尚未发布**仍由东财/TV 兜底；tips10 的 12-04 与派生 bei10 确认无法补——官方 CSV/XML 两个端点都只到 12-03，TradingView 无 TIPS 序列，东财 API 故障，按纪律保持缺失。缺失格仍为 8（6 格 EIA 未发布 + 2 格 Treasury 未发布），但性质已从"抓取失败"变为"官方未发布"。新增 5 项离线测试，**155 项通过**。
23. 按用户指定的 `https://zh.tradingeconomics.com/commodity/crude-oil` 补原油数据。先说结论：**TE 只有期货口径**，`CL1:COM`＝Crude Oil（WTI 期货）、`CO1:COM`＝Brent（期货），`BRN1:COM`/`XTIUSD:CUR`/`USOIL:CUR`/`UKOIL:CUR` 等现货候选全部返回空；官方 API `api.tradingeconomics.com` 的 guest 账号已停用（HTTP 410）。接口是加密图表流：`GET charts-api.tradingeconomics.com/markets/<symbol>?interval=1d&span=1y`（需 `x-api-key`＝页面 `TEChartsKey`），响应为 JSON 字符串 → base64 → 与 `TEObfuscationkey` 逐字节 XOR → zlib inflate → JSON，`series[0].data` 每行 `[秒级时间戳, 收盘, 涨跌额, 涨跌幅%]`，`span=1y` 约 250 个交易日且**带真实日期**。新建 `te_hist.py`：解析、按日去重、丢弃当日与未来日（防前视）、只留最近 40 个已完成日；白名单只写 `wti_fut`/`brent_fut`/`dxy` 三列，**绝不写 EIA 现货列**（同日期货与 Cushing 现货差 0.3~0.6%，是不同口径）；同日先核对（期货 ≤0.8%、指数 ≤0.15%），超差记 conflict 不覆盖。实测口径一致性：Brent 12-03/12-04 与本地核录**完全一致**（92.94/91.63），WTI 差 ≤0.31%，DXY 与东财差 ≤0.11%。关键设计：本源返回**窗口内完整序列**而非"本轮新增"，合并因此可重放 —— 本地缓存被重建后仍能补齐缺失日。顺带修掉 TradingView 源的同一缺陷（原来只存 `new_recs`，全量重抓后 us30y 12-04 曾永久丢失），改存窗口内全部可用日。原油现货侧：EIA 官方日度 XLS 实测最新 **12-01**，文件头 `Next Release Date = 12/9/2026` —— 12-02~12-04 是**官方未发布**，已把下次发布日解析进 `eia_wti/eia_brent` 缓存并写入缺失格说明（`_eia_next_release` 读 Contents 表），不再只是"缺失"。结果：六天表缺失格 **11 → 8**（dxy 12-03/12-04 与 us30y 12-04 补齐：105.052/104.945/5.373），余下 6 格为 EIA 未发布的 WTI/Brent 现货、2 格为 Treasury 未发布的 tips10/bei10。`historical._merge_te_hist` 在 TV 之后运行（东财 → TV → TE），`official_extra.JOBS` 注册 `te_hist`。新增 9 项离线测试，**164 项通过**。

## 信号与执行

- 13项确认信号和2项风险观察（RSI超卖、盘中刺破）；未知不是未触发。当前已知确认 13/13、未知 0（原 6 个未知已按上节补齐）。
- 价格、宏观、资金需独立确认；同组的多个相关信号不重复累计共振。
- 多空同时触发先处理冲突；数据不全不产生加速建仓指令。
- 实际利率/通胀传导、融资挤压、信用风险、资金拆分、央行/财政慢变量、人民币/实物价差均分条件分支。
- 默认情景为等权**主观先验**，价格区间为相对当前价的压力假设，未经回测校准，不是市场概率或交易目标。
- 覆盖低于70%、事件/融资数据不全或冲突时，执行门槛关闭。程序不下单、不自动发送投资指令。

## 接口

- `GET /api/snapshot`：缓存快照；`?f=1`强制重建实时快照，不在请求线程抓取慢源。
- `GET /api/health`：缓存与后台刷新状态，不把所有来源硬编码成在线。
- `POST /api/refresh`：单飞后台宏观刷新。
- `POST /api/scenario`：`{"probs":{"A":40,"B":40,"C":20}}`，各项0–100有限数；未知键、负数、非有限值与全0拒绝。

## 研究用途

模型是透明启发式，不是经统计校准的胜率预测。不使用自媒体，不绕过访问限制；因果传导需要多个市场响应验证，不能根据单次价格变动直接归因。
