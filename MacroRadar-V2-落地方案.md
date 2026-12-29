# MacroRadar V2 · 宏观指标扩展落地方案

> **状态**：方案阶段（本阶段不修改任何代码）
> **目标仓库**：`MacroRadar-V1`（feat/standalone-radar 演进）
> **基线**：当前 17 个市场结构指标 + 收益率曲线 + SPY GEX 研究
> **文档性质**：设计与实施蓝图；数据源系列号以「附录 A」为准，实现时逐条核对。

---

## 1. 目标与范围

在保留现有「市场结构 / 波动率 / 持仓」雷达能力（SPY GEX、VIX 家族、利差、广度、IV Rank 等）**完全不变**的前提下，补齐真正意义上的**宏观基本面**维度，把 MacroRadar 从「市场雷达」升级为「宏观雷达」。

**分三档落地：**

| 档位 | 主题 | 特征 | 依赖前提 |
|---|---|---|---|
| **P0** | 通胀预期 + 信用 + 金融状况 + 跨资产（美元/商品） | 免费、日/周频、复用现有 FRED/Yahoo 路径 | 无（可立即做） |
| **P1** | 就业/衰退信号 + 货币政策/流动性 | FRED 现成，周/月频 | 引入「宏观发布」时效模型 |
| **P2** | 增长/通胀基本面 + 估值 + 经济日历 | 月频发布 + 前瞻数据 | 发布日历 + 经济日历 + 衍生指标 |

**明确不做**（保持与 V1 相同的边界）：会员/持仓、全市场策略评分、个股诊断、远程发布、任何需要付费行情或非免费源的共识预测数据。

---

## 2. 现状盘点与缺口

### 2.1 已覆盖（V1）

| 维度 | 指标 | 数据源 |
|---|---|---|
| 利率 | 10Y、1M–30Y 曲线、10Y−2Y / 10Y−3M 利差、10Y TIPS 实际利率 | US Treasury / FRED |
| 波动率 | VIX、VIX3M、期限比、SKEW、VVIX、SPY HV20、VRP、IV Rank | Cboe / Yahoo / OPRA |
| 信用/债券 | HY OAS、MOVE | FRED / Yahoo |
| 持仓/情绪 | GEX、零伽马价、P/C 10日、50日广度、extreme_fear | Nasdaq / Alpaca / Cboe |

### 2.2 缺口（V2 要补）

- **通胀**：无（TIPS 实际利率已取，但盈亏平衡通胀率未推导）——最接近、成本最低
- **就业/衰退**：无
- **增长/景气**：无
- **货币政策/流动性/金融状况**：几乎无
- **估值/风险溢价**：无
- **跨资产（美元/大宗商品）**：无

---

## 3. 新增指标清单

指标 key 命名沿用现有风格（短小写蛇形）。健康区间均为**参考区间**，实现阶段需独立复核。

### 3.1 总表

