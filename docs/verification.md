# 验证与独立复审 / Verification and review

[中文说明](../README.zh-CN.md) · [English guide](../README.md) · [Source baseline](source-baseline.md)

## 交付身份 / Delivery identity

2026-12-23 · L3，涉及金融计算、持久化和共享发布状态。原项目 Base SHA、Head SHA、Merge-base SHA 均为 `629fd265ff46b0232cac1353e72fff8ac831e59d`，索引 `ba85e6d7cd6440a814995888e07b19c1e0932c6a`。原项目的非本任务缓存变更详见基线，未写入、暂存或迁移。

MacroRadar-V1 is a separate local Git repository on feat/standalone-radar. Base SHA, Head SHA, Merge-base SHA and upstream are **N/A** because it has no commits. Index from git write-tree is `4b825dc642cb6eb9a060e54bf8d69288fbee4904`. There is no staged patch. All delivered sources are working files. No automatic commit, remote creation or push. Without a HEAD tree the prescribed pre-commit baseline comparison cannot be made.

以下最终离线测试、浏览器检查和最终独立代码复审绑定同一工作区内容快照 **D**。47 个前后端文件包含测试、固定样本及锁文件，不包含文档、构建产物、运行数据、依赖目录和凭据。由于新仓库尚无提交，以路径和完整内容摘要标识新增文件。复算命令在新仓库根目录执行。

```sh
python3.12 - <<'PY'
from pathlib import Path
import hashlib, subprocess
paths = subprocess.check_output(["git","ls-files","--cached","--others","--exclude-standard","--","backend/","frontend/"]).decode().splitlines()
print(len(paths),hashlib.sha256(b"".join(p.encode()+b"\0"+Path(p).read_bytes()+b"\0" for p in sorted(paths))).hexdigest())
PY
```

| Snapshot | Files | SHA-256 |
| --- | ---: | --- |
| A | 45 | 4a0a8c31ab64390528fd2598e2dac5639894807087ce038846d00e472c014619 |
| B | 47 | ec36cd52ca650986b582ebe1247fb98bc6832874bb8b33268c06023e07246611 |
| C | 47 | 2d44f304a8bd5339e14b245ab7fd3df691c394879b72ba35d22c7da76117c633 |
| **D** | **47** | **a926dbf50ab3a0dddf1a4a4e03e86d64d78c0336228e4aee15bb034301d3c0dd** |

## 范围和边界 / Scope ledger

| 类别 | 文件与行为 |
| --- | --- |
| 已批准 | frontend/src、frontend/locales、frontend/index.html 负责全页展示、五种语言、状态和读取。backend/radar 下 __main__、api、application、collector、demo、core、data、equities、macro 包含独立运行、采集、导入、演示隔离、金融指标和本地存储。 |
| 必要配套 | frontend/package*.json、tsconfig.json、vite.config.ts 固定构建和代理。frontend/test、backend/tests 包含边界测试与 SPY 对照样本。.gitignore、.env.example、两份 README、implementation_plan.md 和 docs 下的方案、说明、核验记录支持配置、审查和复现。生成的 HTML、预览图和编译资源只用于交付。 |
| 范围外 | 原库的 universe_cache.json 和其他原项目内容原样保留。未迁移账户、持仓、扫描器、个股诊断、用户数据和策略状态。 |

| Boundary evidence | Detail |
| --- | --- |
| Owner & entry point | React App → snapshot.load → GET /api/v1/macro → api.response → application.dashboard → data.store.read. CLI __main__ wires serve, collect and import. collector.refresh calls macro.collect, data.spy.collect and equities.collect. collector.ingest reuses equities.import_csv. |
| Dependency delta | core owns pure GEX, rate and calendar logic. equities.reference owns IV and rank rules. equities.store owns evidence and membership tables. data.store owns the single writer lock, connection lifetime and published document. application.equity_update projects the pool. API reads never start a scan. No parent package, scanner database, cross-page globals or second formula in React. |
| Regression evidence | Static import guard in test_service, HTTP response checks with network blocked, temporary stores, rollback, restart, provider fakes, live and demo browser checks and clean-room build. Manual inspection found no new import cycles or private dependencies across domains. Static checks do not prove absence of dynamic imports or real feed errors. |
| Exceptions | No accepted boundary exceptions. Full real-world availability remains unverified. |

