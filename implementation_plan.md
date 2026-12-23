# MacroRadar-V1 · 独立市场雷达 / Standalone market radar


## Red-Team Adversarial Inquest & Defensive Clauses

独立审查原稿 SHA-256 为 bec5e8b5bc98b3fb08490abb7b97210ee936837a8e5331f2c0d4120bc432872f。以下条款优先。整改方案已复核，用户已确认实施。
These constraints supersede general wording above. Code audit remains mandatory.

### 1. 收盘证据 / Closing observations

- The automatic series is a **near-close quote estimate**, never an official settlement. Use the exchange calendar including special closures and early closes. After the session closes and the feed delay elapses, capture complete paginated OPRA call quotes and a dated unadjusted underlying regular-session close. Store feed identity, retrieval and provider timestamps with zone, session, instrument, bid/ask, strike, expiry, underlying close evidence, rates and dividend inputs, solver version, selected legs and source digest. Keep credentials outside snapshots and logs.
- Each selected quote must fall within the final five minutes ending at that session's actual equity close, both legs within 60 seconds of each other, underlying close for the same symbol and session. Reject future, missing, stale, indicative, mixed-session or incomplete evidence. A retrieval time or verified flag alone never qualifies. If the latest quote misses the window the day does not count. No claim of 90 valid days on first launch or after precisely 90 calendar days.
- Re-solve IV from valid bid/ask midpoints with the original call solver and dated input conventions. Store only a successful, reproducible reference. For a history import require equivalent dated raw evidence and recompute, never accept a bare IV, rank, or self-declared EOD flag. Group by source, method, tenor and instrument identity. An unsupported feed stays separate. Invalid rows get explicit reasons. Repeated identical records are no-ops, conflicting evidence is quarantined and excluded until resolved. Test close boundaries, early close, timestamps, missing entitlement, mismatched spot, partial pages, and imports.

### 2. GEX 对照 / GEX parity

- Compare fixed original inputs and outputs for spot, full unthinned 0–45.05 DTE call and put rows, exchange clock, expiry, rate curve, implied forwards, OTM preference, included/excluded counts, OI sign, multiplier, net USD per 1% move and flip. Preserve the delayed T+1 OI assumption. Flag fallback forwards separately. Label the dealer positioning assumption as a model. Use same-chain spot in standalone mode and disclose why a scanner-supplied different spot can change results.
- Require complete range and pages, positive finite spot, dated source, valid quotes and usable open interest on both sides. Reject truncated chains, duplicate conflicts, unverified timestamps and zero included contracts. A valid balanced book can have zero net GEX. Only expose a positive finite flip with found status from a valid result. Test each condition against the API and UI. Expired readings must never masquerade as current.

### 3. 样本与发布 / Population and publication

- Record a dated version of S&P 500 constituents or a named replacement. Normalize aliases without merging share classes. Current constituents use their own historical series, not historical index membership. The denominator is the actual distinct securities list. One rank per qualifying security, calculated in [0,1] including the target day, converted to percent exactly once. No cross-series blending. Invalid out-of-range results are rejected. Test the distinction between 1% and 100%.
- Proposed coverage rule for approval: at least 80% of configured securities for each headline equity statistic. Below this, show counts, reasons and progress without a headline regime. Only compare a common completed session. Require 50 consistent adjusted closes for breadth and 21 matched SPY closes and same-date VIX for VRP. Report both valid count and total.
- Each metric carries source, observation date, age, coverage, status and failure reason. Re-evaluate freshness on read. Apply original per-feed limits, cap daily market observations at 96 hours and keep GEX quote age separate from OI age. Never reset observation times on read. A failed job retains the last dated reading with a stale or unavailable status, never a fresh badge. Publish only complete transactions per group. API reads a single SQLite snapshot.
- One writer with a lock and transactional checkpoints, commit each completed unit, resume without double counting. Imports and collection share the writer. Bound request size and page count, reject repeated tokens, two concurrent requests maximum per source, configurable pacing, 10-second request timeout and at most two retries with backoff. Stop on entitlement failure. Test interruption, rate limits, stale reads, partial refresh, concurrent reads and rollback in isolated temporary stores. Verify no provider calls in offline mode or from page requests.

**已确认实施 / Approved for implementation** · L3 · Financial calculations and local persistence require independent design and code reviews. See [verification](docs/verification.md) for the actual boundaries and audit record.

[中文交互图](docs/arch-zh.html) · [English workflow](docs/arch-en.html)

## 用户范围 / Scope

新仓库独立构建和运行 React 全页、Python 接口及自动采集器。保留 SPY 净 GEX、正负状态、零伽马价和经典版指标说明。默认标普 500 成分证券，可用自定义列表替换。历史导入与自动采集采用同一套校验。原项目不改动，会员、持仓、全市场策略评分和个股诊断不迁移。

Deploy the React page, Python API and collector independently. No sibling checkout, parent process, database, authentication or private strategy state is required. Preserve classic explanations and the schema v2 response shape. No remote publication.

