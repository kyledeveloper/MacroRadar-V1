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


## Public feed repair · L3 / 公开行情修复
Base 803916e2fb81dc28a6d942314d856efe11f0310e, clean feat/standalone-radar.
collector.refresh → macro.markets.volatility and equities.collect → shared data.daily.closes.
Remove duplicated Yahoo window readers from markets and equities/providers. Keep the original
pricing formulas and SQLite owner. Scope also includes data/http.py for the FRED request,
equities/__init__.py for provenance, tests/test_daily.py and bilingual documentation.
Independent design review required guarding session boundaries, splits and symbol identity.
Require exact overlap within half a cent, all target dates, no duplicate sessions, same
Yahoo symbol, a dated next-session previous close, and matching StockAnalysis c, never a.
Restrict fallback to a single terminal gap. Reject conflicts. Keep provider throttling.
本次只修复公开行情与来源标注。独立设计审查要求核对交易日、证券身份和拆股口径。
遇到历史冲突、数据不完整或报价时点不能确认时拒绝补值。
Scheduling dependency: collector.pool_due must recheck unfinished public breadth once
after the next session opens, when the dated previous close first becomes available.
Guard with tests/test_service.py. Do not repeat a full sweep every cycle.
下一交易日开盘后仅补查一次未完成的公开广度，复用已完成的证券记录。
Live checks exposed cent rounding artifacts and consecutive network timeouts.
Normalize exact cent-to-binary32 encoding only during feed comparisons. Stop the
public pass after three consecutive transport failures and preserve completed
symbols. Verify through tests/test_equities.py and tests/test_macro_feeds.py.
公开行情连续传输异常时保存进度并暂停。验证记录与口径见 docs/equities.md。

## Restore Nasdaq free SPY · L3
Base HEAD/merge-base 803916e2fb81dc28a6d942314d856efe11f0310e, index 7114399c5446c9bc801cdceab0228447b6b628db. Preserve all existing dirty public-feed repairs. Before-task tracked patch digest 4835ce0ad473ec9719992b7b3007200f72663d3af0a774204e433f117ef176f7.
collector.refresh → spy.collect → nasdaq.fetch → HTTP. Nasdaq owns parsing, spy owns calculation adapters, application owns freshness, frontend owns quality display. No new state or parent imports.
Scope nasdaq.py, spy.py, application.py, test_nasdaq.py, test_service.py, frontend src/locales/test, docs/spy, READMEs, .env.example and this plan.
Explicit file then configured OPRA then no-credentials Nasdaq. Nasdaq estimated observed_at null, fetched_at separate. Valuation uses the fetch clock and does not claim observation time. Missing OI stays None for disclosure, pairing quotes retained, no exposure for unknown. totalRecord includes headings. Reject truncation, root/duplicate conflicts and missing bilateral term coverage. No invented coverage ratio, show known/total prominently.
Independent design clauses preserve unknown-OI quote pairs and distinguish retrieval/quote time. Retain original strict OPRA/file validation and dated rate requirement. Existing original analyzer reports HIGH/151 tests for hypothetical parent edits; parent unchanged, standalone boundaries traced manually.

### Nasdaq design inquest resolution
Unknown-OI quotes are retained for implied forwards/IV and excluded only from exposure. Every returned expiry with known positive OI needs solved calls and puts. An entire unknown expiry is listed rather than assumed zero. Remove the old arbitrary 38-day terminal-expiry condition for Nasdaq because the actual listing may end at 36 days; requested window remains full 0–45.05 days. Reviewer accepted disclosed known-subset estimates without an invented percentage floor. Original strict file/OPRA gate unchanged.

