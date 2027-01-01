# 股票池采集与历史导入 / Equity collection and historical imports

## 股票池与采集

默认股票池来自 [S&P 500 成分证券公开列表](https://github.com/datasets/s-and-p-500-companies)。采集器为每个已完成交易日保存第一次成功读取的名单、读取时间和名单摘要。它是采集日看到的名单，不代表过去某一交易日的真实成员构成。自定义名单替换整个股票池。代码统一为大写，BRK-B 与 BRK.B 合并，BRK.A 单独计入。覆盖率使用实际独立证券数量。

把 `APCA_API_KEY_ID` 和 `APCA_API_SECRET_KEY` 放在采集进程的环境变量中，所需数据包括 [Alpaca SIP 日线](https://docs.alpaca.markets/us/reference/stockbars)、[公司行动](https://docs.alpaca.markets/us/reference/corporateactions-1) 和 [OPRA 期权链](https://docs.alpaca.markets/us/reference/optionchain)。没有密钥时只尝试从 Yahoo 公开日线计算广度，不写入 IV 样本。遇到拒绝授权或限流时停止本轮请求。可通过 `RADAR_EQUITY_INTERVAL_SECONDS` 设置逐证券等待时间，默认 0.35 秒。每次重新采集跳过当日已存的证券，缺失记录可通过再次采集补齐。

- **50 日广度**使用截至目标日连续 50 个交易日的拆股调整收盘价，统计最新价严格高于其 50 日均线的比例。使用有效证券数作分母。
- **30 天 IV Rank** 在收盘 15 分钟后查询最新报价，使用收盘前 5 分钟内的有效看涨报价、同日未调整标的收盘价、期限利率和过去一年的现金分红收益率。采用原项目的美式看涨求解器及总方差插值。精确到期优先，否则要求 21–45 天范围内存在分居 30 天两侧的有效到期日，两个报价相差不超过 60 秒。提前收市按实际收市时间计算。这是盘末报价估计，非官方结算价。报价错过窗口、无合适到期日、缺失利率等均不计入，最新快照无法回填过去交易日。
- 每只证券采用包含当日的最近 252 个有效样本，至少需要 90 个，极差不超过 0.000001 时排名为 50%。先计算各自排名，再对同一交易日取中位数。IV Rank 和广度分别达到 80% 覆盖率才发布。进度中的 `max_days` 指样本最多的单只证券的有效日数，不能代表所有证券已准备完毕。
- 只从可信归档导入下列格式。日期、价格及时间一致性校验无法证明文件的真实来源。导入前先采集本交易日的默认名单，或者在导入时指定自定义名单。离线导入不会联网补充默认名单。

### 历史重算

回填广度和 IV Rank 时，自定义名单按每个交易日保存的成员重算。当前的 `RADAR_SYMBOLS` 用于选择自定义股票池，历史日期没有名单时跳过。导入 CSV 时，如果当日已有自定义名单，汇总沿用该名单。首次通过导入产生可发布的自定义指标时，系统保存名单，采集时间留空。

导入时，系统会复核冲突报价所在交易日以及其后仍受影响的 IV Rank。手动完整回填也会在所选时间范围内复核已有冲突。若有效样本或覆盖率不足，或缺少核验所需的当日名单，系统会撤下无法核验的历史排名，保留原始报价和冲突记录。

## CSV

Use UTF-8 with this exact set of fields. The example illustrates the format with synthetic data. It is not market history.

```csv
symbol,session,contract,bid,ask,quote_at,close_symbol,bar_at,spot,rate,rate_date,dividend_yield,retrieved_at,feed,method
AAPL,2026-10-07,AAPL261106C00100000,3,3.1,2026-10-07T15:59:00-04:00,AAPL,2026-10-07T04:00:00Z,100,0.04,2026-10-07,0,2026-10-07T16:30:00-04:00,alpaca-opra-sip,call30-v1
```

| 字段 / Field | 规则 / Rule |
| --- | --- |
| symbol, session, contract | 股票代码、美东交易日、OCC 看涨合约代码。Group all rows of each symbol and New York session contiguously. Supply the available eligible raw contracts, including the nearest ATM contracts for relevant expiries. The strike uses thousandths of USD. |
| bid, ask, quote_at | 美元双侧有效报价、带时区的行情时间。Positive, uncrossed quotes. Use the provider's RFC 3339 timestamp within five minutes up to and including the actual close, with offsets or Z. |
| close_symbol, bar_at, spot | 同一证券及同日 SIP 原始日线。Use the raw unadjusted close and the provider's bar timestamp at New York midnight at the start of the same day. |
| rate, rate_date, dividend_yield | 利率、利率日期、股息率。Use annual decimal fractions for the tenor rate and trailing dividend yield. Include a Treasury observation from that session or up to four calendar days earlier. |
| retrieved_at | 原始行情采集时间，含时区。Original retrieval time, at least 15 minutes after market close and no later than the import clock. |
| feed, method | 仅支持同口径原始数据。Only matching `alpaca-opra-sip` and `call30-v1` evidence is accepted. Imported labels are not independently authenticated. |

The importer recomputes IV from the midpoint. Malformed groups reject the file transaction. Duplicate evidence is a no-op. If a later observation conflicts with a previously accepted session, the database retains both records for investigation and excludes that session. There is no automatic conflict override. Keep the original archives.

## Membership and coverage

The default [public constituent list](https://github.com/datasets/s-and-p-500-companies) is cached by completed session and digest. The list reflects membership at retrieval, not historical membership. Explicit symbols replace it. The denominator counts distinct normalized securities, preserving share classes. Both headline metrics independently require 80% coverage. Breadth compares the current split-adjusted close against the mean of 50 consecutive completed sessions. Each same-day IV rank uses the last 252 valid observations including the current day, requires at least 90, and treats a range of 0.000001 or less as a 50% rank. The pool reports the median across qualifying securities. The longest available series sets `max_days`.

Set `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` for SIP bars, corporate actions and OPRA quotes. Without keys the collector attempts only Yahoo public price history for breadth. Set `RADAR_EQUITY_INTERVAL_SECONDS` for per-symbol pacing (default 0.35 seconds). Re-running resumes completed securities. Authorization errors and throttling stop the pass. The latest OPRA snapshot cannot guarantee a usable near-close quote or reconstruct previous sessions. A call expiring exactly in 30 days is preferred, otherwise the two closest eligible expiries spanning 30 days in the 21–45 day window must be synchronized within 60 seconds. Interpolate total variance. The estimate is not an official settlement. Collect the day's default constituent list before using imports or pass explicit symbols. Offline imports never retrieve membership.


## 公开日线交叉校验 / Public close verification

未配置 Alpaca 时，广度使用 Yahoo Finance 日线。SPY HV20 也沿用这条日线路径。完整主源直接使用。若只缺最后一个收盘价，采集器检查 Yahoo 单日接口的行情时间是否属于紧邻的下一个交易日，并用其前收盘价作为候选。随后要求 StockAnalysis 的历史收盘价字段 c 与整个 21 日或 50 日窗口逐日相符，允许半美分的舍入差。只在比对时消除以单精度存储的整美分价格的表示误差。保留原始价格参与计算，不使用盘中价、远期数据或调整后字段 a。中间缺日、重复日期、价格冲突、提前返回的未来报价都会导致该样本不合格。

StockAnalysis 的公开网页接口可能限流，也可能不返回证券代码。此时通过请求路径、Yahoo 证券代码和逐日价格重叠校验确认匹配。不能据此保证供应商永远采用相同拆股口径。主源整段缺失时不公布。下一交易日开盘前可能无法补齐，常驻采集器会在开盘后为未完成的公开广度补查一次。遇到 429 且重试耗尽、拒绝授权或连续三只证券出现传输故障时停止本轮，已保存的有效样本保留。网络故障或限流后常驻采集器等待至少一小时再试。单次运行可再次执行 collect --once 续采。行情读接口不会发起采集。股票池样本覆盖达到 80% 的规则未改变。

The shared daily reader uses complete Yahoo windows directly. For a single missing terminal close it checks the next trading session's dated Yahoo previous close against the entire StockAnalysis close window (field c, excluding dividends from adjustments). Only the comparison normalizes exact binary32 representations of cent prices. Reject discrepancies above half a cent, missing interior sessions, duplicate dates or future proof. The optional secondary may omit the symbol, so the URL path and full overlap are essential. This public endpoint can change or throttle requests. No independent audit of its corporate action methodology was performed. Neither feed supplies OPRA evidence.

A running collector rechecks incomplete public breadth once after the next market open. It checkpoints valid symbols, stops after three consecutive transport failures or exhausted throttling retries and resumes missing symbols on a later pass. Rate limits and transport outages have an hourly backoff in loop mode. FRED uses the standard urllib agent on its own host. Request limits and authentication remain unchanged.

### ATM quality / 平值样本质量

The original CSV method field remains call30-v1. The internal series is now alpaca-opra-sip:call30-v1:atm-v2. Before choosing the nearest strike per expiry, require positive uncrossed quotes, |strike − spot| / spot ≤ 5% and (ask − bid) / midpoint ≤ 20%. Both tenor legs must qualify. Legacy samples remain separate.

CSV 原始方法字段仍为 call30-v1。每个到期日先剔除非正、买价高于卖价、行权价偏离现价超过 5% 或价差超过中价 20% 的报价，再选择合格的近平值合约。插值两端均须合格。历史旧序列保留并隔离。
