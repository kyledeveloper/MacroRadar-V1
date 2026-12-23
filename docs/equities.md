# 股票池采集与历史导入 / Equity collection and historical imports

## 股票池与采集

默认股票池来自 [S&P 500 成分证券公开列表](https://github.com/datasets/s-and-p-500-companies)。采集器为每个已完成交易日保存第一次成功读取的名单、读取时间和名单摘要。它是采集日看到的名单，不代表过去某一交易日的真实成员构成。自定义名单替换整个股票池。代码统一为大写，BRK-B 与 BRK.B 合并，BRK.A 单独计入。覆盖率使用实际独立证券数量。

把 `APCA_API_KEY_ID` 和 `APCA_API_SECRET_KEY` 放在采集进程的环境变量中，所需数据包括 [Alpaca SIP 日线](https://docs.alpaca.markets/us/reference/stockbars)、[公司行动](https://docs.alpaca.markets/us/reference/corporateactions-1) 和 [OPRA 期权链](https://docs.alpaca.markets/us/reference/optionchain)。没有密钥时只尝试从 Yahoo 公开日线计算广度，不写入 IV 样本。遇到拒绝授权或限流时停止本轮请求。可通过 `RADAR_EQUITY_INTERVAL_SECONDS` 设置逐证券等待时间，默认 0.35 秒。每次重新采集跳过当日已存的证券，缺失记录可通过再次采集补齐。

- **50 日广度**使用截至目标日连续 50 个交易日的拆股调整收盘价，统计最新价严格高于其 50 日均线的比例。使用有效证券数作分母。
- **30 天 IV Rank** 在收盘 15 分钟后查询最新报价，使用收盘前 5 分钟内的有效看涨报价、同日未调整标的收盘价、期限利率和过去一年的现金分红收益率。采用原项目的美式看涨求解器及总方差插值。精确到期优先，否则要求 21–45 天范围内存在分居 30 天两侧的有效到期日，两个报价相差不超过 60 秒。提前收市按实际收市时间计算。这是盘末报价估计，非官方结算价。报价错过窗口、无合适到期日、缺失利率等均不计入，最新快照无法回填过去交易日。
- 每只证券采用包含当日的最近 252 个有效样本，至少需要 90 个，极差不超过 0.000001 时排名为 50%。先计算各自排名，再对同一交易日取中位数。IV Rank 和广度分别达到 80% 覆盖率才发布。进度中的 `max_days` 指样本最多的单只证券的有效日数，不能代表所有证券已准备完毕。
- 只从可信归档导入下列格式。日期、价格及时间一致性校验无法证明文件的真实来源。导入前先采集本交易日的默认名单，或者在导入时指定自定义名单。离线导入不会联网补充默认名单。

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