## 方案与代码红队裁决 / Independent review

- 设计阶段的两个阻断项、整改后方案摘要及原项目回放结果见 [source-baseline.md](source-baseline.md)。用户确认之后进入实现。现有方案文档已补记最终接入方式。[中英文流程图验收](blueprint-review.md) 单独记录。
- A 发现 SPY 数据源不能核验完整性和持仓日期，可能接受中间到期日缺失的链，长任务可能误用起始时刻。加入独立合约清单、前一交易日持仓日期、OPRA/SIP 对齐及单调时钟校正，增加回归用例。
- B 复审确认上述校正，但指出无凭据回退仍无法满足校验要求。移除这条公开期权链路径，明确返回 missing_credentials，增加断网测试。C 独立复审通过。
- D 根据实际采集修正广度原因误用 IV 原因的问题，增加三种原因的回归测试。独立审计员核对 47 文件摘要，确认所有早期阻断项已关闭，无新阻断。真实授权和严格时间同步下的可用性仍待验证。

## PASSED · D

Clean temporary directory outside both repositories. No copied node_modules, database, .git, parent code or credentials. Commands executed from backend and frontend respectively.

```sh
env -u PYTHONPATH /opt/homebrew/bin/python3.12 -m unittest discover -s tests
```

50 backend tests passed. Includes 89/90 and 252-day windows, conflicts and evidence rejection, early close, incomplete pages, coverage, GEX replay, zero handling, provider errors and API isolation.

```sh
npm ci --offline --no-audit --no-fund
npm test
npm run build
```

5 frontend tests passed. TypeScript and Vite production build passed with Node 24.19.0. npm reported install script advisories for esbuild and fsevents. No permission changes were needed.

```sh
env -u PYTHONPATH python3.12 -m radar serve --mode demo --port 8877 --static ../frontend/dist
```

Chrome via a temporary Playwright harness checked the production bundle at 320, 390 and 1440 CSS pixels. Each of five locales displayed 15 metric buttons with no horizontal overflow. On each width all 15 Chinese dialogs opened and closed, refresh returned HTTP 200 and no page errors were recorded. The separate live page on 8766 showed missing credentials on SPY and IV and insufficient coverage on breadth. The temporary 8877 process was deliberately stopped after the checks.

## 实际采集 / Live observations

- B · `python3.12 -m radar collect --once` 正常退出，读取 503 个成分证券，目标交易日 2026-12-22。公开日线只有 1 个满足连续 50 日要求。没有授权，IV 合格证券 0 个。两项均未发布数值。
- C · `python3.12 -m radar collect --once --macro-only` 正常退出。D 使用同一份本地证据经 equities.summary 和 application.equity_update 重新发布股票池，没有改动原始样本。D 的 GET /api/v1/macro 显示 13 个宏观字段中 10 个有效，包含 VIX3M 等辅助字段。此计数与界面的 15 个入口口径不同。
- The demo's SPY replay matches 3,257 included contracts, net USD 3,037,297,012.56 per 1% and flip 776.3522. These figures are strictly an offline comparison.

## FAILED

- 最终 D 的离线测试、构建、浏览器检查无失败。外部数据验收仅部分成功。高收益债利差、SPY HV20 和依赖它的 VRP 缺少有效观测。广度不足 80%。早期公开 SPY 链请求被拒且无法核验。缺数据不会用零或示例填充。
- Superseded red runs exited 1 for initially absent modules and for exposed defects in chain completeness, OI dates, credential handling, stale intraday state and clock use. The prior zero-GEX fixture was outside the freshness window. An intraday clock now tests a valid zero and separate assertions cover stale data. The last red command `python3.12 -m unittest discover -s tests -p test_application.py` reproduced missing_credentials instead of insufficient_coverage for breadth. The final full run includes the corrected behavior.

## SKIPPED

No tests skipped in the final targeted suites. No staged audit or commit hooks invoked because there is no staged change or commit.

## NOT RUN

No authenticated OPRA/SIP online run, multi-month live accumulation, user-supplied archive validation, hosted CI, production deployment or remote publication. No credentials or archive supplied. A single latest chain may fail strict freshness checks even with entitlements. No full parent suite because the application was extracted outside it. Parent baseline tests and their identity are recorded separately.
