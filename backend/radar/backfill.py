"""Rebuild EOD rows from dated feeds and archived same-session evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import logging
import sqlite3
from threading import BoundedSemaphore

from . import equities, quality as checks
from .core.market_sessions import to_ny_time
from .data import daily, history
from .data.store import _read, writer
from .macro import cboe, markets, release_calendar
from .macro.catalog import MONTHLY_KEYS
from .macro.observations import FEED_ERRORS, number, previous_sessions, read_state

log = logging.getLogger(__name__)


def _fetch(label, call, *args, **kwargs):
    try:
        return call(*args, **kwargs)
    except FEED_ERRORS as exc:
        log.warning("History %s unavailable (%s)", label, type(exc).__name__)
        return {}


def _price_windows(bars, sessions, width):
    for day in sessions:
        days = previous_sessions(date.fromisoformat(day), width)
        try:
            yield day, [daily._price(bars[date.fromisoformat(d)]) for d in days]
        except (KeyError, ValueError, TypeError):
            continue


def _put_call(root, sessions, fetch=_fetch):
    dates = previous_sessions(date.fromisoformat(sessions[0]), 10)[:-1] + sessions
    saved = read_state(root / "feeds" / "put-call.json")
    values = {}

    def report(day):
        row = saved.get(day)
        if isinstance(row, dict) and row.get("source") == "Cboe daily volume" and row.get("day") == day:
            try:
                return number(row["value"], 0.4, 2.5)
            except FEED_ERRORS:
                pass
        return fetch(f"P/C {day}", cboe._report, day)

    with ThreadPoolExecutor(max_workers=2) as executor:
        for day, value in zip(dates, executor.map(report, dates), strict=True):
            if value:
                values[day] = value
    return {day: round(sum(values[d] for d in dates[i - 9:i + 1]) / 10, 4)
            for i, day in enumerate(dates) if i >= 9
            and all(d in values for d in dates[i - 9:i + 1])}


def _limited_fetcher(stop=None):
    limits = {source: BoundedSemaphore(2) for source in ("cboe", "treasury", "fred", "yahoo")}

    def fetch(source, label, call, *args):
        with limits[source]:
            if stop is not None and stop.is_set():
                return {}
            return _fetch(label, call, *args)

    return fetch


def _public(root, start, sessions, *, now, stop=None):
    series = {}
    years = sorted({int(day[:4]) for day in sessions})
    fetch = _limited_fetcher(stop)
    with ThreadPoolExecutor(max_workers=8) as executor:
        indices = {symbol: executor.submit(fetch, "cboe", symbol, cboe.daily_rows, symbol)
                   for symbol in ("VIX", "VIX3M", "SKEW", "VVIX")}
        treasury = {(table, year): executor.submit(fetch, "treasury", table, markets.treasury_year, year, table)
                    for table in ("daily_treasury_yield_curve", "daily_treasury_real_yield_curve") for year in years}
        credit = executor.submit(fetch, "fred", "HY OAS", markets.credit_rows, start)
        move = executor.submit(fetch, "yahoo", "MOVE", lambda: daily.chart_bars(markets._chart("%5EMOVE", "2y")))
        spy = executor.submit(fetch, "yahoo", "SPY", lambda: daily.chart_bars(daily._chart("SPY", "2y")))
        pc = executor.submit(_put_call, root, sessions,
                             lambda label, call, day: fetch("cboe", label, call, day))

        for symbol, future in indices.items():
            series[symbol.lower()] = ("Cboe daily close", future.result())
        nominal, spread, tips = {}, {}, {}
        for (table, _), future in treasury.items():
            for day, row in future.result().items():
                if day not in sessions:
                    continue
                try:
                    if table == "daily_treasury_yield_curve":
                        rate = number(row["BC_10YEAR"], 0, 30)
                        nominal[day] = round(rate, 3)
                        spread[day] = round((rate - number(row["BC_2YEAR"], 0, 30)) * 100, 1)
                    else:
                        tips[day] = round(number(row["TC_10YEAR"], -2, 6), 2)
                except FEED_ERRORS:
                    continue
        series.update(rate10=("US Treasury", nominal), spread=("US Treasury", spread),
                      tips=("US Treasury TIPS", tips), hy=("FRED BAMLH0A0HYM2", credit.result()),
                      pc=("Cboe daily volume", pc.result()))
        move_values = {}
        for day, raw in move.result().items():
            if day.isoformat() in sessions:
                try:
                    move_values[day.isoformat()] = round(number(raw, 30, 300), 1)
                except FEED_ERRORS:
                    continue
        series["move"] = ("Yahoo Finance MOVE daily close", move_values)
        hv = {}
        for day, prices in _price_windows(spy.result(), sessions, 21):
            try:
                hv[day] = markets.hv20(prices)
            except ValueError:
                continue
        series["hv20"] = ("Yahoo daily close SPY", hv)
    vix = series["vix"][1]
    vix3m = series["vix3m"][1]
    series["ratio"] = ("Cboe VIX / VIX3M", {day: vix[day] / vix3m[day] for day in sessions
                                          if day in vix and day in vix3m})
    series["vrp"] = ("Cboe VIX / Yahoo daily close SPY", {day: round(vix[day] - hv[day], 2)
                                                         for day in sessions if day in vix and day in hv})
    rows = [(key, day, values[day], source, "close") for key, (source, values) in series.items()
            for day in sessions if day in values]
    rows.extend(_macro_rows(start, sessions, fetch, now=now, calendar_root=root))
    return rows


_MONTHLY_SERIES = {
    "sahm": ("SAHMREALTIME", -2, 5, 2, "level", "FRED SAHMREALTIME"),
    "unrate": ("UNRATE", 0, 30, 1, "level", "FRED UNRATE"),
    "nfp": ("PAYEMS", 0, 500_000, 0, "nfp", "FRED PAYEMS"),
    "cpi": ("CPIAUCSL", 1, 10_000, 2, "yoy", "FRED CPIAUCSL"),
    "corecpi": ("CPILFESL", 1, 10_000, 2, "yoy", "FRED CPILFESL"),
    "pce": ("PCEPI", 0.1, 10_000, 2, "yoy", "FRED PCEPI"),
    "corepce": ("PCEPILFE", 0.1, 10_000, 2, "yoy", "FRED PCEPILFE"),
    "ip": ("INDPRO", 1, 10_000, 2, "yoy", "FRED INDPRO"),
    "sent": ("UMCSENT", 0, 200, 1, "level", "FRED UMCSENT"),
}


def _macro_rows(start, sessions, fetch, *, now, calendar_root=None):
    """Backfill V2 daily, weekly and monthly series from dated public sources."""
    rows = []
    wanted = set(sessions)
    first = (date.fromisoformat(start) - timedelta(days=14)).isoformat()
    daily_fred = {
        "be10": ("T10YIE", -2, 15, 2, 1, "FRED T10YIE"),
        "be5y5y": ("T5YIFR", -2, 15, 2, 1, "FRED T5YIFR"),
        "igoas": ("BAMLC0A0CM", 0.01, 30, 1, 100, "FRED BAMLC0A0CM"),
        "ffr": ("DFF", 0, 30, 2, 1, "FRED DFF"),
        "rrp": ("RRPONTSYD", 0, 10000, 2, 1, "FRED RRPONTSYD"),
    }
    for key, (series, low, high, digits, scale, source) in daily_fred.items():
        values = fetch("fred", series,
                       lambda series=series, low=low, high=high, scale=scale:
                       markets.fred_series(series, start, low=low, high=high, scale=scale))
        for day in sessions:
            if day in values:
                try:
                    rows.append((key, day, round(number(values[day]), digits), source, "close"))
                except FEED_ERRORS:
                    continue
    yahoo = {
        "dxy": ("DX-Y.NYB", 20, 200, 2, "Yahoo Finance DX-Y.NYB"),
        "wti": ("CL=F", 1, 500, 2, "Yahoo Finance CL=F"),
        "gold": ("GC=F", 100, 10000, 2, "Yahoo Finance GC=F"),
        "copper": ("HG=F", 0.1, 50, 3, "Yahoo Finance HG=F"),
    }
    for key, (symbol, low, high, digits, source) in yahoo.items():
        chart = fetch("yahoo", symbol,
                      lambda symbol=symbol: daily.chart_bars(markets.yahoo_chart(symbol, "2y")))
        if not isinstance(chart, dict):
            continue
        for day, raw in chart.items():
            if raw is None or day.isoformat() not in wanted:
                continue
            try:
                rows.append((key, day.isoformat(), round(number(raw, low, high), digits), source, "close"))
            except FEED_ERRORS:
                continue
    try:
        calendar = (release_calendar.load_for(calendar_root) if calendar_root is not None
                    else release_calendar.load())
    except (ValueError, sqlite3.Error):
        return rows
    weekly = {
        "nfci": ("NFCI", -5, 5, 3, 1, "FRED NFCI"),
        "claims": ("ICSA", 0, 10_000_000, 1, 1 / 1000, "FRED ICSA"),
        "fedbal": ("WALCL", 0, 20_000_000, 3, 1 / 1_000_000, "FRED WALCL"),
    }
    for key, (series, low, high, digits, scale, source) in weekly.items():
        values = fetch("fred", series,
                       lambda series=series, low=low, high=high, scale=scale:
                       markets.fred_series(series, first, low=low, high=high, scale=scale))
        for day, value in values.items():
            release_at = calendar.weekly_release(key, day)
            released = release_at.date().isoformat()
            if start <= released and release_at <= now and not calendar.expired(release_at):
                rows.append((key, released, round(value, digits), source, "revised"))
    fred_cache = {}

    def monthly_values(series, low, high):
        if series not in fred_cache:
            fred_cache[series] = fetch(
                "fred", series,
                lambda series=series, low=low, high=high:
                markets.fred_series(series, (date.fromisoformat(start) - timedelta(days=800)).isoformat(),
                                    low=low, high=high))
        return fred_cache[series]

    for event in calendar.events:
        for key in event.series:
            for release in event.releases:
                release_day = release.release_at.date().isoformat()
                if release_day < start or release.release_at > now:
                    continue
                period = release.period
                if key in ("cape", "erp"):
                    values = fred_cache.get("CAPE")
                    if values is None:
                        values = fetch("fred", "Shiller PE10", markets.cape_rows)
                        fred_cache["CAPE"] = values
                else:
                    series, low, high, digits, method, source = _MONTHLY_SERIES[key]
                    values = monthly_values(series, low, high)
                if not isinstance(values, dict) or not values:
                    continue
                eligible = {day: value for day, value in values.items()
                            if day <= period.isoformat()}
                if not eligible or max(eligible) != period.isoformat():
                    continue
                try:
                    if key == "cape":
                        value, digits = round(number(eligible[period.isoformat()]), 2), 2
                    elif key == "erp":
                        cape = number(eligible[period.isoformat()], 1, 1000)
                        tenors = fred_cache.get("DGS10")
                        if tenors is None:
                            tenors = fetch(
                                "fred", "DGS10",
                                lambda: markets.fred_series(
                                    "DGS10", (date.fromisoformat(start) - timedelta(days=800)).isoformat(),
                                    low=0, high=30))
                            fred_cache["DGS10"] = tenors
                        spread, _, _ = markets.cape_treasury_spread(release, cape, tenors)
                        value = round(spread, 2)
                    else:
                        compute = {"level": markets._level, "yoy": markets._yoy,
                                   "nfp": markets._nfp}[method]
                        result = compute(eligible, period)
                        value = result[0] if isinstance(result, tuple) else result
                        value, digits = round(number(value), digits), digits
                except FEED_ERRORS:
                    continue
                rows.append((key, release_day, value, source if key not in ("cape", "erp")
                             else ("Shiller PE10 (datasets/s-and-p-500)" if key == "cape"
                                   else "Shiller PE10 / FRED DGS10"), "revised", period.isoformat()))
    return rows


def _archived(db, now, start, sessions, symbols):
    rows = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='spy_observations'").fetchone():
        for (evidence,) in db.execute("""SELECT evidence FROM spy_observations
                WHERE spot_only=0 AND valuation_at>=? AND valuation_at<? ORDER BY valuation_at""",
                (start, (date.fromisoformat(sessions[-1]) + timedelta(days=2)).isoformat())):
            rows.extend(history.publication_rows(now, {"gex": json.loads(evidence)}))
    rows.extend(row for row in history.publication_rows(now, _read(db)["metrics"])
                if row[0] not in ("ivr", "breadth"))
    name = "Custom" if symbols is not None else "S&P 500"
    existing = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        existing = {(metric, day): source for metric, day, source in db.execute(
            "SELECT metric, session, source FROM metric_eod WHERE metric IN ('ivr','breadth') AND session BETWEEN ? AND ?",
            (start, sessions[-1]))}
    for day in sessions:
        pool = equities.historical_summary(db, day, name)
        if pool is None:
            continue
        for key in ("ivr", "breadth"):
            if pool[key] is not None and existing.get((key, day), name) == name:
                rows.append((key, day, pool[key], pool["name"], "close"))
    return [row for row in rows if row[1] in sessions or row[0] in MONTHLY_KEYS]


def apply(root, db, now, start, sessions, public, symbols, *, v2_only=False, missing_only=False):
    archived = [] if v2_only else _archived(db, now, start, sessions, symbols)
    with release_calendar.publication_lock(root), db:
        try:
            active = release_calendar.load_for(root)
        except (OSError, ValueError, sqlite3.Error):
            active = None
        dates = {key: history.monthly_dates(active, key, now) for key in MONTHLY_KEYS}
        rows = [row for row in archived + public
                if row[0] not in MONTHLY_KEYS
                or (len(row) == 6 and dates[row[0]].get(row[5]) == row[1])]
        # Keep the backfill's existing evidence precedence before ignoring stored conflicts.
        if missing_only:
            rows = _missing_candidates(db, rows, dates)
        rows = checks.screen_history(db, now, list(rows))
        changed_before = db.total_changes
        if not v2_only and not missing_only and db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='equity_iv'").fetchone():
            equities.reconcile_ivr(db, start=start, through=sessions[-1])
        history.save(db, rows, missing_only=missing_only)
        return dates, db.total_changes - changed_before


def _missing_candidates(db, rows, dates):
    candidates = {}
    for row in rows:
        key, day, _, _, quality, *reference = row
        identity = (key, reference[0] if key in MONTHLY_KEYS else day)
        previous = candidates.get(identity)
        if (previous is None or quality == "close" and previous[4] != "close"
                or quality == "release" and previous[4] == "revised"
                or quality == "estimated" and previous[4] == "estimated_limited"):
            candidates[identity] = row
    # Legacy monthly rows live in metric_eod. Respect their release dates too.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='metric_eod'").fetchone():
        for key, periods in dates.items():
            for period, day in periods.items():
                if ((key, period) in candidates and list(periods.values()).count(day) == 1
                        and db.execute("SELECT 1 FROM metric_eod WHERE metric=? AND session=?",
                                       (key, day)).fetchone()):
                    candidates.pop((key, period))
    return candidates.values()


def run(root, now, days, symbols=None, *, v2_only=False):
    start, end, sessions = history.window(now, days)
    public = (_macro_rows(start, sessions, _limited_fetcher(), now=now, calendar_root=root) if v2_only
              else _public(root, start, sessions, now=now))
    with writer(root) as db:
        dates, _ = apply(root, db, now, start, sessions, public, symbols, v2_only=v2_only)
        with db:
            today = to_ny_time(now).date().isoformat()
            counts = dict(db.execute("""SELECT metric, count(*) FROM metric_eod
                WHERE session BETWEEN ? AND ?
                  AND (metric NOT IN ('nfci', 'claims', 'fedbal') OR quality IN ('release', 'revised'))
                GROUP BY metric""", (start, today)))
            for key in MONTHLY_KEYS:
                counts.pop(key, None)
                if count := len(history.monthly_rows(db, key, start, today, dates[key])):
                    counts[key] = count
    return start, end, len(sessions), counts
