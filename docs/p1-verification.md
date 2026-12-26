# P1 verification / 分期限与情景验证

L3 financial change, local feat/standalone-radar. Base SHA = Head SHA = Merge-base SHA 803916e2fb81dc28a6d942314d856efe11f0310e. Index 7114399c5446c9bc801cdceab0228447b6b628db. Uncommitted tested runtime 6eb32936f5527eb7c22c69c46d7723a5419b105c9b5d918a0987e2668dc6ddb2, patch e84d0b322dc3411dfd8da6c05afe69f79c32fb79b7525591bd9ee8721552dade. Same hash procedure as p0-verification.md, 53 backend/frontend files. Previous feed, Nasdaq and P0 changes preserved. No staging, commits or push.

## Scope / 范围
Approved core/gex.py attribution uses the priced legs in summarize. data/spy.py projects through calculate to the existing publication and dashboard. frontend/src/snapshot.ts, App.tsx, radar.css and all five radar.json dictionaries implement the optional GEX detail. Supporting backend/tests/test_gex_analysis.py, frontend/test/radar.test.tsx, implementation_plan.md, docs/spy.md and this record. No added provider, dependency, state, cycle, private cross-module call or signal. Design and final independent static audit passed. No exceptions.

## PASSED
- Final runtime, backend python3.12 -m unittest discover -s tests (99), frontend npm test (15), npm run build, git diff --check. No skipped tests.
- Local PYTHONPATH=backend python3.12 dist/p1-replay.py compared to independent python3 dist/p1-reference.py using SciPy and the P0 archived 2026-12-24 10:19 ET sample. 105, 1072, 1942 sides, respectively +8.4540, +6.1472, +4.5905 billion. Excluding expiry day +10.7377 billion, 3014 sides. Base +19.1917, reverse −19.1917, all long +38.4805, all short −38.4805. Rounded values are estimates.
- RADAR_SPY_SOURCE=nasdaq python3.12 -m radar collect --once --macro-only at 2026-12-26 05:43 UTC on runtime 6518f70af8bc2b478c8b0aebd8eb75a784f716082b4c6ac113d96e45660ab0c1 before final CSS-only adjustment. Final browser checks node dist/p1-ui.cjs and node dist/p1-live.cjs, Chrome, 5 locales at 320, 390, 1440 px. Live API showed stale estimates, no 0DTE, remaining 3158 sides totaling +11.2416 billion. Local diagnostic scripts and raw data excluded from source ZIP.

## FAILED / SKIPPED / NOT RUN
No final failures. Expected initial red phase exposed missing analysis (four backend and two frontend cases). No skipped checks in selected suites. No authenticated OPRA, new intraday capture, remote CI or backtest. The parent scanner was not modified or tested. Missing OI and unknown option timestamps remain limitations.

盘中存档回放、休市实采、移动布局与独立审查均已通过。空分组显示横线，数据不足时不生成方向信号。持仓方向仅为假设，实际做市商持仓仍不可核实。
