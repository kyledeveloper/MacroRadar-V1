# SPY model comparison and study / 模型对照与前瞻研究

## 开启方式 / Activation

在后端采集器的环境中设置本地 JSON 文件路径。示例仅用于说明格式，事件及金额为虚构数据。使用前请核对来源、已知时间及全部除息日。系统验证文件结构与日期，无法代替来源核实。采集器不会自动读取 .env 文件。

Set the local JSON path in the collector environment. The example is synthetic. Verify your source, publication time and full ex-date coverage. Schema and date checks cannot establish authenticity.

```sh
cd backend
export RADAR_SPY_DIVIDENDS=/absolute/path/to/verified-spy.json
python3.12 -m radar collect --macro-only --interval 300
```

```json
{
  "symbol": "SPY",
  "source": "Synthetic example only",
  "known_at": "2026-12-23T12:00:00Z",
  "covered_from": "2026-12-24",
  "covered_through": "2027-02-15",
  "events": [
    {"ex_date": "2027-01-08", "payable_date": "2027-01-20", "amount": 1.6}
  ]
}
```

- 分红金额为美元/股。覆盖期须包含估值日至基准最后纳入到期日。仅在确认期间没有现金分红时提供空列表。缺少文件、超出覆盖期或已知时间晚于估值时不提供美式数值。仅有效快照展示模型对照。
- Amounts are USD per share. Cover valuation through the last included expiry. Use an empty list only for verified zero events. Missing, future or incomplete evidence suppresses comparison. A stale snapshot hides the panel.
- Black-76 主值沿用原远期和共用 IV。美式三叉树按实际单侧报价中点独立反解，按 365 天折年，在除息日美东 09:30 扣除折现至除息日的现金，付款日也按 09:30 近似。40/80 步目标网格分别求解，IV 区间 1%–500%，两次 Gamma 差异超过较大值 12% 时排除。两边按相同合约、持仓和方向汇总。差值为美式减 Black-76，独立四舍五入。差异同时反映 IV 口径、现金分红和提前行权等因素。
- The original Black-76 forward and shared IV remain intact. A separate American trinomial tree solves each side at its midpoint, using actual/365 and a cash jump at 09:30 NY on the ex-date discounted from 09:30 on the payment date. Target grids of 40 and 80 steps independently solve IV in 1%–500%. Reject gamma disagreement over 12% of the larger value. Only matched sides enter both totals. American minus Black-76 is rounded independently. Differences also reflect IV conventions and dividend assumptions.

## 研究约束 / Study limits

只记录升级后实际发布的观测。按来源、方法和估值时刻去重。每个正常交易日美东 15:30 至 15:45（含端点）取首个报价、估值和发布均合格的样本。排除估算、持仓日期不符、覆盖不足、远期回退、未解合约及零值。下个交易日同时间窗首个同源同方法合格现货用于计算绝对涨跌幅。缺失或提前收盘不跨日补齐。SIP 报价独立留存，次日期权链失败不抹去现货。两组各有 30 对才显示中位数。原始价格未复权，除息也会影响结果。免费数据可能长期没有合格分组。默认 900 秒间隔加采集耗时可能错过窗口。常驻运行和历史存储需自行安排容量。

First eligible contemporaneous baseline per source and method in 15:30–15:45 NY on regular sessions. No retrospective backfill. Estimates, undated or incorrect OI, incomplete coverage, forward fallback, unsolved sides and zero net are excluded. Pair with the first reliable same-source, same-method spot next session in the same window. Missing and shortened sessions stay missing. SIP observations survive inventory failure. Both signs require 30 pairs before displaying medians of absolute unadjusted price changes. Ex-dividend moves may affect results. No performance inference. Default 900-second sleeps plus collection time can miss a window.

SQLite spy_observations keeps first-published evidence with no automatic deletion. The query uses the most recent 50,000 in-window rows including independent spots, drops a partially truncated oldest UTC date and counts off-window publications separately. Back up and monitor storage. Demo has no live history. 研究查询最多读取窗口内最近五万条（含独立现货），截断首日时舍弃该不完整日期。窗口外另计总数。历史无自动清理。

## L3 verification / 验证

Base SHA = Head SHA = Merge-base SHA 803916e2fb81dc28a6d942314d856efe11f0310e. Branch feat/standalone-radar, dirty index snapshot 7114399c5446c9bc801cdceab0228447b6b628db (nothing staged). Preserved earlier work. Before runtime ba9b458ceef31bcc6e9aed3ef9ffbd8ba2349f339c3b6ce242736132132a7e54. Final 59-file runtime 6bf77a8590565e2ab0f1f4d39e6d2020a88d821357525e2300fb40ed30635d7b. Backend/frontend patch including untracked files 6f206315d978a5580c442dee1fe6cee5c3470e89625eee651dec46a9e589a742. Identity method in audit-verification.md.

Approved P2 runtime paths and dependencies listed in implementation_plan.md. Related tests, five locales, config, bilingual guides and report support this scope. No general audit changes or parent scanner edits. core owns deterministic pricing and pairing. data owns calendar, source and SQLite evidence. collector binds SIP capture and publication. application.dashboard projects the study via existing API. No additional service. Independent design clauses applied. Independent final review PASS against dist/audit12-base. No blockers. Main operational risk is optional full-chain repricing cost.

- PASSED backend python3.12 -m unittest discover -s tests (127), frontend npm test (18), npm run build, git diff --check. Independent quadrature and binomial references, cash events, convergence, matched sides, concurrent reads, rollback, old database, missing options, window rules and publication order included.
- PASSED local PYTHONPATH=backend python3.12 dist/p1-replay.py. P1 archived headline 19.1917 and ex-0DTE 10.7377 unchanged. Local RADAR_SPY_DIVIDENDS=dist/p2-fixture.json PYTHONPATH=backend python3.12 dist/p2-replay.py took 23.956 seconds on this machine. Archived quotes plus synthetic dividend only. 2,266 of 3,119 sides matched, 366 lacked quotes, 487 failed numeric checks. These figures are test evidence only.
- PASSED local Chrome via node dist/p2-live.cjs and node dist/p2-ui.cjs. Five languages at 320, 390 and 1440 pixels, stale live snapshot and archived comparison. Dist scripts are local validation aids. Repository tests run without those archives.
- FAILED initial red tests for missing functionality, premature one-group statistics, incomplete quality gates and missing SIP outcome. Fixed and rerun. Final failures none. SKIPPED none. NOT RUN live entitled OPRA/SIP, verified real dividend repricing, multi-month prospective collection and remote CI. No staging, commit or push.