## P0 financial correctness repairs (L3)
Continuation on feat/standalone-radar, HEAD/base/merge-base 803916e2fb81dc28a6d942314d856efe11f0310e, index 7114399c5446c9bc801cdceab0228447b6b628db. Preserve uncommitted feed and Nasdaq work (runtime b1b6ae9186323ad2a5662d3179214af23e645d82b45e220a7fcb27ac42d33cf6). No staging or publishing.
- collector → data/nasdaq.parse and data/spy.estimate/calculate → core/gex.compute_gex. Repair expiry seconds and adaptive direction-aware bracketed Brent search with signed evidence, residual and budget checks. Keep nearest upward crossing for compatibility, distinguish downward only. No formula, inventory, IV model or provider change.
- data/spy and application._current → frontend/src/snapshot.ts → App.tsx and five locales. Separate unknown quote age from retrieval, suppress off-session or outdated direction, expire at session boundary, reject implausible date claims. Count known and usable sides in ±1% by expiry including nearest listed strike. Missing near data or whole unknown expiry requires explicit warning, withhold unreliable directional labels. Do not infer OI or confuse count with exposure. Preserve visible historical values as labelled estimates.
- Owning backend/tests and frontend/test suites first. Verify synthetic underflow, narrow crossings, archived raw Nasdaq and original replay with independent solver, off-hours and partial coverage. Update docs/spy.md and verification evidence. No new runtime dependency, owner, database or shared state.

### Red-Team Adversarial Inquest & Defensive Clauses
Accepted the independent design conditions. Test unrounded opposite signs, residual, adjacent direction, cancellation, flat and underflow tails, multiple crossings and explicit bounded-search failure. Use actual remaining seconds and exchange early closes. Treat unknown quote ages as unknown even after re-fetch. Suppress trusted direction and legacy actionable flip on old, off-session or incomplete near-spot samples. Publish diagnostic values separately labelled with per-expiry coverage of OI and usable own-side quotes. Preserve negative-to-positive compatibility, expose reverse crossings, avoid claims of exhaustive search. Existing approved radar architecture and scope unchanged.

P0 supporting paths include backend/radar/demo.py for the pinned display, data/store.py to prevent reusing obsolete levels for new search outcomes, backend/tests/test_gex_flip.py, frontend/test/radar.test.tsx and frontend/src/radar.css for the 320px Spanish dialog. Delivery ledger in docs/p0-verification.md. Dist-only diagnostics compare archived chains, generated books and rendered browser responses without modifying the live database. Target repo has no host agent analyzer. Parent plan for find_gamma_flip reported zero callers, not applicable as proof of standalone coverage. Actual owners and callers were traced manually above.

Independent code audit response. Accepted both concerns. Suppress standard and legacy direction and legacy flip for unknown quote times. A separate model_regime may be displayed as a model estimate only on otherwise eligible intraday samples. Null-price searches with detected crossings also need session aging. Regression coverage is required for each path. The initial browser pass exposed Spanish mobile dialog overflow, addressed with wrapping at the detail owner.

### Intraday Nasdaq evidence follow-up
The Dec 24 session sample added a 12-hour ET clock to the underlying trade date. At runtime 35b7be2a this was safely but incorrectly treated as unparseable. Extend the same Nasdaq adapter, spy.estimate projection and application._current_spy validation, with a red case in test_nasdaq.py. Track underlying_timestamp as distinct evidence, never as an option quote or OI timestamp. Require a valid same-session local time through read time. Preserve the prior date-only path. Revalidate all affected boundaries and repeat the independent review.

Accepted the additional design review conditions. Parse explicit ET only, use America/New_York daylight rules, validate noon/midnight, future timestamps, source conflicts, holidays and shortened sessions. The age window applies independently to the underlying stamp and download. Date-only evidence remains distinct. A fresh underlying stamp cannot certify the option chain.