| # | key | 中文名 | 单位 | 数据源 | 系列号 / 代码 | 频次 | 档位 |
|---|---|---|---|---|---|---|---|
| 1 | `be10` | 10Y 盈亏平衡通胀率 | % | FRED | `T10YIE` | 日 | P0 |
| 2 | `be5y5y` | 5Y5Y 远期盈亏平衡 | % | FRED | `T5YIFR` | 日 | P0 |
| 3 | `igoas` | 投资级公司债 OAS | bp | FRED | `BAMLC0A0CM` | 日 | P0 |
| 4 | `nfci` | 芝加哥金融状况指数 | 指数 | FRED | `NFCI`（或 `ANFCI`） | 周 | P0 |
| 5 | `dxy` | 美元指数 | 指数 | Yahoo | `DX-Y.NYB` | 日/盘中 | P0 |
| 6 | `wti` | WTI 原油 | USD | Yahoo | `CL=F` | 日/盘中 | P0 |
| 7 | `gold` | 黄金 | USD | Yahoo | `GC=F` | 日/盘中 | P0 |
| 8 | `copper` | 铜 | USD | Yahoo | `HG=F` | 日/盘中 | P0 |
| 9 | `sahm` | Sahm 规则衰退指标 | pp | FRED | `SAHMREALTIME` | 月 | P1 |
| 10 | `unrate` | 失业率 | % | FRED | `UNRATE` | 月 | P1 |
| 11 | `claims` | 初请失业金 | 千人 | FRED | `ICSA` | 周 | P1 |
| 12 | `ffr` | 有效联邦基金利率 | % | FRED | `DFF` | 日 | P1 |
| 13 | `fedbal` | 美联储总资产 | 万亿美元 | FRED | `WALCL` | 周 | P1 |
| 14 | `rrp` | 隔夜逆回购用量 | 十亿美元 | FRED | `RRPONTSYD` | 日 | P1 |
| 15 | `nfp` | 非农就业人数 | 千人 | FRED | `PAYEMS` | 月 | P1 |
| 16 | `cpi` | CPI 同比 | % | FRED | `CPIAUCSL` | 月 | P2 |
| 17 | `corecpi` | 核心 CPI 同比 | % | FRED | `CPILFESL` | 月 | P2 |
| 18 | `pce` | PCE 同比 | % | FRED | `PCEPI` | 月 | P2 |
| 19 | `corepce` | 核心 PCE 同比 | % | FRED | `PCEPILFE` | 月 | P2 |
| 20 | `ip` | 工业产出 | 指数 | FRED | `INDPRO` | 月 | P2 |
| 21 | `sent` | 密歇根消费者信心 | 指数 | FRED | `UMCSENT` | 月 | P2 |
| 22 | `cape` | Shiller 周期市盈率 | 倍 | FRED | `MULTPL/SP500_PE_RATIO_MONTH` | 月 | P2 |
| 23 | `erp` | 股权风险溢价 | % | 衍生（CAPE + 10Y） | — | 月 | P2 |
| 24 | `gdpnow` | 亚特兰大联储 GDPNow | % | Atlanta Fed | XLSX（见 §8 约束） | 不定期 | P2（可选） |
| 25 | `ism` | 制造业景气 | 指数 | 受限 | 见 §8（NAPM 已移除） | 月 | P2（待定） |

### 3.2 分指标规格

> 健康区间方向约定沿用前端 `health.ts`：`good` / `caution` / `risk`。**方向敏感型**（DXY/商品/利率水平）只给 `regime`（如 `LOOSE`/`TIGHT`），不强制打「好坏」，避免误导。

#### P0 组

| key | regime / 健康区间（参考） | 说明 |
|---|---|---|
| `be10` | `<1.5` 通缩担忧(risk)；`1.5–2.5` 锚定(good)；`>2.5` 通胀过热(risk) | 市场定价的 10 年通胀预期，名义−实际 |
| `be5y5y` | `<1.8`(risk)；`1.8–2.3`(good)；`>2.3`(risk) | 剔除短期扰动的远期通胀预期，锚定 2% 附近 |
| `igoas` | `<120`(good)；`120–200`(caution)；`>200`(risk) | 与 HY 对称，补全信用周期 |
| `nfci` | `<0` 宽松(good)；`0–0.6` 中性偏紧(caution)；`>0.6` 紧张(risk) | 正值=紧于均值；周频最贴「雷达」节奏 |
| `dxy` | 无绝对区间，显示 Δ 与 50 日动量 regime | 方向型指标 |
| `wti` | `<60` 偏弱 / `60–90` 正常 / `>90` 通胀压力（regime） | 商品为信息型 |
| `gold` | 信息型，显示 Δ | 避险/实际利率镜像 |
| `copper` | 信息型，显示 Δ | 「铜博士」，增长预期 |

#### P1 组

