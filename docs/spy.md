# SPY 净伽马敞口 / SPY GEX

[中文启动说明](../README.zh-CN.md) · [English setup](../README.md)

## 数据要求

自动模式使用 [Alpaca 合约清单](https://docs.alpaca.markets/us/reference/get-options-contracts)、[OPRA 期权链](https://docs.alpaca.markets/us/reference/optionchain) 和 [SIP 标的报价](https://docs.alpaca.markets/us/reference/stocklatestquotes-1)。在采集进程中设置 APCA_API_KEY_ID 和 APCA_API_SECRET_KEY，按凭据所属环境设置 RADAR_ALPACA_ENV（默认 paper，另可选 live）。只读行情与合约清单。配置密钥并不代表拥有对应行情权限。

没有凭据或受信任的快照文件时，GEX 和零伽马价显示不可用。原公开链无法确认独立合约清单与持仓日期。盘中以同步的 SIP 买卖中价为现价，和原扫描器使用另一时点现价的结果可能不同。要求前一交易日持仓量，期权和标的报价须在正常交易时段、距采集不超过 15 分钟，非零持仓合约报价与标的最多相差 5 分钟。任一必要报价过期、持仓数据不全或分页失败都会导致整条链不可用。此严格规则可能使实际可用时段很短，尚未用真实 OPRA 权限验证。读接口对超过 45 分钟的 GEX 标记过期。

模型沿用原 Black-76 方法，假设做市商多看涨、空看跌。以标的变动 1% 对应的美元敞口计，B 表示十亿美元。按到期日推断远期价格，存在回退时标记。只有找到有效的负转正交点才显示零伽马价。见 [原项目对照样本](source-baseline.md)。

## Snapshot file / 本地快照

Set RADAR_SPY_FILE to the absolute path of a trusted JSON export and run the collector. The file takes precedence over credentials for SPY only. Treasury data is still required. The file must be at most 32 MiB. The example below illustrates the fields only. It is intentionally too small to pass coverage. **Use a separately obtained inventory**, never reconstruct it from the quote rows.

设置 RADAR_SPY_FILE 指向本地可信 JSON 文件，再执行采集。仅覆盖 SPY 链，仍需有效利率。下例只展示字段，缺少完整到期日覆盖，不能作为有效样本。contracts 必须来自独立清单，不能由行情行反推。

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