## P1 SPY diagnostics / 分期限与假设敏感性
L3, same standalone branch and index as P0, starting runtime 193a44dcbce7e0cfafe0c0117d08cf1050d52c5cb876e8fd59d328dea19441a9. Parent scanner planner sees 135 potential tests only for changes in that separate scanner, which remains untouched. Real path collector → data.spy.calculate → core.gex.compute_gex (same included contracts, _gex_of) → existing store and dashboard → snapshot.ts → App.tsx GEX detail. No new dependency or state.
P1 authority is user-approved prior list. Core owns signed amounts. Split by New York calendar date at valuation, inclusive 0, 1–7, 8–45. Survival of a positive fractional 45.05 window beyond day 45 must not cause silent omissions. Suppress breakdown on undated or out-of-scope books. Aggregate nonzero-DTE directly. Count included sides, null for empty subsets, zero for real cancellation. Compare base calls long puts short, reverse, both long, both short on identical inputs. No extrapolation or behavioral signal. Preserve P0 exactly. API gex.analysis has buckets same_day, days_1_7, days_8_45, excluding_same_day each {value,included} and scenarios {base,reverse,long_both,short_both}, values USD billions per 1%, 4 decimals. Optional, no legacy fields. Stale and coverage caveats inherited.
Tests first in backend/tests/test_spy.py or test_gex_analysis.py and frontend/test/radar.test.tsx. Five synchronized locale files, scoped CSS, docs/spy.md and verification record. Verify via independent archived sample, boundaries, browser, offline suites. No staging.

### P1 Red-Team Adversarial Inquest & Defensive Clauses
Accepted design conditions. Same included legs, no new IV solve. Use NY calendar dates, reject undated or out-of-range included contracts for diagnostics only. Empty groups stay null, true cancellation stays zero. Sum unrounded included values before rounding. Preserve stale and partial flags, show assumptions and avoid legacy or trusted inference. Wire analysis as {buckets: {same_day,days_1_7,days_8_45,excluding_same_day}, scenarios:{base,reverse,long_both,short_both}}. No outstanding policy decision.

## P2 proposal · American comparison and prospective event study
L3 finance/storage. Existing P1 runtime 6eb32936f5527eb7c22c69c46d7723a5419b105c9b5d918a0987e2668dc6ddb2. Branch feat/standalone-radar, HEAD/base/merge-base 803916e2fb81dc28a6d942314d856efe11f0310e, index 7114399c5446c9bc801cdceab0228447b6b628db. Preserve prior work. Standalone references traced manually. No parent scanner edits.
- collector.refresh → data.spy.calculate → core.gex.compute_gex. Keep headline, flip, P1 and timestamp gates unchanged. Add core/american.py for a deterministic American cash-dividend tree only. Use own-side valid bid/ask midpoint, re-solve American IV per included side, early exercise and discounted cash schedule, compare only identical matched sides to Black-76 with counts and exclusions. No double counting implied forward carry. Verify grid convergence and reference prices independently. Tree approximation and discrete ex-date risk disclosed. Unknown, future or incomplete calendar suppresses comparison. Explicit dated local input via data/spy.py with known-at, provenance, covered-through and per-event ex-date, payable date, amount. No guessed zero. No live data sent externally.
- data/store.publish writes immutable successful SPY metric snapshots with valuation/availability, source, quality, method version and evidence alongside publication in existing SQLite transaction. No replaying stale fallback as new data. Dedupe observations. Bounded read-only query → application.dashboard → existing API → frontend/src/snapshot.ts, App.tsx, radar.css and five locales. No new scheduler. Test transaction failure, repeats, old database and concurrent reads.
- core/study.py exclusively matches a predeclared window 15:30–15:45 NY on normal sessions, first available eligible reading per day, next exchange session same window, no bridging missing or shortened days. Require publication and observation inside window. Compare absolute SPY price changes by baseline GEX sign, never infer profit. Separate by provider and version. Only verified time, complete quality and dated OI for primary study. Public timestamp-unknown and limited observations tracked as excluded, no fabricated history. Report counts, missing reasons, median absolute move for each sign only after 30 pairs per group. Avoid lookahead and retrospective imports. Test public boundaries and matching before implementation. Docs and owner suites required. Pending visual sign-off.