| key | regime / 健康区间（参考） | 说明 |
|---|---|---|
| `sahm` | `<0.5` 无信号(good)；`>=0.5` 衰退信号(risk) | 实时衰退预警，与 `extreme_fear` 风格一致 |
| `unrate` | `<4`(good)；`4–5`(caution)；`>5`(risk) | 周期性 |
| `claims` | `<230k`(good)；`230k–300k`(caution)；`>300k`(risk) | 周频，最及时就业指标 |
| `ffr` | `regime` 按水平分：宽松/中性/紧缩 | 政策立场，信息型 |
| `fedbal` | `regime` 按 13 周变化：缩表/扩张 | 流动性方向 |
| `rrp` | 信息型 | 流动性缓冲/抽水指标 |
| `nfp` | 信息型，显示 MoM 变化 | 就业总量 |

#### P2 组

| key | regime / 健康区间（参考） | 说明 |
|---|---|---|
| `cpi`/`corecpi`/`pce`/`corepce` | 同比：`<1` 通缩(risk)；`1–2` 低于目标(caution)；`2–3` 略高(caution)；`>3` 高通胀(risk) | 核心指标为 Fed 锚点 |
| `ip` | 同比：`<0` 收缩(risk)；`0–3` 正常(good)；`>3` 过热(caution) | 增长硬数据 |
| `sent` | `<70`(risk)；`70–85`(good)；`>85`(caution) | 消费预期 |
| `cape` | `<20`(good)；`20–30`(caution)；`>30`(risk) | 长期估值 |
| `erp` | `>3`(good)；`0–3`(caution)；`<0`(risk) | `erp = 1/CAPE − 10Y`，股债比价 |
| `gdpnow` | 信息型（季环比年化） | 实时 GDP 追踪（见 §8） |
| `ism` | `<50` 收缩(risk)；`50–55` 中性(caution)；`>55` 扩张(good) | 数据源受限（见 §8） |

---

## 4. 数据源核对

### 4.1 复用现有读取路径

- **FRED**：现有 `markets.credit()` 已用 `https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={date}`（返回 UTF-8 CSV）。**所有 FRED 系列（T10YIE/T5YIFR/BAMLC0A0CM/NFCI/…）复用同一读取器**，零新依赖。`http.get()` 已对 FRED 用原生 UA、10 秒超时、3 次退避。
- **Yahoo**：现有 `markets.move()` / `_chart()` 已用 `query1.finance.yahoo.com/v8/finance/chart/{symbol}`。**DXY/原油/黄金/铜复用同一读取器**。

### 4.2 需核对/受限项（重要）

| 项 | 结论 | 处理 |
|---|---|---|
| ISM 制造业 PMI | FRED `NAPM` 于 **2016-06 因 ISM 授权被永久移除**，请求返回 400 | 不用。改用免费替代：工业产出 `INDPRO`（P2 已含）或区域联储调查（费城/纽约/芝加哥，系列号实现时核对）。`ism` 标记「待定」 |
| GDPNow | Atlanta Fed 提供 **XLSX**（`GDPTrackingModelDataAndForecasts.xlsx`），非 JSON/CSV | 后端「仅标准库」约束下需新增 XLSX 解析（openpyxl）或改用镜像。标记 **P2 可选**，默认不纳入首批 |
| Shiller CAPE | FRED `MULTPL/SP500_PE_RATIO_MONTH`（Multpl 源） | 实现时核对系列号与更新频率 |
| 共识预测（实际 vs 预期） | 无干净免费源（Trading Economics/Bloomberg 均收费） | 经济日历 **首版只做「下次发布日期 + 上期实际」**，不含共识/意外值 |
| 盈亏平衡推导 | 可直接 `be = 名义 − TIPS 实际`；但 FRED 的 `T10YIE`/`T5YIFR` 是现成序列，更稳 | 优先用 FRED 现成序列，避免自己拼（口径/期限对齐风险） |

---

## 5. 架构设计

### 5.1 核心新增：宏观「发布频次」与时效模型（P1/P2 的关键前提）