## Current owners / 现有调用链

- ScannerPage → MacroRadarDrawer + api/scanner.ts → GET /api/v1/macro → ScanController.get_macro_action → AppState.query_macro_dashboard → MacroDashboardApplication.query → MacroAggregator. Classic index.macro.js is the parity checklist. AppState supplies rates, CBOE, daily bars, scan candidates and SPY diagnostics.
- AppState.get_public_macro_spy_diagnostics → ChainDomain → TickerChainPipeline → WallAnalyticsStage → scoring/gex.py compute_gex. Extract the calculation and its rate and exchange-calendar contracts, bypassing the diagnostic and tenant machinery.
- data/delayed/base.py → core/iv_reference.py select_reference_iv → data/store/iv_history.py get_series_metrics → macro_aggregator._scanner_median_ivr. The mixed scan population is replaced by one explicitly dated, versioned 30-day call series per symbol.

## Proposed ownership and file ledger / 文件与职责

| Paths | Responsibility |
| --- | --- |
| frontend/src, frontend/locales, frontend/test | React full page and API client, translated descriptions, units, quality, observation time, coverage and collection progress. No independent formulas. |
| backend/radar/api.py, application.py | Read GET /api/v1/macro from one consistent snapshot. Compose adapters at startup. No network requests on page reads. |
| backend/radar/core | Extract deterministic GEX, rates, calendar, reference IV, rank, breadth and macro rules with provenance and parity fixtures. No I/O or scanner imports. |
| backend/radar/data, collector.py | Dated constituent lists, market adapters, bounded background refresh, CSV import, single owner of local SQLite history and per-metric publication. Separate API reader and collector writer. |
| backend/tests, frontend/test | Offline domain, adapter, storage, UI, isolation and API regression tests in temporary stores. |
| docs, README.md, README.zh-CN.md, dependency manifests, example config, .gitignore | Reproducible independent startup, sampling instructions, origin and validation records. Exclude runtime data, credentials, visual-check sidecars and generated HTML from staging. |

## Data contract / 数据口径

1. 经典面板覆盖美债曲线与利差、VIX 与期限比、P/C 10 日均线、SKEW、VVIX、SPY 波动率溢价、IV Rank 中位数、高收益债利差、实际利率、MOVE、50 日均线广度及 GEX。每项标出观察日期、来源、单位和失效原因。广度和 IV Rank 分别披露有效数和股票池总数。
2. SPY 按原 0–45.05 DTE 窗口、同步现价、利率和交易日历运行 Black-76。显示每变动 1% 的十亿美元估算值，保留原始精度决定正负。无可用合约或链不完整时不可用，仅 found 且价格有效时展示过零价。复审后采用 Alpaca OPRA、SIP 和独立合约清单，或可信文件。原公开期权链缺少验证完整性及持仓日期的证据，已停用这条路径。
3. 股票池按成分证券代码去重并标注版本、日期和替换来源。独立采集日线与期权。拟用 Alpaca OPRA 逐合约报价和同日收盘标的，需用户自行配置行情权限。公开无时间戳报价不写入历史。无权限仍可导入合格历史并查看其他可用项。参考 [Alpaca option chain](https://docs.alpaca.markets/us/reference/optionchain)。
4. 使用收盘时点可验证的 21–45 天看涨期权，按原规则选择最接近平值的有效合约，通过精确 30 天或两侧总方差插值得出 30 天 IV，禁止外推。按标的、方法版本、来源口径及交易日去重。最近 252 个有效交易日含当日，至少 90 日。只汇总同一已完成交易日，按股票代码一票取中位数。数量不足显示积累进度，不能用 0 填充。固定区间沿用原 0.5 规则。
5. 自动采集与历史导入使用带来源、时间、方法及证券代码的同一校验流程，重复导入幂等，冲突隔离。后台限速、超时和重试有界，数据库事务保障一致发布。前端刷新不触发批量任务。未配置行情源、网络失败或部分覆盖时明确披露，不将测试数据用作生产数据。

## Verification / 验收

After blueprint approval, write red tests before implementation. Compare GEX, missing/zero, expiry, holiday and early close, IV interpolation, 89/90/252/253 days, duplicate sessions, corrupt imports, partial coverage, stale inputs, concurrent reads and restart. Verify API and localized UI against fixed fixtures, build the production bundle, launch from a clean directory with no parent package or credentials, test responsive rendering, and obtain independent code review. Separate live-provider evidence from offline tests.

## Baseline / 基线

Source base, head and merge base all 629fd265ff46b0232cac1353e72fff8ac831e59d. Source index ba85e6d7cd6440a814995888e07b19c1e0932c6a. Existing universe_cache.json is unrelated and excluded (working diff SHA-256 dccea8c684f0bc94ec614cdcc001a396d55353c3d408ef5b95a5436ce796af57). New local repository feat/standalone-radar has no commits or upstream, empty index 4b825dc642cb6eb9a060e54bf8d69288fbee4904. No parent code changes or staged files.

