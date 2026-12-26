# P0 verification / SPY 计算修复验证

## Scope and ownership / 范围与归属

L3 financial changes. The collector remains the composition point. The existing code path is collector → data.spy.collect → core.gex.compute_gex → data.store.publish → application.dashboard → snapshot.ts → App.tsx. No new runtime package, cache, schema migration or cross-layer import. P0-specific changes were reviewed against a separate copy of the starting runtime including prior free-feed work.

| Scope | Files and purpose |
|---|---|
| Approved | backend/radar/core/gex.py for actual expiry seconds, supported sign changes and adaptive search. data/nasdaq.py for date evidence, data/spy.py for per-expiry side coverage and search diagnostics, application.py for currentness and public projections. |
| Approved | frontend/src/snapshot.ts, App.tsx, five locales for estimates, coverage, expiry breakdown, crossing directions and search status. |
| Required support | data/store.py for rejecting old levels on new unavailable outcomes. demo.py for the independently recomputed reference. Backend and frontend regression tests, narrow-screen styling, docs/spy.md, implementation_plan.md and this record. |
| Preserved | Pre-existing daily feed, scanner and Nasdaq work. No other staged changes, no commits or pushes. No edits in the parent scanner. |

## Independent references / 独立复算

The source fixture remains unchanged. Its original 776.3522 was a linear interpolation. An independent SciPy Brent replay of the raw legs yields 776.35800947. The original net assertion of USD 3,037,297,012.56 and inclusion count 3,257 remain unchanged. The two formulas for IV solving have different tolerances, so the independent net need not match the production assertion to cents.

For the public sample, raw SHA-256 b59ded81ca7c4fa83cee626b54d5438193b3d53d74d1e877d25ad8d6bd3638ac, the assumed valuation clock was 2026-12-24 08:34:07.730108 UTC. Treasury inputs 4.35% for one month and 4.46% for two months were dated Dec 23. The independently computed level is 724.72910159, compared with the old displayed 724.60. The production replay includes 2,979 sides, USD +10.3903 billion local delta sensitivity per 1% spot move, and 282 usable near-spot sides out of 314. A second Nasdaq request at 10:33:40 UTC returned identical bytes. The underlying date does not establish contemporaneous quotes or an OI date. The archived sample is premarket and incomplete. Its positive numeric sign cannot establish dealer positioning.

独立复算的两个零伽马价分别为 776.36 和 724.73 美元。第二份样本来自盘前，2027-01-06 整期持仓量未知。数字仅供回看。做市商持仓方向、真实报价时刻和完整合约清单仍未核实。稳健求根无法弥补数据缺口。

## Identity / 验证版本

Branch feat/standalone-radar, local uncommitted runtime. Base SHA = Head SHA = Merge-base SHA = 803916e2fb81dc28a6d942314d856efe11f0310e. Unchanged index 7114399c5446c9bc801cdceab0228447b6b628db. Starting runtime b1b6ae9186323ad2a5662d3179214af23e645d82b45e220a7fcb27ac42d33cf6.
Final backend/frontend runtime SHA-256 193a44dcbce7e0cfafe0c0117d08cf1050d52c5cb876e8fd59d328dea19441a9. Runtime patch SHA-256 f14123e2610c8c9c86fc06704b72fa1ef112a0d0c7fa9613f8dd77f60b859a9f. Runtime digest covers 52 sorted tracked and nonignored new files, path NUL content NUL. Patch covers git diff --binary HEAD -- backend frontend plus sorted new-file binary diffs from /dev/null. Documentation and generated artifacts are outside this identity.

## PASSED

All following checks refer to the final local runtime unless specified. Local audit helpers are in ignored dist and are not package dependencies.

- Backend from backend directory, python3.12 -m unittest discover -s tests, 95 passed. Repeated with unittest discovery and socket.connect and getaddrinfo denied. No live feed required.
- Frontend from frontend directory, npm test 13 passed, npm run build passed. git diff --check passed.
- PYTHONPATH=backend python3.12 dist/p0-check.py with the original archived valuation window, USD 724.73. PYTHONPATH=backend python3.12 dist/p0-fuzz.py check matched all 318 material SciPy reference crossings in 100 deterministic synthetic books. This comparison checks recall on selected brackets, not exhaustive absence of false positives.
- Browser via Playwright and installed Chrome. node dist/p0-ui.cjs for replay, node dist/p0-model.cjs for a simulated eligible model badge, node dist/p0-latest.cjs for the local API. Five locales × 320/390/1440 pixels, both dialogs, no page errors or horizontal overflow.
- Separate network smoke check at 10:38:04 UTC, RADAR_SPY_SOURCE=nasdaq python3.12 -m radar collect --once --macro-only on intermediate runtime d383be75471a2b9a050766a57cb97642d9fd790a90ce62c2b902f8a1f6014f25. The final read guard and corresponding test came afterward. Premarket API read via curl and browser at port 8766 showed +10.3902B, 2,977 included, 724.73, stale estimate, 282/314 usable, no direction or legacy level. The valuation clock differs from the archive.
- Independent design inquest and final code review passed. The reviewer ran 23 Nasdaq tests before the intraday extension and independently reviewed the final four-file extension. Review identified ambiguous estimated direction and non-aging null searches. The final projection limits unknown-time direction to an explicit model field and clears stale crossings. The UI requires eligible model metadata. No remaining blocker reported.

### Intraday extension / 盘中实测

At 10:19 ET the real response included a 12-hour ET clock that the previous date-only parser rejected. The final adapter records this as underlying_timestamp, separately from option data. Only date-qualified and time-qualified trade evidence is eligible. Same-day date-only estimates remain visible as stale. Two red timestamp cases preceded implementation. The independent final review passed for the runtime above.

- PYTHONPATH=backend python3.12 dist/p0-session-replay.py and python3 dist/p0-session-scipy.py. Input SHA-256 8b1fdc62b4e813ffeff51147c53176d053a029a4d76caecefafbb6445fdb5b41. Independently reproduced 3,119 included, +19.1917B and 727.30969767 under fixed assumptions. Quote time remains unknown. Once the underlying aged past 45 minutes the stale guard withheld crossings even with a newer fetch.
- Final RADAR_SPY_SOURCE=nasdaq python3.12 -m radar collect --once --macro-only and live API/browser check at 10:22 ET on Dec 24. SPY 739.17, net +19.1314B, flip 727.35, 3,316 included. Near-spot coverage 318/396. Two expirations had no reported OI. The numeric estimate remained visible without a direction or legacy flip. All five locales passed the three-width check on the live response.
- 盘中实测通过。标的时间与下载时间分别校验。期权时间和持仓日期未知，平值覆盖不足时仅显示估算数字。

## FAILED

No failures remain in the final checks. Expected red tests covered interpolation, underflow, expiry, stale evidence, coverage and labels. An intermediate archive check failed on premarket status before the session guard was integrated. Browser testing initially found overflow in a Spanish dialog at 320 px. Final checks passed after wrapping the detail content. The reference fixture assertion changed only after the independent calculation above.

## SKIPPED

No selected tests skipped.

## NOT RUN

No authenticated OPRA request, exhaustive mathematical proof of all roots, long-running collector, full equity sweep, hosted CI or real-position backtest. No commit or push. Stock sampling and dealer-sign assumptions remain unchanged.
