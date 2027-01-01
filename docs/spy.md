# SPY 净伽马敞口 / SPY GEX

[中文启动说明](../README.zh-CN.md) · [English setup](../README.md)

## 数据要求

自动模式使用 [Alpaca 合约清单](https://docs.alpaca.markets/us/reference/get-options-contracts)、[OPRA 期权链](https://docs.alpaca.markets/us/reference/optionchain) 和 [SIP 标的报价](https://docs.alpaca.markets/us/reference/stocklatestquotes-1)。在采集进程中设置 APCA_API_KEY_ID 和 APCA_API_SECRET_KEY，按凭据所属环境设置 RADAR_ALPACA_ENV（默认 paper，另可选 live）。只读行情与合约清单。配置密钥并不代表拥有对应行情权限。

没有凭据或受信任的快照文件时，使用恢复的 Nasdaq 免费路径并标为延迟估算。Nasdaq 无法确认独立合约清单、报价时间与持仓日期，详见下文。盘中以同步的 SIP 买卖中价为现价，和原扫描器使用另一时点现价的结果可能不同。要求前一交易日持仓量，期权和标的报价须在正常交易时段、距采集不超过 15 分钟，非零持仓合约报价与标的最多相差 5 分钟。任一必要报价过期、持仓数据不全或分页失败都会导致整条链不可用。此严格规则可能使实际可用时段很短，尚未用真实 OPRA 权限验证。读接口对超过 45 分钟的 GEX 标记过期。

模型沿用原 Black-76 方法，假设做市商多看涨、空看跌。以标的变动 1% 对应的美元敞口计，B 表示十亿美元。按到期日推断远期价格，存在回退时标记。只有找到有效的负转正交点才显示零伽马价。见 [原项目对照样本](source-baseline.md)。

## Snapshot file / 本地快照

Set RADAR_SPY_FILE to the absolute path of a trusted JSON export and run the collector. The file takes precedence over credentials for SPY only. Treasury data is still required. The daily Treasury curve has no verified intraday publication timestamp, so SPY valuations use a curve dated before the valuation date. The file must be at most 32 MiB. The example below illustrates the fields only. It is intentionally too small to pass coverage. **Use a separately obtained inventory**, never reconstruct it from the quote rows.

设置 RADAR_SPY_FILE 指向本地可信 JSON 文件，再执行采集。仅覆盖 SPY 链，仍需有效利率。日终国债曲线只有日期，SPY 估值统一使用早于估值日的曲线。当前曲线同日或更晚时，采集器查找更早的历史曲线。快照采集失败会在下一次常规采集时重试。下例只展示字段，缺少完整到期日覆盖，不能作为有效样本。contracts 必须来自独立清单，不能由行情行反推。

```json
{
  "timestamp": "2026-10-09T15:45:00-04:00",
  "open_interest_date": "2026-10-08",
  "contracts": ["SPY261012C00600000", "SPY261012P00600000"],
  "data": {
    "current_price": 600,
    "options": [
      {"option": "SPY261012C00600000", "bid": 4.25, "ask": 4.30, "open_interest": 110},
      {"option": "SPY261012P00600000", "bid": 4.15, "ask": 4.20, "open_interest": 100}
    ]
  }
}
```

Use an offset-aware observation time. Only set RADAR_SPY_TIMEZONE for a provider with a documented timezone when the export omits it. Both arrays must have exactly the same unique OCC symbols, including zero-OI contracts. Include the full 0–45.05 DTE window, standard 100-share SPY contracts only, dated OI from the preceding exchange session, positive spot and usable two-sided quotes across expiries. The reader checks structural consistency, not authenticity. A partial or fabricated listing is not a valid input.

## Live collection limits

The collector uses the same Alpaca credentials as equity sampling. RADAR_ALPACA_ENV selects the read-only paper or live contract listing host. SIP and OPRA entitlements are required. It rejects missing or unsynchronized quotes on contracts with nonzero OI, conflicting inventories, pagination errors, invalid rates and incomplete expiry coverage. All required quotes must be within the regular trading session, no more than 15 minutes old, and within 5 minutes of SPY. This may substantially limit availability. Live entitlement and coverage remain unverified. No public-chain fallback is trusted. The API marks GEX older than 45 minutes stale. The sign is an assumed dealer position, not measured inventory.


## Nasdaq 免费路径 / Public Nasdaq path

默认 auto 先使用本地 RADAR_SPY_FILE，其次使用已配置的 Alpaca 凭据，无凭据时请求 Nasdaq。RADAR_SPY_SOURCE=nasdaq 可强制免费来源，opra 则要求凭据。配置错误不会静默切换。已配置 OPRA 的权限或网络失败仍按错误显示，防止隐藏订阅问题。

Nasdaq 请求 SPY ETF 的 0–45.05 天双侧链，明确 money=all、type=all、callput=callput 和 composite。limit=0 返回数量须与 totalRecord 一致，包含分组标题行。对合约代码、行权价和重复记录作校验。此数量检查仅证明响应自洽，无法独立证明市场全链完整。

持仓量 -- 保持未知。报价仍可参加看涨看跌配对求解，但未知 OI 不产生敞口。每个有已知正 OI 的返回到期日须有成功求解的双侧合约。整期 OI 全未知时单列 oi_empty_expiries，不能当作真实零。没有最低百分比的新门槛，页面展示已知 OI 侧数/返回侧数和实际纳入数。缺失持仓与未解出的合约可能改变总 GEX 的正负和零伽马交点。零伽马找不到交点时保持不可用。

公开估算 observed_at=null，fetched_at 仅指下载结束时间。休市时用来源交易日的常规收盘时刻固定估值和到期范围。盘中仅有日期时使用开盘时刻作为模型约定，有标的时钟时仍用抓取时刻。来源期权报价时间与 OI 日期仍未知。API 的 quality=estimated，来源为 Nasdaq public delayed。盘中信号受 45 分钟窗口限制，参考估算按下文的交易日规则展示。未知报价不能用 Last、盘中现价或取数时间伪造。原 Black-76、美元每变动 1% 及做市商持仓假设继续适用，仍需有效利率曲线。

Auto selects an explicit file, then configured OPRA, then Nasdaq without credentials. Set RADAR_SPY_SOURCE=nasdaq to force the public source. Invalid source names reject. Nasdaq sends an unfiltered two-sided request and checks the raw row count, including headings. This does not prove independent inventory completeness. Unknown OI remains None and contributes no exposure. Its quotes remain available for parity and IV. Each expiration with known positive OI must retain solved calls and puts, and entirely unknown expirations are disclosed separately.

Public results expose quality=estimated, observed_at=null and fetched_at separately. Outside trading hours, the source session close anchors valuation and expiry selection. During regular hours, date-only estimates use the session open as a model convention and estimates with an underlying clock use the retrieval time. A 45-minute fetch freshness window does not establish quote freshness. Both sign and flip represent the known, solved subset. Missing contracts may alter either. The page shows known/returned OI sides and included contracts. OPRA/file checks and the model are retained.

## 如何解读零伽马价 / Reading a gamma flip

主数字取现价上下 20% 内找到的、最靠近现价的**负转正**交点。方向按 SPY 价格从低到高定义。详情分别列出负转正和正转负。只找到反向交点时，主数字留空。搜索计算量达到上限时，页面提示搜索未完成，此时不能推断范围内没有交点。

到期时间按纽约市场常规收盘时刻计算，提前收市日随日历调整。只剩五分钟时使用 300 秒，收盘起排除该到期日。这里采用现货常规时段作为统一估值边界，未覆盖个别期权交易所的延长时段。没有到期时间且剩余天数为零的记录不再假设还有一小时。

模型固定每个行权价的隐含波动率、期限和远期价格与现价之比。搜索在行权价附近加密采样，要求交点两侧有相反符号并检查求根误差。浮点下溢产生的零不能单独证明转向。有限采样仍可能遗漏特别狭窄的交点。页面四舍五入到美分，不代表行情具备美分级精度。

The primary level is the nearest detected negative-to-positive crossing within ±20% of spot, ordered by increasing SPY price. The detail view identifies both directions. An exclusively downward crossing leaves the primary price blank. A search that reaches its budget is incomplete. Neither case establishes that the curve has no roots.

The model uses seconds to the regular cash close, including shortened sessions. This is a valuation convention, independent of possible extended trading hours for particular contracts. Expired options and undated zero-day records with no positive remaining duration are excluded. Each strike's IV, remaining time and forward-to-spot ratio stay fixed during the search. Adaptive sampling, opposite-sign checks and numerical refinement reduce missed or spurious levels. Finite sampling may still miss very narrow crossings. Cent rounding is for display only.

## 平值覆盖与时间 / Near-spot coverage and time

逐到期日检查现价上下 1% 的行权价。区间内没有报价行时，检查最近的已列行权价。合约侧按看涨和看跌分别计数。已知持仓包含明确的零持仓。可用合约侧还要有本侧有效的双边报价，持仓大于零时须能解出波动率。缺少平值数据或整期持仓未知时保留诊断数字，并取消可靠方向提示。这些计数无法发现提供商完全未列出的行权价，也不能换算成已覆盖的资金比例。

Nasdaq 的标的成交日期仅用于核对交易日，不能作为期权报价时间或持仓日期。只有同一纽约常规交易时段内的下载才可能通过盘中时效检查。只有日期的估算在标的日期对应当前交易时段时显示「参考估算」。休市期间沿用最近一个交易日，直到下一个交易日开盘。收盘前或收盘时有具体标的时间的最近交易日估算，休市期间也可作为参考。日期缺失、冲突、落后于适用交易日，或采集失败时仍可能显示过期。重复下载不会推进来源日期。

The near-spot check counts call and put sides separately per expiry within ±1% of spot, using the nearest listed strike if the band is empty. Known OI includes explicit zeros. Usable sides also require valid own-side bid and ask quotes and a solved IV for positive OI. Missing near-spot inputs or a whole expiry without OI suppress the directional signal. Counts cannot establish coverage of dollar exposure or detect a listing absent from the response.

The date of the Nasdaq underlying trade is a session hint only. Quote time and OI date remain unknown. The regular New York session and the 45-minute collection window constrain the intraday model signal. A date-only estimate for the active session displays as a reference. Between sessions, an estimate dated to the latest completed session may serve as a reference until the next regular open, including through holidays. This includes estimates with a regular-session underlying timestamp. Missing, conflicting or older dates and collection failures can still leave a stale reading. Repeated downloads do not advance the source date.

如果最近的行权价落在区间外，或区间内行权价缺少看涨或看跌一侧，即使已返回的合约全部有持仓量，也会提示覆盖有限。API 在 `atm_by_expiry` 中用 `nearest_outside_band` 和 `atm_missing_sides` 分别说明这两种情况。没有向分母添加虚构合约。

A nearest strike outside the band or an absent counterpart at a checked strike limits coverage even if all returned sides have known OI. See `nearest_outside_band` and `atm_missing_sides` under `atm_by_expiry`. Counts always refer to returned sides.

数值检查采用最多 4,096 个采样位置。局部总敞口须高于搜索区间内最大单组峰值的 10⁻¹²，净值绝对值须高于局部总敞口的 10⁻¹² 才用于判断符号。求根后的净值绝对值与局部总敞口之比不得超过 10⁻⁹。这里的敞口已消去各合约共同的正比例因子。这些是数值稳定性条件，无法衡量市场流动性。

The search uses up to 4,096 distinct samples. After removing common positive scaling, local gross support must exceed 10⁻¹² of the strongest grouped peak in range. Absolute net must exceed 10⁻¹² of local gross to establish sign. A validated root has an absolute net-to-gross residual at most 10⁻⁹. These are numerical safeguards, independent of market liquidity.

公开链没有已核实的期权时间戳。仅当同日盘中采集有效且平值检查完整时，页面才单列模型估算方向（`model_regime`）。常规方向字段 `regime` 保持不可用。兼容接口不提供此类估算的可操作方向或零伽马价。主界面保留带来源和状态的诊断数字。

Without verified option timestamps, an otherwise eligible intraday estimate may expose a separate `model_regime` when near-spot checks pass. The ordinary `regime` remains unavailable. The legacy projection withholds the estimated regime and flip. The main view retains numeric diagnostics with source and status.

盘中标的成交时间若带有明确的 AM/PM 和 ET，按纽约本地时间解析为 `underlying_timestamp`。盘中方向要求标的时钟和采集时钟都在同一常规交易时段内且距读取不超过 45 分钟。仅有日期时不补造时分。标的时间不能证明期权报价时间或持仓日期。

An explicit AM/PM ET timestamp on the underlying trade is interpreted in America/New_York and exposed as `underlying_timestamp`. The intraday model signal requires the underlying and retrieval clocks to be within 45 minutes at read time and in the same regular session. A date-only label stays date-only. Neither establishes an option quote timestamp or an OI date.

## 分期限与持仓假设 / Expiry and positioning

点击 SPY 净伽马敞口查看明细。按估值时刻的纽约自然日计算距到期日的天数，分为当日、1–7 日、8–45 日。剔除当日一行汇总后两组，不参与重复加总。仅统计原模型已有持仓且成功求解的合约侧。无纳入合约用横线表示，有合约且净值抵消显示零。分组独立舍入，尾数可能略有差异。

四种情景固定同一组报价、波动率、期限和持仓量，只改变假设的做市商持仓方向。以看涨和看跌的绝对敞口分别为 C 和 P，基准为 C−P，反向为 P−C，双多为 C+P，双空为 −(C+P)。这些是敏感性对照，不能推断真实仓位。分组继承整体估算、覆盖不足及过期状态，不能证明各期限的完整性。

Open the SPY GEX detail to compare expiry contributions. Calendar days are counted from the valuation date in New York. The 0, 1–7 and 8–45 day groups are disjoint. The row excluding same-day expiry combines the last two groups. Only included sides contribute. A dash indicates no included side, while a balanced book can produce zero. Independent rounding can affect the last digit.

The optional API field `metrics.gex.analysis` includes `buckets` (same_day, days_1_7, days_8_45, excluding_same_day) with `value` and `included`, and `scenarios` (base, reverse, long_both, short_both). Values use billions of USD of local delta sensitivity per 1% move. The four scenarios change only assumed dealer signs, keeping the same included calls and puts. They inherit all timing, coverage and model limitations. Older publications without this field show no breakdown until the next successful collection.
