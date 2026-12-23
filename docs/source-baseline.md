# Source baseline / 原项目基线

All evidence is for the source project only. 以下测试只对应原项目，不代表新仓库的功能已经通过验收。

- Source Base SHA = Head SHA = Merge-base SHA = 629fd265ff46b0232cac1353e72fff8ac831e59d (main, origin/main).
- Index = ba85e6d7cd6440a814995888e07b19c1e0932c6a. Unstaged git diff --binary SHA-256 = dccea8c684f0bc94ec614cdcc001a396d55353c3d408ef5b95a5436ce796af57 before and after checks. The only dirty path is unrelated src/leaps_scanner/data/store/universe_cache.json. No staged or untracked paths.
- Target = independent local repository MacroRadar-V1, feat/standalone-radar, no existing commits, upstream or merge base. Empty index 4b825dc642cb6eb9a060e54bf8d69288fbee4904.
- Design review L3. Initial plan bec5e8b5bc98b3fb08490abb7b97210ee936837a8e5331f2c0d4120bc432872f had two blockers. Independent second review of 91d72e33edbe97bb7bc79757136f9b17038facc3fc8fed9d574ee00eca5ed5de found both addressed at design level. Remaining risks include SPY provider timestamps, missing near-close quotes and coverage. Unverified timestamps cannot be replaced by retrieval times. Real provider access has not been tested.

## PASSED

Source root, 57 offline tests

```sh
.venv/bin/python -m pytest -q -p no:cacheprovider tests/python/test_macro_dashboard_application.py tests/python/test_macro_extended.py tests/python/test_option_wall_gex_b76.py tests/python/test_option_wall_gex.py tests/python/test_review_fix_gex_expiry_close.py
```

Source frontend directory, 7 tests

```sh
npm test -- --run test/macroRadarDrawer.test.tsx
```

## SPY comparison / SPY 对照样本

The original test_option_wall_gex_b76.load_spy fixture (tests/python/fixtures/spy_chain_2026-10-09.json, SHA-256 aed584548b5d8d9275f5c468478686c7bff00c1ca387f97b017954ce0d5c1b8d) was replayed directly with compute_gex and RateCurve(dict(DEFAULT_RATE_CURVE)). Use the embedded 2026-10-10T00:32:03.851073-04:00 clock, not the filename. This is a deterministic model comparison only. The fixture is not a live quote or an IV history source.

| Measure / 指标 | Expected / 原始输出 |
| --- | --- |
| Spot / 现价 | 778.57 |
| Raw rows / 原始行数 | 4661 |
| Expirations / 到期日数 | 14 |
| Included / 纳入计算 | 3257 |
| No valid quote / 无有效报价 | 32 |
| Below no-arbitrage floor / 低于无套利下界 | 25 |
| Unsolved / 未解出 IV | 0 |
| Fallback forward expiries / 使用回退远期的到期日数 | 0 |
| Net GEX / 每变动 1% 的美元净敞口 | 3037297012.56 |
| Gamma flip / 零伽马价 | 776.3522 (crosses_neg_to_pos) |

## FAILED / SKIPPED

None in these baseline suites. Diagram-specific results are in [blueprint-review.md](blueprint-review.md).

## NOT RUN

The parent repository is read-only. The complete source suite, including other consumers flagged by the source plan tool (134 potentially affected suites for an in-place change), was not run. No source contracts changed. No application tests or live market requests for the new repo at design stage.

