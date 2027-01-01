[English](README.md) · 简体中文

# MacroRadar-V1 市场雷达

独立的 React 全页、Python 只读接口和后台采集器。点击任一指标查看定义、单位、来源、观察时间和不可用原因。页面支持简中、英语、日语、韩语和西班牙语，无需启动原扫描器。

## 先看演示

在项目根目录执行。使用 macOS 或 Linux、Python 3.12、系统时区数据库和 Node.js（验证版本 24.19.0）。后端只用标准库。交付压缩包附带构建好的 frontend/dist，解压后可以直接进入 backend 执行最后一行。

```sh
cd frontend
npm ci
npm run build
cd ../backend
python3.12 -m radar serve --mode demo --static ../frontend/dist --port 8765
```

打开 [演示页](http://127.0.0.1:8765/)。演示使用固定示例，SPY 数值来自原项目回放。演示不会读写采集数据库。按 Ctrl+C 停止。

## 启动真实采集

从根目录打开两个终端。第一个运行页面与只读接口。

```sh
cd backend
python3.12 -m radar serve --static ../frontend/dist --port 8766
```

在第二个终端为采集进程配置所需的环境变量，再启动采集。

```sh
cd backend
python3.12 -m radar collect
```

打开 [行情页](http://127.0.0.1:8766/)。盘中采集默认在上一轮结束 900 秒后再检查。页面每分钟读取已发布快照，手动刷新也读取快照。

首查时间按美东时间计算。股票池在收盘后 15 分钟、HV20 在 20 分钟、Nasdaq SPY 参考快照在 30 分钟、Cboe 指数收盘和 MOVE 在 45 分钟、P/C 在 90 分钟后开始检查。国债和 TIPS 从 18:00 开始，HY OAS 在下一交易日 10:45 至 15:30 检查。其他日频源检查至 21:00，仍缺失时可在下一交易日 08:00 至 12:00 补采。宏观日频数据缺失至少间隔一小时重试。公开端点的首查时间是采集缓冲，实际到达时间由供应商决定。Cboe 收盘数据保存在本地，VRP 只用同日 VIX 与 SPY 的收盘数据计算。

配置 Alpaca OPRA/SIP 后，正常交易日 15:30 在独立后台任务采集 SPY 研究样本，失败时在 15:45 前每三分钟重试。

| 在 backend 目录执行 | 用途 |
| --- | --- |
| `python3.12 -m radar collect --once` | 立即采集一轮，包含股票池。补采当日缺失数据或更换名单后可用 |
| `python3.12 -m radar collect --once --macro-only` | 更新宏观指标和 SPY，跳过股票池 |
| `RADAR_SYMBOLS=AAPL,MSFT,BRK.B python3.12 -m radar collect --once` | 用自定义名单替换标普 500 成分证券 |
| `python3.12 -m radar backfill --days 30` | 回填截至最近完整美股交易日的 30 个自然日 |
| `python3.12 -m radar import /path/to/history.csv` | 停止常驻采集后导入带证据的历史原始报价 |
| `python3.12 -m radar serve --mode offline --static ../frontend/dist` | 仅查看已有本地快照，默认使用 8765 端口 |

各指标详情显示健康度参考区间或相对比较方法，并可查看 30、90 或 365 个自然日内**已入库**的日终历史。SQLite 的 `metric_eod` 按指标和纽约交易日保存，每日一条，缺失日留空。SPY GEX/零伽马价的日终历史主要来自 Nasdaq 收盘参考估算，并单独标明。严格 OPRA 模式仅在完整报价证据的估值时刻恰好等于交易所收盘时刻时入库；常规盘中快照不会转成日终历史，因此该模式下图表可能为空。回填广度和 IV Rank 需要当日成分名单和达到覆盖要求的底层记录。

### V2 宏观指标扩展

页面保留原有 17 个市场结构指标与 SPY GEX 研究，并新增 23 个宏观指标：

- **P0**：`be10`、`be5y5y`、`igoas`、`nfci`、`dxy`、`wti`、`gold`、`copper`。
- **P1**：`sahm`、`unrate`、`claims`、`ffr`、`fedbal`、`rrp`、`nfp`。
- **P2**：`cpi`、`corecpi`、`pce`、`corepce`、`ip`、`sent`、`cape`、`erp`。

宏观系列来自 FRED。DX-Y.NYB、CL=F、GC=F 和 HG=F 来自 Yahoo Finance。Shiller 镜像提供上一个完整月的 CAPE。`erp` 字段表示 CAPE 盈利收益率减去此前可用的 10 年期名义美债收益率，单位为百分点。GDPNow 和 ISM 暂不纳入。详见 [V2 验证与数据源核对](docs/macro-v2-verification.md)。

采集器按 `backend/radar/macro/release_calendar.json` 中的纽约时间日历运行。每天 08:00 至 20:00（美东），月度系列在预定发布时间后检查对应期次，缺数时每小时最多重试一次。FRED 的 UMCSENT 延迟一个月，因此按上一参考月取数。最后一期即使没有下次发布日期，也在日历有效期内保留。经济日历显示最新实际值和已知的下次发布时间。

常驻采集器每天美东 06:00 后首次运行时在后台尝试同步官方日程，覆盖 BLS 的就业报告和 CPI、BEA 的个人收入与支出、以及美联储 G.17 工业生产。BLS 直连失败时，采集器会校验官方发布表的公开文本版本。校验通过的改期和新增日期自动生效。提交排期时会复查已登记的实时发布，采集提交前也会复查当前日程。明确取消的期次，以及前后相邻月份均可核验的 BLS 缺项，可以从排期中移除。日历会保留取消状态，官方直连排期可恢复该期。所有来源均不可用或校验失败时保留该日程上一个版本。部署新版内置日历会应用新版日期和规则，并保留能连续衔接的同步排期。密歇根大学消费者信心、CAPE 和周频日程继续使用随项目提供的日期或规则。

在 `backend` 下运行 `python3.12 -m radar sync-calendar` 可立即检查。数据目录中的 `release-calendar.sqlite3` 保存完整版本和每次检查结果，包括来源 URL、响应的 SHA-256、校验状态和失败原因。可通过 SQLite 查询 `calendar_versions` 和 `calendar_sync_runs`。

周频和月频历史按发布日期展示，包括非交易日。月频历史按参考期保存一条读数，展示时使用生效日历校验日期。运行 `python3.12 -m radar backfill --days 365 --v2-only` 可回填 23 个 V2 指标。回填记录标明可能包含修订，已有实时采集值会保留。旧版按参考期记录的周频历史不会出现在查询结果中。快照接口保持 schema v2。

## 数据和限制

- **SPY** 显示净 GEX、正负状态和零伽马价。默认无凭据时通过 Nasdaq 免费链计算延迟估算，显示 OI 覆盖和抓取时间。配置 Alpaca 时使用合约清单、前一交易日持仓量、OPRA 期权和 SIP 标的行情。请只在采集进程设置 `APCA_API_KEY_ID`、`APCA_API_SECRET_KEY` 和适用的 `RADAR_ALPACA_ENV`。也可用 `RADAR_SPY_FILE` 指向带独立清单的可信快照。[数据要求与文件格式](docs/spy.md)
- **股票池** 默认采集标普 500 成分证券。IV 需要授权的 OPRA、SIP 和公司行动数据，取收盘前 5 分钟内的 30 天平值看涨期权估计。每只证券取含当日最近 252 个有效交易日，至少 90 日。IV Rank 中位数与 50 日广度各需 80% 覆盖率。页面分别显示合格数量和最长历史。没有凭据时仍会尝试公开日线，无法自动积累 IV。[CSV 导入、去重与口径](docs/equities.md)
- **公开指标** 来自美国财政部、Cboe、FRED、Yahoo Finance 与 Shiller PE10 月度镜像。V2 发布日来自 BLS、BEA、美联储和密歇根大学的公开日程。最后一个收盘价缺失时使用 [StockAnalysis 交叉校验](docs/equities.md)。网络、授权、时间戳或覆盖不足会影响可用性。演示数据不会填入行情页。
- **存储** 默认写入 backend/var。使用相同的 `RADAR_DATA` 绝对路径可让不同进程共享快照。采集与导入互斥，接口可同时读取。请妥善保存历史库和原始归档。后端直接读环境变量，[配置示例](.env.example) 不会自动加载。

## 开发与验证

只运行 API 时省略 `--static`。在 frontend 运行 `npm run dev`，Vite 默认将 /api 转到本机 8765。分开部署时在构建前配置 `VITE_API_BASE`，接口侧设置 `RADAR_ALLOWED_ORIGIN`。默认绑定回环地址，无登录功能。GET /health 检查服务，GET /api/v1/macro 返回 schema v2。

```sh
cd backend
python3.12 -m unittest discover -s tests
cd ../frontend
npm test
npm run build
```

[实施方案](implementation_plan.md) · [原项目对照](docs/source-baseline.md) · [验证与审查记录](docs/verification.md)

### 采集状态与时效

页面每分钟刷新。运行中和等待中表示本地采集进程持有运行锁。单次采集退出后显示已停止。上次完成只表示采集轮次结束，各指标仍有独立的观测时间和质量标记。运行超过 30 分钟或超过计划时间 1 分钟仍在等待会提示逾期。导入历史不会更新采集完成时间。

10 年减 2 年利差仅在负值时显示倒挂。VIX 与 VIX3M 盘中报价须来自当日常规交易时段、各自不超过 30 分钟且相差不超过 5 分钟。也可同时采用最近已收盘交易日的日线。IV Rank 新序列仅接受行权价偏离现价不超过 5%、买卖价差不超过中价 20% 的样本。旧记录保留，需重新导入原始报价或积累新样本。[验证记录](docs/audit-verification.md)

V2 日频系列沿用完整交易日规则。到达下次发布时间而源站仍缺少目标期次时，上一期标记为过期。更换日历版本后会重新校验读数。周频日历使用发布机构的常规节假日规则。CAPE 日期是月度镜像的计划检查日期。

### SPY GEX 研究

点击 SPY 净伽马敞口查看分期限、去除当日到期、四种持仓情景和前瞻研究。运行采集器才会积累新记录。免费 Nasdaq 估算不进入严格配对。美式对照需在采集进程设置 `RADAR_SPY_DIVIDENDS` 指向可核验的本地现金分红日历。详见[日历格式、样本限制和验证](docs/p2-verification.md)。

## 可靠性检查与恢复

页面的「系统状态」列出待核验、逾期、等待更新和受限指标，以及最近的历史审计和备份检查时间。实时页连接失败时，当前标签页保留最后一次成功读取的数值，标为过期，恢复连接后自动更新。刷新整个页面不会保留缓存。

| 只读接口 | 判断方式 |
| --- | --- |
| `GET /health` | HTTP 服务可响应 |
| `GET /health/collector` | 实时模式检查运行锁及逾期时间。停止、状态未知或逾期返回 503。`last_success_at` 是最近至少一次产生有效读数的采集轮次完成时间，空轮次只更新 `last_completed_at` |
| `GET /health/data` | 返回逐指标检查、来源分组、历史缺口和备份结果。有逾期、待核验或备份检查失败时返回 503，仍可读取 JSON。演示模式禁用此检查 |

健康检查采用纽约时间。日频指标一般在首查后另留一小时，国债等在 19 点检查。HY、IG 和联邦基金利率留到下一交易日。已有读数超过预定发布时刻后，运行监控另留一小时，页面的原始时效判定保持不变。历史缺口单独列示，含授权、样本覆盖或零伽马无交点等原因可能造成的空白。缺口数量本身不触发告警。

### 读数核验

对比七个自然日内的前值。默认审查阈值为黄金 25%、铜 35%、美元指数 15%、WTI 50%、VIX 100%、VIX3M 80%，10 年国债、TIPS 和两项盈亏平衡通胀率为 1.5 个百分点。超过阈值且没有同日交叉确认时暂停该读数和相关衍生指标，保留此前读数并标记过期。实际市场剧变也可能触发审查。规则见 `backend/radar/quality.py`。

采集时，使用 FRED [DGS10](https://fred.stlouisfed.org/series/DGS10)、[DGS2](https://fred.stlouisfed.org/series/DGS2) 和 [VIXCLS](https://fred.stlouisfed.org/series/VIXCLS) 核验最近完整交易日。允许差异分别为 10 年期收益率 1 个基点、10 年减 2 年利差 2 个基点、VIX 收盘值 0.05 点。主源缺失时允许同日备用值。备用源延迟时沿用通过校验的主源。已发生冲突的同日读数需要重新比对一致才能解除隔离。备用收益率不能用于构造完整定价曲线，VIX 日线不能验证盘中报价。FRED 的 VIX 来自 Cboe，不能排除上游共同错误。

可在数据目录的 `radar.sqlite3` 查询 `quality_events` 中的候选值和原因，以及 `quality_holds` 中禁止回填的日期。前者在首次异常时建立。历史回填做连续性检查并尊重隔离记录。若旧日期已超出实时采集范围，冲突仍需人工核验。

### 无人值守

在 backend 目录运行以下命令，指定数据目录时把 `--data /绝对路径` 放在子命令前。

- `python3.12 -m radar audit` 只读检查最近 30 天的交易日与发布日期。常驻采集器每天及自动回填后更新 `history-audit.json`。
- `python3.12 -m radar collect --recover-history` 启用备份和自动回填。已有常驻进程时无须再启动。等待时每 30 秒复查时钟，超过预定时间 5 分钟时重查调度。临时请求失败耗尽重试后，按主机退避 10 至 300 秒，成功后重置。
- `python3.12 -m radar verify-backup` 将最新本地备份复制到临时目录，检查 SQLite 完整性、快照与历史接口。自动备份后也会执行，结果保存在 `backup-check.json`。此命令不会覆盖生产库。
- 可设置 `RADAR_BACKUP_DIR` 为已挂载的独立私有目录绝对路径，保存通过验证的副本。目标不存在时报告失败，不会自动创建挂载目录。外部副本按日期保留，需自行管理容量。
- 常驻采集器将状态变化写入日志和 `alerts.json`。macOS 可设置 `RADAR_LOCAL_ALERTS=1` 开启本机通知，默认关闭。要检测采集器自身停机，应从独立进程轮询健康接口。
