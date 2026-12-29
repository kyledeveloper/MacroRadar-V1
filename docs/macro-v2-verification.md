# MacroRadar V2 verification

This record covers the V2 macro expansion described in `MacroRadar-V2-落地方案.md`. The original 17 market-structure indicators, yield curve, SPY GEX research and schema-v2 legacy fields are kept.

## Calendar 2027.2 and history follow-up

The implementation now maps FRED UMCSENT to the preceding reference month, matching its documented one-month delay. Monthly collection still uses the scheduled release time, validates the expected source period, and retries at most hourly from 08:00 to 20:00 ET. The final calendar entry remains usable through `valid_through`, with an empty next release when its date is unknown. CAPE uses the previous completed month from the mirror. The CAPE yield spread uses the previous available Treasury close.

Weekly history uses the publication date and applies publisher-specific holiday rules. Legacy weekly rows recorded under the reference-date convention are hidden from history reads. Weekly and monthly backfills are marked `revised` and preserve live rows. A revised series is suitable for viewing historical trends. Point-in-time research requires vintage data from the release date.

The record below describes the original V2 delivery before these changes.

## Scope delivered

- **P0 (8)**: `be10`, `be5y5y`, `igoas`, `nfci`, `dxy`, `wti`, `gold`, `copper`.
- **P1 (7)**: `sahm`, `unrate`, `claims`, `ffr`, `fedbal`, `rrp`, `nfp`.
- **P2 (8)**: `cpi`, `corecpi`, `pce`, `corepce`, `ip`, `sent`, `cape`, `erp`.
- **Deferred by design**: `gdpnow` (XLSX would add a non-stdlib dependency) and `ism` (FRED `NAPM` was removed and is not used).

The API stays at `schema_version = 2`. All V2 additions are new metric keys plus optional reading fields (`next_release_at`, `reference_period`, `calendar_version`). Existing V1 fields and legacy tiers are unchanged; an older client ignores the additions.

## Series and unit checks (2026-12-28/29)

The FRED CSV endpoint was queried with `https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}`. The 2026-12-28/29 snapshot was:

| key | source | latest source date | raw value | published value |
| --- | --- | --- | --- | --- |
| `be10` | FRED `T10YIE` | 2026-12-28 | 2.17 | 2.17% |
| `be5y5y` | FRED `T5YIFR` | 2026-12-28 | 2.17 | 2.17% |
| `igoas` | FRED `BAMLC0A0CM` | 2026-12-24 | 0.96 (percent) | 96.0 bp |
| `nfci` | FRED `NFCI` | 2026-12-18 | -0.438 | -0.438 |
| `sahm` | FRED `SAHMREALTIME` | 2026-11-01 | -0.03 | -0.03 pp |
| `unrate` | FRED `UNRATE` | 2026-11-01 | 4.0 | 4.0% |
| `claims` | FRED `ICSA` | 2026-12-19 | 181000 persons | 181.0 thousand |
| `ffr` | FRED `DFF` | 2026-12-25 | 4.14 | 4.14% |
| `fedbal` | FRED `WALCL` | 2026-12-23 | 6758063 million | 6.758 trillion |
| `rrp` | FRED `RRPONTSYD` | 2026-12-28 | 0.850 billion | 0.85 billion |
| `nfp` | FRED `PAYEMS` | 2026-11-01 | 159209 thousand | 159209 thousand |
| `cpi` | FRED `CPIAUCSL` | 2026-11-01 | level | 3.73% YoY |
| `corecpi` | FRED `CPILFESL` | 2026-11-01 | level | 2.93% YoY |
| `pce` | FRED `PCEPI` | 2026-11-01 | level | 3.75% YoY |
| `corepce` | FRED `PCEPILFE` | 2026-11-01 | level | 3.41% YoY |
| `ip` | FRED `INDPRO` | 2026-11-01 | level | 1.84% YoY |
| `sent` | FRED `UMCSENT` | 2026-11-01 | 51.5 | latest published period |