**问题**：现有 `observations.reading()`（`backend/radar/macro/observations.py:56`）把一切指标都按**美股日频**处理——

- 强制 `is_nyse_trading_day(day)`，否则抛 `not_a_trading_day`；
- date-only 分支用 `is_completed_baseline_fresh(..., max_hours=96)` + `require_latest`（须等于最近已完成交易日）。

月频宏观数据（CPI/NFP/PCE/PMI）发布日**不一定是**美股交易日，且上次发布可能已过去数周——直接套用会被判 `stale`/`unavailable`。

**方案**：新增一条「发布型」时效通道，与「盘中/日频」通道并存：

1. 新增 `observations.release_reading(now, source, observed, value, next_release, ...)`：
   - `observed` = 发布日期（`YYYY-MM-DD`，**不要求** NYSE 交易日）；
   - `fresh` 判定 = `observed <= now 且 now < next_release`（+缓冲）；
   - 返回值附带 `next_release_at` 字段，供前端显示「距下次发布」；
   - 缺失/过期时保留上一读数但标记 `stale`，逻辑与现有 `publish()` 的「保留上次值 + stale」一致。
2. 新增**发布日历**存储：静态、带版本、带日期的 JSON（仿现有 `RADAR_SPY_DIVIDENDS` 的「本地带日期的可信输入」先例），记录每系列下次发布日期。数据来自 BLS/BEA 公开日程；由采集器按日历把「已发布的最新一期」标为当前值。
3. 历史存储 `metric_eod`（`data/history.py`）：新增**按频次的入表策略**——
   - 日/周频：沿用现有「每交易日一条」（周频数据在其生效日的交易日入表）；
   - 月频：改为「每发布一期一条」，用发布日作 `session`；需给 `publication_rows()` 增加按 metric 的频次标志，放宽月频指标的 `is_nyse_trading_day(session)` 校验。

> 这一条是 P1/P2 的**分水岭**：P0 全部是日/周频且可沿用现有 `reading()` 的日频分支，不需要动时效模型；P1 的 `sahm/unrate/nfp` 与 P2 全部依赖本通道。

### 5.2 后端扩展点（精确到文件/函数）

| 文件 | 现状 | V2 改动 |
|---|---|---|
| `backend/radar/data/history.py:11` | `KEYS = "rate10 spread … flip"` | 追加 22 个新 key（P0 先加 8 个），控制 EOD 历史入表 |
| `backend/radar/macro/markets.py` | `credit()` 单系列 FRED；`move()`/`_chart()` 单符号 Yahoo | 抽 `fred_series(series, ...)` 通用读取器 + `yahoo_chart(symbol, ...)` 通用读取器；新增 `breakeven/ig_oas/nfci/fx/commodity` 等函数 |
| `backend/radar/macro/observations.py` | `reading()` 日频 | 新增 `release_reading()` + 频次标志；`missing()` 复用 |
| `backend/radar/macro/__init__.py:167` | `feeds` 字典 + `daily_window()` + `CLOSE_DELAYS` | 新 feeds 注册；新增「发布日历」驱动的 `release_due()` 判定（与 `daily_due()` 并列） |
| `backend/radar/application.py` | `_current()`、`_legacy()`、`dashboard()` | `_current()` 新增发布型分支；`_legacy()` 把新指标挂到 `extended_macro` 新 tier（或新增顶层 `macro_releases`）；`dashboard()` 输出新字段 |
| `backend/radar/data/store.py` | `publish()` 泛化写 `state["metrics"][key]` | 基本无改；`history.publication_rows()` 需支持月频 |
| `backend/radar/collector.py` | `refresh()` 经 `macro.collect()` | 宏观新 feeds 无需改 collector；仅发布日历加载 |
| `backend/radar/demo.py` | 固定示例 | 为新指标补 demo 回放值（可选，保持 demo 完整） |

### 5.3 前端扩展点（精确到文件）

