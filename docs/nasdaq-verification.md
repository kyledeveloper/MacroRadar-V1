# Nasdaq 免费入口验收 / Public Nasdaq verification

[中文说明](../README.zh-CN.md) · [English guide](../README.md)

2026-12-24 · L3 · 金融输入与公开接口质量标记。用户明确要求恢复原 Nasdaq 免费路径。原 Black-76 公式和 OPRA/文件严格校验保持原样。

## Code identity / 版本
Base SHA = Head SHA = Merge-base SHA = 803916e2fb81dc28a6d942314d856efe11f0310e.
Branch feat/standalone-radar. Index 7114399c5446c9bc801cdceab0228447b6b628db.
Dirty working tree, no commit or push. Previously approved public-daily repairs are preserved.
51 backend/frontend paths, sorted relative paths + NUL + content + NUL SHA-256
b1b6ae9186323ad2a5662d3179214af23e645d82b45e220a7fcb27ac42d33cf6.
Runtime patch digest, tracked git diff --binary HEAD -- backend/ frontend/ plus sorted
untracked git diff --no-index --binary /dev/null path, SHA-256
325e97aed061943d01aa50f3d6ab630a3afd4de6172e5b0abec54b69adc006eb.
Tests, final independent static review and final live checks bind to this code.
Documentation-only additions after that snapshot do not change these runtime paths.

## Scope and boundaries / 范围及边界
Approved behavior paths are data/nasdaq.py (new public transport/parser),
data/spy.py (source selection and model adapter), application.py (freshness and legacy quality),
frontend/src/App.tsx and snapshot.ts, synchronized five locale packs and their tests.
Necessary supporting paths are backend/tests/test_nasdaq.py, test_service.py,
.env.example, both READMEs, docs/spy.md, this report and implementation_plan.md.
Earlier daily.py, public-feed repair tests and associated docs remain separately
documented in docs/equities.md and dist/feed-verification.md. No unrelated changes included.

collector.refresh → spy.collect → nasdaq.fetch → http.get. Nasdaq returns data only,
spy reuses core.gex, application projects the existing publication, and React formats it.
data.store remains the single persistence/lock owner. No new cache, parent import,
dynamic service locator, formula copy or cross-page state. Static import guard and
network-blocked API tests run in the normal unittest suite. No known cycles observed.
No accepted architectural exceptions. Independent market inventory is unavailable,
so coverage is explicitly provider-reported and the result is estimated.

## Independent inquest and remediation / 独立复审
Design required separating observation/retrieval time, preserving quote pairs with unknown
OI and disclosing missing-term contributions. The arbitrary 38-day minimum terminal
listing gate is inappropriate for the public response when no expiry is listed there.
The full requested window is retained. Every expiry with known positive OI needs solved
calls and puts with usable own-side quotes. Entirely unknown expiries are disclosed.
No user-unapproved percentage threshold was added.

The code auditor identified legacy clients lacking estimate quality, hidden fallback
forward warnings and zero-OI expiries being labeled unknown. All were fixed with red
regressions. Final independent static re-review found no new blockers. The reviewer
did not execute tests independently. The author verified final live collection after
the last quote-side gate was added.

## PASSED
Final runtime snapshot.
- backend python3.12 -m unittest discover -s tests. 77 tests passed, including original
  SPY regression replay. Repeated with socket connect and DNS blocked.
- frontend npm test. 9 tests passed, including estimate-only parsing, stale quality,
  locale parity and fallback warning.
- frontend npm run build. TypeScript and Vite production build passed.
- git diff --check. Passed.
- RADAR_SPY_SOURCE=nasdaq python3.12 -m radar collect --once --macro-only.
  Final code published successfully at 2026-12-24T08:38:26.463427Z.
- Final Chrome checks at 1440, 390 and 320 CSS pixels and all five locales.
  No horizontal overflow or page errors. GEX and flip dialogs preserve estimate
  quality and unknown observation time. The legacy API marks estimated fallback true.

## Real observations / 真实采集
The final published estimate has spot 734.44, 4,792 returned contract sides,
3,258 with known OI and 2,979 included. Net GEX is +10.3903 billion USD per 1%,
flip 724.60, curve dated 2026-12-23. Source quote time and OI date remain unknown.
The 2027-01-06 expiry has entirely unknown OI. Missing/unsolved contracts can alter
both direction and crossing. The model uses retrieval time as its valuation clock.
These are known-subset estimates, not independently verified whole-market values.

## FAILED
Superseded red tests exposed the absent adapter, missing source selection, legacy
quality omissions, quote-side validation and zero/unknown classification. Fixed.
One source-selection red test initially reached the network because its transport
stub was missing. It was interrupted (exit 130), corrected to block the adapter,
then the final full suite passed with DNS and sockets disabled. A deterministic
fixture initially used pre-request NOW after adding request-duration timing, so
the helper now freezes the fake duration and separately tests a slow request.
Early live requests timed out. A request with normal Nasdaq origin/referer
headers succeeded, and the final adapter includes those headers with bounded retries.

## SKIPPED
No final targeted tests skipped. Staged commit audits and hooks do not apply because
nothing was staged or committed.

## NOT RUN
Long-running unattended availability, authenticated OPRA permissions, independent
exchange-wide inventory reconciliation, multi-user public hosting, CI and remote push.
Only single-pass collection and local serving were run. Source 403/429/timeouts can
still prevent future refreshes. Existing values are retained as stale on failure.

## 中文验收结论
免费入口已恢复。页面显示估算状态、抓取时间、未知报价时间、已知 OI 侧数及实际纳入数。
旧接口也保留质量标记。未更改未知 OI 为零，缺失数据可能影响正负和交点。
服务默认无凭据时使用 Nasdaq，已有 Alpaca 凭据时可用 RADAR_SPY_SOURCE=nasdaq
指定免费来源。本次尚未提交或推送，长期稳定性未验证。