Cross-asset values from Yahoo Finance on the same date: `DX-Y.NYB` 106.4, `CL=F` 79.89, `GC=F` 3603.1, `HG=F` 5.395. `dxy` also reports 50-day momentum; `wti`/`gold`/`copper` report direction.

`DGS10` at 2026-12-24 was 5.04, matching the live Treasury 10Y value returned by the existing `markets.rates()` path. `erp` used the latest released CAPE (2026-12-01 period, 38.33) and DGS10 at the release date.

### Source deviations

- **CAPE**: FRED `MULTPL/SP500_PE_RATIO_MONTH` returned HTTP 404; FRED `SP500_PE_RATIO_MONTH` returned the S&P 500 price series (header `SP500`), not PE10; `multpl.com` was not reachable from the development host. V2 therefore reads the monthly PE10 column from the reviewed [`datasets/s-and-p-500`](https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv) mirror of Shiller's workbook. The calendar assumes the current-month PE10 row is available on the 1st at 12:00 ET; if it is missing, the metric is `release_not_published` rather than stale-reused.
- **ISM**: FRED `NAPM` is removed (authorization), so `ism` is not requested.
- **GDPNow**: Atlanta Fed publishes XLSX; it is not parsed, keeping the standard-library constraint.
- **Weekly cadence**: the calendar uses cadence rules for NFCI, claims and H.4.1 because FRED's 2027 weekly release dates were not yet published. The rule is expressed as a reference-date offset plus a New York time. Holiday weeks can move by a day; the rule is intentionally conservative and never fabricates a new release.

## Release calendar

`backend/radar/macro/release_calendar.json` is version `2027.1`, published 2026-12-28, valid through 2027-12-31. It contains monthly release tables for:

- Employment Situation (BLS): `sahm`, `unrate`, `nfp`.
- Consumer Price Index (BLS): `cpi`, `corecpi`.
- Personal Income and Outlays (BEA, machine-readable `release_dates.json`): `pce`, `corepce`.
- G.17 Industrial Production (Federal Reserve): `ip`.
- Surveys of Consumers final releases (University of Michigan): `sent`.
- Shiller CAPE monthly update: `cape`, `erp`.

Sources and retrieval URL are embedded in the JSON. The BLS schedule pages were blocked for automated requests on this host and were retrieved once through a text proxy; the BEA JSON, Federal Reserve release-date page and University of Michigan release/interview table were also used to cross-check dates and times. Times are stored as timezone-aware New York instants. The loader rejects missing versions, unknown series, duplicate/serially invalid periods, out-of-order releases, naive timestamps and missing weekly rules.

Freshness and suppression rules implemented:

- `release_reading()` marks a reading fresh while `observed <= now < next_release_at`; at or after the boundary it becomes stale with `release_overdue`.
- The collector attempts a release feed after its calendar timestamp, at most once per hour, inside 08:00–20:00 New York time.
- `_current()` revalidates the calendar on every read: a missing/invalid calendar yields `release_calendar_invalid`; an expired calendar yields `release_calendar_expired`; a different calendar version yields `release_calendar_changed`; a source newer than the calendar yields `release_calendar_outdated`; an unpublished scheduled period yields `release_not_published`.
- Missing or failed reads keep the previous value only as stale (`publish()` behavior) and never enter `metric_eod` as fresh rows.

## History semantics

- Daily V1 and V2 series: one row per NYSE session as before.
- Weekly V2 series: the source reference date is aligned forward to the first NYSE trading session (for example, Saturday claims become the following Monday, or Tuesday when Monday is a holiday).
- Monthly V2 series: one row per publication date, even when that date is not an NYSE session. `read_history()` returns calendar-day sessions for monthly metrics so those rows are visible in the chart.
- Stale, unavailable and duplicate rows do not add history; repeated imports update the same `(metric, session)` pair.

## Frontend verification