| 文件 | V2 改动 |
|---|---|
| `frontend/src/snapshot.ts:2` | `names` 数组追加新 key；`Reading` 增加 `next_release_at?` 字段；`parseSnapshot` 解析新字段 |
| `frontend/src/App.tsx` | `sections`（`:9`）新增分组（如 `macro`）；`tickers`（`:14`）补映射；`formatted()`（`:29`）补单位/位数（bp、%、pp、USD、指数、万亿）；`Detail` 显示「距下次发布」 |
| `frontend/src/health.ts:7` | `bands` 补新指标参考区间 |
| `frontend/src/MetricReference.tsx` | 依赖 `bands`，自动生效；按需补上下文段（如 `erp`/`nfci` 释义） |
| `frontend/src/i18n.ts` + `frontend/locales/*/radar.json`（5 份） | 新增指标标题、Help、regime 文案、reason 文案、分组标题 |

### 5.4 schema 演进（向后兼容）

- 现有 `parseSnapshot` 硬校验 `schema_version===2`，且按 `names` 映射、容忍缺 key。
- **方案**：保持 **纯增量** 时维持 `schema_version=2`（新增 key 天然兼容旧前端只读旧 key）。若引入顶层 `macro_releases`（发布日历段）或改变 `Reading` 结构，则升 **schema v3**，同步改 `parseSnapshot` 的版本校验，并保证旧字段全保留（旧前端连新后端只丢新段，不报错）。

---

## 6. 分步实施计划

> 每步「先写红测试 → 实现 → 跑单测/前端测试 → 独立复核」；遵循 V1 既有的「收盘证据/口径/发布」纪律。

### Step 0 · 验收基线与夹具
- [ ] 冻结当前 17 指标 + 曲线的回归夹具（`backend/tests`、`frontend/test`）作为 V2 基线
- [ ] 为新系列准备离线 CSV/JSON 夹具（每个 FRED/Yahoo 系列一个固定样本）

### Step 1 · P0（日/周频，无新时效模型）
- [ ] 后端：`history.KEYS` +8；`markets.py` 抽 `fred_series()`/`yahoo_chart()`；实现 `be10/be5y5y/igoas/nfci/dxy/wti/gold/copper`
- [ ] 后端：`macro.collect()` feeds 注册 + `daily_window`/`CLOSE_DELAYS` 扩展
- [ ] 前端：`snapshot.ts` + `App.tsx`（新分组「宏观·通胀/信用/跨资产」）+ `health.ts` + 5 份 locale
- [ ] 测试：`test_macro_feeds.py` 增 FRED/Yahoo 系列解析、边界、频次、离线夹具；前端测试增解析与显示
- [ ] 验收：8 个新指标在 live/demo/offline 三态正确显示、历史入表、参考区间正确

### Step 2 · P1（周/月频，引入发布时效模型）
- [ ] 后端：`observations.release_reading()` + 发布日历加载；`application._current()` 发布型分支
- [ ] 后端：实现 `sahm/unrate/claims/ffr/fedbal/rrp/nfp`；周频（claims/ffr/fedbal/rrp）仍走日频分支
- [ ] 前端：`Reading.next_release_at` 显示「距下次发布」；`health.ts` 区间
- [ ] 测试：发布日落在非交易日/节假日、跨月、下次发布前的 fresh 边界
- [ ] 验收：月频指标发布后正确 fresh，下次发布前不回退为「未观察」，过期正确 stale

### Step 3 · P2（月频基本面 + 估值 + 经济日历）
- [ ] 后端：`cpi/corecpi/pce/corepce/ip/sent/cape`；衍生 `erp = 1/CAPE − 10Y`
- [ ] 后端：**经济日历**首版（下次发布 + 上期实际，无共识）；`gdpnow`/`ism` 按 §8 决议（默认延后）
- [ ] 前端：新增「经济日历」视图或详情段；5 份 locale
- [ ] 测试：衍生指标口径、发布日历版本校验、缺失/冲突隔离
- [ ] 验收：P2 指标 + 日历端到端可用

