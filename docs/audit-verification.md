# P0 verification / 修复验证

L3 financial logic and persisted state. Branch feat/standalone-radar. Base SHA, Head SHA and Merge-base SHA all 803916e2fb81dc28a6d942314d856efe11f0310e. Dirty workspace, index 7114399c5446c9bc801cdceab0228447b6b628db. All final checks below use the same backend and frontend snapshot including untracked source and tests.

- Starting runtime 6eb32936f5527eb7c22c69c46d7723a5419b105c9b5d918a0987e2668dc6ddb2
- Final runtime ba9b458ceef31bcc6e9aed3ef9ffbd8ba2349f339c3b6ce242736132132a7e54
- Final runtime patch against HEAD including untracked files d794afd89e3d5730a2bcd3e04150c4b1bb8f554276193c7227e2c5cc6da1c5ca
- Identity command python3.12 dist/p0-digest.py. Runtime hash covers sorted nonignored backend and frontend paths and contents separated by NUL bytes. Documentation and generated assets excluded.

## Scope / 范围

Approved. macro/markets owns spread classification. macro/cboe owns quote validity and pairing. macro/collect and application/dashboard apply those rules on collection and projection. equities/reference and iv_reference filter before solving and selection. equities/store isolates series. collector/run holds the lifetime lock and data/store atomically records progress. application/dashboard exposes status through the existing API. frontend snapshot and App render status and quality with five dictionaries.

Supporting. Backend audit, macro and equity suites, frontend tests, CSS, bilingual READMEs, equity notes, plan and report. No new database or external service. No new cycle observed. Pre-existing P1 changes retained. P2 proposals outside scope. No staging, commit or push.

## Evidence / 验证

- FAILED before implementation. Targeted audit, equity, macro and UI tests reproduced missing collector status, legacy inversion, permissive quotes and synchronization issues. Initial git diff --check flagged whitespace in the plan, corrected.
- PASSED backend python3.12 -m unittest discover -s tests (108). Frontend npm test (16), npm run build and git diff --check passed.
- PASSED independent design conditions incorporated in implementation_plan.md. Independent final review against dist/audit-base found no new blockers. Reviewer reran python3.12 -m unittest discover -s tests -p test_audit.py (4).
- PASSED backend RADAR_SPY_SOURCE=nasdaq python3.12 -m radar collect --once --macro-only. GET /api/v1/macro showed running then stopped and recorded completion. This checks process behavior, not success of every feed.
- PASSED node dist/audit-live.cjs with local Playwright and Chrome. Five locales, widths 320/390/1440, status, horizontal overflow and GEX/flip dialog checks. Chinese view showed 11 valid, 3 stale and 1 unavailable.
- FAILED final checks none. SKIPPED none in executed suites. NOT RUN full live stock pool or OPRA/SIP verification due to missing credentials, live regular-session GEX due to market closure, prolonged daemon soak and remote CI. No Git delivery requested.

本次独立复审通过。采集锁只表明本机进程存活，逾期提示依赖时间阈值。采集完成不保证全部数据源成功。免费 Nasdaq GEX 的报价时间及持仓日期仍无法完全核实。旧 IV 序列已隔离，当前缺少授权，不能验证全市场实时样本覆盖。