- `frontend/src/snapshot.ts` parses the 23 new keys and optional release fields.
- `health.ts` has reference bands only for directional health metrics; `dxy`, `wti`, `gold`, `copper`, `ffr`, `fedbal`, `rrp`, `nfp` intentionally have no health bands.
- `App.tsx` adds six macro groups, ticker codes, unit formatting, release countdown in the detail dialog and an economic-calendar table showing the next release and latest actual.
- All five locale packs (`zh-CN`, `en-US`, `ja-JP`, `ko-KR`, `es-ES`) contain the new titles, help, regimes, reasons, section labels, calendar labels and health context; a test asserts key-set equality and non-empty values.
- The economic calendar contains no consensus or surprise column, matching the plan.

## Tests and smoke run

- Backend: `python3.12 -m unittest discover -s tests` — 173 tests pass.
- Frontend: `npm test` — 32 tests pass; `npm run build` succeeds.
- New backend coverage includes FRED/Yahoo parsing, unit conversion, release boundary behavior, calendar validation, release scheduling, calendar-outdated suppression, demo/offline shape, `erp`, monthly/weekly history alignment, idempotent storage and V2 backfill alignment.
- Live smoke run with a temporary data directory at 2026-12-29T05:26Z produced a valid JSON snapshot and API 200. In that run `be10`, `be5y5y`, `nfci`, `dxy`, `wti`, `gold`, `copper`, `sahm`, `unrate`, `claims`, `fedbal`, `rrp`, `nfp`, `cpi`, `corecpi`, `pce`, `corepce`, `ip`, `cape` and `erp` were fresh; `igoas` and `ffr` were stale with the existing 96-hour completed-session rule (their sources had not published a post-Christmas value by that instant); `sent` was unavailable with `release_not_published` because the source snapshot still had the prior month. None were replaced with fabricated or demo values.

## Residual risks

- Update the release calendar before 2027-12-31. After its `valid_through`, release metrics are intentionally suppressed until the calendar is refreshed.
- Weekly cadence rules may shift on holiday weeks; refresh with official dates when available.
- CAPE depends on a third-party monthly mirror; the official Shiller workbook would need XLS parsing or a new dependency. The mirror's current-month row is partial and can be revised later in the month; the dashboard treats the row released for the month as the current value until the next calendar boundary.
- The P0 daily path reuses the existing 96-hour session-freshness rule, so a long holiday weekend can mark a lagging daily FRED series stale until its next source update.
- **Backfill vintage**: monthly backfill computes historical releases from today's FRED vintage (revisions may differ from the originally published actual). Because `'close'` rows win on repeated writes, a later backfill can replace an original live print for the same release date. One row per publication date is preserved, but it is not a release-time vintage archive.
- **Weekly gap detection**: weekly series use cadence rules rather than an explicit list, so a holiday-shifted release can make freshness end early or persist briefly. There is no monthly-style "source has a newer period than the calendar" check for weekly series.
- GDPNow and ISM remain intentionally out of scope until a free, dependency-compatible source is selected.

## Review notes

An independent read-only review over the V2 calculation, freshness, storage and frontend changes reported no unit/derivation issues and no blockers. It found and the implementation fixed:

- **Overdue monthly calendar row (major)**: the calendar previously replaced an expired boundary with the following release, which could make an old actual look current. Backend enrichment now keeps an existing (missed) `next_release_at`; the economic calendar marks non-fresh statuses and shows `release date reached` when the boundary is in the past. A test at 2026-10-16 verifies a stale CPI shows the missed 2026-10-14 boundary, not the November date.
- **Stale weekly boundary (minor)**: a stale weekly reading keeps its missed boundary and is now visibly marked stale/overdue in the calendar. A successful fetch replaces it; no old boundary is relabeled as the next release.
- **Same-day countdown (minor)**: the detail countdown now compares local calendar dates instead of rounding elapsed hours, so a release later today reads `today`, not `in 1 day`.

The remaining residual risks above (backfill vintage, CAPE partial month, weekly cadence, calendar expiry) were accepted for this delivery. The independent reviewer re-checked the three fixes and returned PASS with no remaining blocker or major issue (backend 173 tests, frontend 32 tests, production build passing).
