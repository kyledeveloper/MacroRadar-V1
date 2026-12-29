"""Rebuild EOD rows from dated feeds and archived same-session evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
import json
import logging
from threading import BoundedSemaphore

from . import equities
from .core.market_sessions import NY_TZ, session_close
from .data import daily, history
from .data.store import _read, writer
from .macro import cboe, markets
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


def _public(root, start, sessions):
    series = {}
    years = sorted({int(day[:4]) for day in sessions})
    limits = {source: BoundedSemaphore(2) for source in ("cboe", "treasury", "fred", "yahoo")}

    def fetch(source, label, call, *args):
        with limits[source]:
            return _fetch(label, call, *args)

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
    return [(key, day, values[day], source, "close") for key, (source, values) in series.items()
            for day in sessions if day in values]


def _archived(db, now, start, sessions, symbols):
    rows = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='spy_observations'").fetchone():
        for (evidence,) in db.execute("""SELECT evidence FROM spy_observations
                WHERE spot_only=0 AND valuation_at>=? ORDER BY valuation_at""", (start,)):
            rows.extend(history.publication_rows(now, {"gex": json.loads(evidence)}))
    rows.extend(history.publication_rows(now, _read(db)["metrics"]))
    for day in sessions:
        session = date.fromisoformat(day)
        asof = datetime.combine(session, session_close(session, "cash_regular"), NY_TZ) + timedelta(minutes=15)
        pool = equities.summary(db, asof, symbols)
        for key in ("ivr", "breadth"):
            if pool[key] is not None:
                rows.append((key, day, pool[key], pool["name"], "close"))
    return [row for row in rows if row[1] in sessions]


def run(root, now, days, symbols=None):
    start, end, sessions = history.window(now, days)
    public = _public(root, start, sessions)
    with writer(root) as db, db:
        history.save(db, _archived(db, now, start, sessions, symbols) + public)
        counts = dict(db.execute("""SELECT metric, count(*) FROM metric_eod
            WHERE session BETWEEN ? AND ? GROUP BY metric""", (start, end)))
    return start, end, len(sessions), counts
