English · [简体中文](README.zh-CN.md)

# MacroRadar-V1

A standalone React market dashboard, read-only Python API and background collector. Open any indicator for its definition, units, source, observation time and quality. The interface supports Chinese, English, Japanese, Korean and Spanish. No scanner process, account or sibling checkout is required.

## Preview

Start in the repository root on macOS or Linux with Python 3.12, the system timezone database and Node.js (tested on 24.19.0). Python uses only the standard library. The release ZIP includes frontend/dist, so you can go directly to backend and run the last line.

```sh
cd frontend
npm ci
npm run build
cd ../backend
python3.12 -m radar serve --mode demo --static ../frontend/dist --port 8765
```

Open the [demo](http://127.0.0.1:8765/). This mode uses fixed examples with SPY values from a regression replay. It leaves collected data untouched. Press Ctrl+C to stop.

## Run the collector and live dashboard

Use two terminals starting at the project root. Start the API with static hosting in the first one.

```sh
cd backend
python3.12 -m radar serve --static ../frontend/dist --port 8766
```

In the second terminal, set any provider environment variables, then run the collector.

```sh
cd backend
python3.12 -m radar collect
```

Open the [local dashboard](http://127.0.0.1:8766/). During the session the collector checks for due feeds 900 seconds after the previous pass by default. The page reads the last published snapshot once per minute and on manual refresh.

In Eastern time, the first checks after the cash close are at 15 minutes for the equity pool, 20 for HV20, 30 for the Nasdaq SPY reference, 45 for Cboe closes and MOVE, and 90 for P/C. Treasury and TIPS start at 18:00. These feeds can retry through 21:00 and from 08:00 to 12:00 the next trading day. FRED HY OAS uses the next trading day's 10:45–15:30 window. Missing daily macro values are retried at least an hour apart. The first-check buffers for public endpoints allow for publication delays. The collector caches Cboe closes and updates VRP when the VIX and SPY close data match by session.

When Alpaca OPRA/SIP is configured, the SPY research sample has a separate 15:30 collection time on normal trading days, with retries every three minutes before 15:45.

| Command from backend | Purpose |
| --- | --- |
| `python3.12 -m radar collect --once` | Run a full pass, including the pool. Use this to retry gaps or apply a changed universe |
| `python3.12 -m radar collect --once --macro-only` | Refresh macro and SPY without the pool |
| `RADAR_SYMBOLS=AAPL,MSFT,BRK.B python3.12 -m radar collect --once` | Replace the default S&P 500 list |
| `python3.12 -m radar backfill --days 30` | Backfill 30 calendar days ending on the last completed NYSE session |
| `python3.12 -m radar import /path/to/history.csv` | Stop the loop first, then import dated raw observations |
| `python3.12 -m radar serve --mode offline --static ../frontend/dist` | Read existing snapshots on port 8765 by default |

Each metric detail shows the dashboard’s reference bands or the context to use for comparison, plus any stored EOD history within 30, 90 or 365 calendar days. The SQLite table `metric_eod` uses one row per metric and New York session; missing sessions stay blank. SPY GEX and gamma flip EOD history mainly comes from labeled Nasdaq close estimates. Strict OPRA observations qualify only with complete quote evidence valued at the exact session close. Ordinary intraday snapshots do not become EOD rows, so strict OPRA history can be empty. Breadth and IV Rank backfill require dated constituent records and enough underlying evidence.

### V2 macro indicators

The dashboard adds 23 macro indicators while keeping the original 17 market-structure metrics and SPY GEX research unchanged:

- **P0**: `be10`, `be5y5y`, `igoas`, `nfci`, `dxy`, `wti`, `gold`, `copper`.
- **P1**: `sahm`, `unrate`, `claims`, `ffr`, `fedbal`, `rrp`, `nfp`.
- **P2**: `cpi`, `corecpi`, `pce`, `corepce`, `ip`, `sent`, `cape`, `erp`.

FRED supplies the macro series. Yahoo Finance supplies DX-Y.NYB, CL=F, GC=F and HG=F. The Shiller mirror provides the previous completed month’s CAPE. The `erp` field is the CAPE earnings yield less the last available prior-day 10-year nominal Treasury yield, in percentage points. GDPNow and ISM remain out of scope. See [V2 verification and source checks](docs/macro-v2-verification.md).

The collector uses the versioned New York release calendar in `backend/radar/macro/release_calendar.json`. From 08:00 to 20:00 ET, it checks for the expected monthly period after the scheduled release and retries an unavailable result at most once per hour. FRED UMCSENT uses the previous reference month because its data are published with a one-month delay. The final scheduled release remains usable through `valid_through` even when the next date is unknown. The economic calendar shows the latest actual and any known next release.

The continuous collector checks the BLS employment and CPI schedules, BEA Personal Income and Outlays, and the Federal Reserve G.17 industrial production schedule in the background once per New York day after 06:00 ET. If BLS direct access fails, the collector validates a public text rendering of the official release table. Validated schedule changes take effect automatically. Calendar commits recheck live releases, and collection rechecks the active schedule before publishing. Explicit cancellations and BLS omissions bracketed by verified adjacent months can remove a scheduled date. The calendar retains cancelled reference periods. A direct publisher response can reinstate a period. A failed source keeps its previous schedule. Deploying a new bundled calendar applies its dates and rules and retains compatible synchronized extensions. Consumer sentiment, CAPE, and the weekly series use the bundled dates or rules.

Run `python3.12 -m radar sync-calendar` from `backend` to check immediately. The data directory contains `release-calendar.sqlite3`. Its `calendar_versions` and `calendar_sync_runs` tables store full versions and validation outcomes, including source URLs, SHA-256 response hashes, and errors.

Weekly and monthly charts use the publication date, including non-trading days. Monthly history stores one observation per reference period and uses the active calendar to select publication dates. Use `python3.12 -m radar backfill --days 365 --v2-only` for the 23 V2 series. Backfilled releases are labeled as revised-vintage data and preserve existing live records. Legacy weekly rows dated to the reference period are excluded from history reads. The snapshot API remains schema v2.

## Data requirements

- **SPY** displays net GEX, regime and zero gamma. Without credentials Nasdaq supplies an explicitly estimated public result with coverage and retrieval time. Configured Alpaca uses contract inventory with prior-session open interest, OPRA and SIP. Provide `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` and the corresponding `RADAR_ALPACA_ENV` to the collector only. A trusted export with independent inventory can be supplied through `RADAR_SPY_FILE`. See [SPY requirements and file format](docs/spy.md).
- **Pool** defaults to S&P 500 securities. Automatic IV uses entitled OPRA, SIP and corporate action data. Each security needs at least 90 of up to 252 valid sessions including the latest session, using estimated 30-day ATM call IV in the last five minutes of trading. Median IV Rank and 50-day breadth independently require 80% coverage. Progress displays eligible counts and the longest individual history. Without credentials, public daily prices are still attempted for breadth. See [import format and methodology](docs/equities.md).
- **Public indicators** use US Treasury, Cboe, FRED, Yahoo Finance and the Shiller PE10 monthly mirror. V2 release dates come from BLS, BEA, the Federal Reserve and the University of Michigan schedules. [StockAnalysis verifies missing terminal closes](docs/equities.md). Connectivity, entitlements, timestamps and coverage can limit availability. Live mode never fills gaps with demo values.
- **Storage** defaults to backend/var. Set the same absolute `RADAR_DATA` for all processes if using another directory. Imports and collection share a single writer lock. Keep backups of local history and raw evidence. Export variables explicitly. Python does not load the [example configuration](.env.example) automatically.

## Development and tests

Omit `--static` for API-only operation. Run `npm run dev` in frontend to proxy /api to port 8765. For separate origins set `VITE_API_BASE` before the frontend build and `RADAR_ALLOWED_ORIGIN` on the server. The unauthenticated API binds to loopback by default. GET /health checks the service and GET /api/v1/macro returns schema v2.

```sh
cd backend
python3.12 -m unittest discover -s tests
cd ../frontend
npm test
npm run build
```

[Implementation plan](implementation_plan.md) · [Source parity](docs/source-baseline.md) · [Verification and reviews](docs/verification.md)

### Collector status and freshness

The page polls every minute. Running and waiting reflect a local process lock. A one-shot job shows stopped after exit. Last completion records a finished pass, even if some feeds failed. Check individual observation times and quality flags. A pass over 30 minutes or a wait over one minute past schedule triggers a warning. Historical imports leave completion time unchanged.

Only a negative 10Y minus 2Y spread is inverted. VIX and VIX3M intraday observations must be from today's regular session, at most 30 minutes old and within five minutes of each other. Matching daily closes from the latest completed session are also eligible. The new IV Rank series requires strikes within 5% of spot and spreads within 20% of midpoint. Prior rows remain stored. Reimport raw quotes or accumulate new samples. See [verification](docs/audit-verification.md).

V2 daily series follow the completed-session rules. Release readings become stale at the next scheduled release if the source has not supplied the expected period. Changing the calendar version invalidates readings created under the previous version. Weekly calendars apply the publishers’ standard holiday rules. CAPE uses a scheduled monthly mirror check, so its date represents the check schedule.

### SPY GEX research

Open SPY net gamma exposure for expiry buckets, the ex-0DTE reading, four positioning scenarios and prospective research. Run the collector to build history. Public Nasdaq estimates are ineligible for strict pairing. For American comparison set `RADAR_SPY_DIVIDENDS` in the collector environment to a verified local cash dividend calendar. See [calendar format, limits and verification](docs/p2-verification.md).

## Operational checks

Use `GET /health` for HTTP liveness, `GET /health/collector` for the live worker lock and overdue checks, and `GET /health/data` for per-series deadlines, verification holds, history gaps and backup checks. The latter two return JSON with HTTP 503 when degraded. The dashboard keeps the last live readings marked stale while disconnected.

From backend, run `python3.12 -m radar audit` for a read-only 30-day gap report or `python3.12 -m radar verify-backup` to restore the latest local backup in a temporary directory and exercise the API. Continuous collection with `--recover-history` checks backups automatically. Set `RADAR_BACKUP_DIR` to an existing private mounted directory to mirror verified copies. External retention is managed separately. Changes to data alerts are logged locally in `alerts.json`. Optional macOS notifications use `RADAR_LOCAL_ALERTS=1`.

Daily checks compare exact-date FRED DGS10, DGS2 and VIXCLS readings with Treasury and Cboe data when available. A secondary yield never supplies a pricing curve. Cross-source conflicts and unusual moves are held for review. Inspect `quality_events` and `quality_holds` in SQLite for evidence and blocked dates. See the [detailed operating notes](README.zh-CN.md#可靠性检查与恢复) for thresholds and limitations.