### P2 Red-Team Adversarial Inquest & Defensive Clauses
Conditional design PASS. Accepted the review conditions. Use side-specific matched quotes and OI, explicit dividend-adjusted carry without duplicate deductions, stable spot bumps, grid refinement and convergence exclusions. Require separately recorded valuation, observation and first availability times. Never replace earlier selections or bridge sessions. Keep immutable observations in the same publication transaction, with duplicate protection. Strict timestamp and dated OI checks exclude free Nasdaq, potentially indefinitely. Show exclusion counts even when no results are eligible.
Proposed supplementary descriptive cohort subject to confirmation: record Nasdaq intraday estimates separately using same-session underlying and fetch clocks, first eligible publication, no backfill. Stratify by coverage, use numeric estimate sign only for research, no legacy/UI trading signal. Preserve incomplete and unknown labels. Never pool public and verified series. For the outcome require an independently timestamped usable underlying price in the next session window, regardless of next-day GEX sign or missing option data. Report outcome attrition and avoid conditioning on future chain quality. Keep same provider/method and show raw unadjusted price move, with ex-dividend events identified where known. No performance claims or P&L.

## Audit P0 fixes / 金融复核修复
L3. P1 baseline 6eb32936f5527eb7c22c69c46d7723a5419b105c9b5d918a0987e2668dc6ddb2, same HEAD/index as P1. Preserve dirty work. Parent scanner plan reports 164 hypothetical tests for a change in the other repo. Actual standalone paths:
- macro.markets.rates → application.dashboard: only displayed 10Y–2Y spread controls its label, including older stored snapshots. macro.cboe.index/ratio → observations and dashboard: 30 min timestamp TTL, 5 min synchronization for intraday pair, separate matched daily fallback, no mixed pair. Guard persisted metrics.
- equities.reference.solve_reference → iv_reference selection → store and equities.summary. Both imports and live calls require strike within 5% and relative spread <=20% before selecting nearest. Isolate legacy series and invalidate previously published IV Rank. Thresholds are explicit product defaults.
- collector.run → data.store → application.dashboard → frontend snapshot.ts/App.tsx/radar.css and five locales. Dedicated process-lifetime advisory lock proves a local collector exists including sleep. Distinguish running, waiting, stopped and unknown. Evidence for last completed pass independent of publication and imports. Display global status counts for visible indicators. No new database. Supporting backend and frontend tests before implementation, bilingual docs and audit report. No Git publication.
Design review accepted. Screen before nearest selection, use midpoint denominator, isolate old IVR and pool progress. Validate VIX pair at calculation and read, including future times and older publications. Collector lifetime lock separately identifies running process and last completion. Demo and legacy payloads require safe defaults.

## P2 execution / 美式对照与前瞻研究
User approved drawn SPY P2 on the P0 audit runtime ba9b458ceef31bcc6e9aed3ef9ffbd8ba2349f339c3b6ce242736132132a7e54. Same Git identity and index as docs/audit-verification.md. Separate broad audit deferred. L3 scope and independent design conditions as above. Parent plan for compute_gex references a different repo (135 tests). Actual paths reviewed manually. Existing P1 retained. Approved scope core/gex.py matched contributions → data/spy.py → core/american.py, data/store.py immutable publication history → application.py → core/study.py and existing frontend GEX details. Supporting backend/tests/test_{american,study,p2}.py, frontend test, locales, style, docs and config. No inferred Nasdaq cohort. Calendar file opt-in. No git delivery.

Necessary supporting path for P2 outcome attrition. data/opra.fetch supplies a validated SIP spot to data/spy.collect → collector.refresh → data/store.capture_spot before requesting option inventory. Independent outcome evidence survives missing options. test_p2.py covers this failure and concurrent readers. Spot-only rows cannot seed a baseline. No second feed or scheduler. Verified as part of the final independent P2 review. See docs/p2-verification.md.