### Step 4 · 文档与交付
- [ ] 更新 README（双语）、`.env.example`（若加配置）、`docs/` 验证记录
- [ ] 独立代码审查（金融计算 + 存储口径），沿用 V1 的 L3 审查纪律

---

## 7. 测试策略

| 层 | 覆盖点 |
|---|---|
| 单元（后端） | FRED CSV 解析（含 `"."` 缺失、表头校验、范围校验 `number()`）；Yahoo chart 解析（symbol 校验、时区）；`release_reading` 时效边界；`erp` 衍生口径 |
| 存储 | 月频入表、发布日历版本冲突、重复导入幂等、读取一致快照 |
| 应用 | `_current()` 各状态（fresh/stale/unavailable/reference）新分支 |
| 前端 | `parseSnapshot` 新字段/新 key、`formatted()` 单位、`bands` 区间、locale 5 语全量 |
| 回归 | V1 全部指标/曲线/研究在 V2 后数值与状态不变 |

---

## 8. 风险与约束

1. **仅标准库约束**（README：「Python uses only the standard library」）：GDPNow 的 XLSX 需 openpyxl，属依赖变更，**默认延后**。
2. **ISM 授权**：`NAPM` 已移除，`ism` 指标需另定免费源或删除，不得用失效系列。
3. **共识预测无免费源**：经济日历首版不含「实际 vs 预期」，避免引入不可靠源。
4. **口径对齐**：盈亏平衡优先用 FRED 现成序列（`T10YIE`/`T5YIFR`），不自拼名义−TIPS，规避期限/复利口径漂移。
5. **月频时效**：发布日历必须「带日期、带版本、可核验」，缺失/过期日历要显式抑制，不得把旧值当新值。
6. **方向型指标**（DXY/商品/利率水平）只给 regime，不打「好坏」，防止误导性健康判断。
7. **回填**：月频历史回填需按发布日对齐；周频按生效交易日对齐，与 `metric_eod` 主键一致。

---

## 9. 验收清单（最终）

- [ ] 22+ 新指标（含 P2 已定项）在 live/demo/offline 三态显示正确，含定义/单位/来源/观察时间/发布时点/质量
- [ ] 月频指标在下次发布前保持 fresh、发布后更新、缺失/过期正确 stale
- [ ] 经济日历（首版）展示下次发布与上期实际
- [ ] V1 全部能力零回归（GEX/曲线/波动率/广度数值与状态不变）
- [ ] 5 语 locale 完整、参考区间复核、独立代码审查通过

---

## 附录 A · FRED 系列号核对状态

| 系列号 | 指标 | 状态 |
|---|---|---|
| `T10YIE` | 10Y 盈亏平衡 | 待实现时核对 |
| `T5YIFR` | 5Y5Y 远期盈亏平衡 | 待核对 |
| `BAMLC0A0CM` | 投资级 OAS | 待核对 |
| `NFCI` / `ANFCI` | 金融状况指数（周） | ✅ 已确认存在/周频 |
| `SAHMREALTIME` | Sahm 规则 | 待核对 |
| `UNRATE` / `ICSA` / `PAYEMS` | 失业率/初请/非农 | 待核对 |
| `DFF` / `WALCL` / `RRPONTSYD` | 基金利率/总资产/逆回购 | 待核对 |
| `CPIAUCSL` / `CPILFESL` / `PCEPI` / `PCEPILFE` | CPI/PCE | 待核对 |
| `INDPRO` / `UMCSENT` | 工业产出/消费者信心 | 待核对 |
| `MULTPL/SP500_PE_RATIO_MONTH` | Shiller P/E | 待核对 |
| `NAPM`（ISM PMI） | 制造业 PMI | ⚠️ **已移除，勿用** |

> 除已确认项外，所有系列号在 Step 0/1 的夹具阶段用 `fredgraph.csv` 实测验证后，再更新本表状态。
