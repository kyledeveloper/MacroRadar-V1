"""Treasury, FRED and daily price observations."""
import csv
from datetime import date, datetime, timedelta, timezone
import json
import math
from xml.etree import ElementTree

from radar.core.market_sessions import latest_completed_session_date, to_ny_time
from radar.core.rates import RateCurve
from radar.data import daily, http
from .observations import missing, number, previous_sessions, reading


_TENORS = {
    "BC_1MONTH": .0833, "BC_2MONTH": .1667, "BC_3MONTH": .25, "BC_4MONTH": .3333,
    "BC_6MONTH": .5, "BC_1YEAR": 1., "BC_2YEAR": 2., "BC_3YEAR": 3.,
    "BC_5YEAR": 5., "BC_7YEAR": 7., "BC_10YEAR": 10., "BC_20YEAR": 20., "BC_30YEAR": 30.,
}


def treasury_year(year, table):
    url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
           f"?data={table}&field_tdr_date_value={year}")
    document = ElementTree.fromstring(http.get(url))
    entries = {}
    for entry in document.findall(".//{*}entry"):
        fields = {el.tag.split("}")[-1]: el.text for el in entry.iter() if el.text}
        if "NEW_DATE" in fields:
            day = datetime.fromisoformat(fields["NEW_DATE"]).date().isoformat()
            entries[day] = fields
    return entries


def _treasury(now, table):
    completed = latest_completed_session_date(now)
    for year in dict.fromkeys([to_ny_time(now).year, int(completed[:4])]):
        entries = treasury_year(year, table)
        eligible = [day for day in entries if day <= completed]
        if eligible:
            day = max(eligible)
            return day, entries[day]
    raise ValueError("missing_treasury_date")


def spread_regime(value):
    return "INVERTED" if value < 0 else "STEEP"


def rates(now):
    day, fields = _treasury(now, "daily_treasury_yield_curve")
    tenors = {years: number(fields[key], 0, 30) / 100 for key, years in _TENORS.items() if key in fields}
    if not {0.0833, .25, 2., 10.}.issubset(tenors):
        raise ValueError("incomplete_yield_curve")
    curve = RateCurve(tenors, asof=day, is_frozen=True)
    rate10 = tenors[10.]
    spread = round((rate10 - tenors[2.]) * 10000, 1)
    nominal = reading(now, "US Treasury", day, round(rate10 * 100, 3))
    slope = reading(now, "US Treasury", day, spread, spread_regime(spread))
    if nominal["status"] != "fresh":
        curve = RateCurve(is_fallback=True, asof="", is_frozen=True)
    return curve, nominal, slope


def real_rate(now):
    day, row = _treasury(now, "daily_treasury_real_yield_curve")
    value = round(number(row["TC_10YEAR"], -2, 6), 2)
    regime = "HIGH_HURDLE" if value > 2 else "MODERATE" if value >= 1 else "EXPANSIONARY"
    return reading(now, "US Treasury TIPS", day, value, regime)


def credit_rows(first):
    data = http.get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2&cosd={first}")
    rows = csv.reader(data.decode("utf-8-sig").splitlines())
    if next(rows, [None])[-1] != "BAMLH0A0HYM2":
        raise ValueError("wrong_credit_series")
    return {day: round(number(raw, 1, 30) * 100, 1)
            for day, raw in rows if raw not in ("", ".")}


def credit(now):
    completed = latest_completed_session_date(now)
    first = date.fromisoformat(completed) - timedelta(days=7)
    values = credit_rows(first)
    if not (eligible := [day for day in values if day <= completed]):
        raise ValueError("missing_credit_series")
    day = max(eligible)
    value = values[day]
    regime = "TIGHT" if value < 350 else "CAUTION" if value <= 500 else "DISTRESS"
    return reading(now, "FRED BAMLH0A0HYM2", day, value, regime)


def _chart(symbol, period):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range={period}"
    result = json.loads(http.get(url))["chart"]["result"][0]
    if result["meta"]["symbol"] != symbol.replace("%5E", "^"):
        raise ValueError("wrong_chart_symbol")
    return result


def move(now):
    chart = _chart("%5EMOVE", "5d")
    meta = chart["meta"]
    observed = datetime.fromtimestamp(number(meta["regularMarketTime"]), timezone.utc)
    session = latest_completed_session_date(now)
    # A dated daily bar can still be forming, so use it only outside cash trading.
    close_only = to_ny_time(observed).date().isoformat() <= session
    bars = daily.chart_bars(chart) if close_only and "timestamp" in chart else {}
    close = bars.get(date.fromisoformat(session))
    if close is not None:
        value = round(number(close, 30, 300), 1)
        stamp = session
    else:
        value = round(number(meta["regularMarketPrice"], 30, 300), 1)
        stamp = observed.isoformat()
    regime = "CALM" if value < 90 else "NORMAL" if value <= 120 else "TURBULENCE"
    return reading(now, "Yahoo Finance MOVE", stamp, value, regime, eod=close is not None)


def volatility(now):
    """Use the same split-adjusted, dividend-unadjusted SPY closes as the scanner."""
    completed = latest_completed_session_date(now)
    days = previous_sessions(date.fromisoformat(completed), 21)
    prices, source = daily.closes("SPY", [date.fromisoformat(d) for d in days])
    return reading(now, source + " SPY", completed, hv20(prices), require_latest=True)


def hv20(prices):
    returns = [math.log(b / a) for a, b in zip(prices, prices[1:])]
    mean = sum(returns) / len(returns)
    variance = sum((item - mean) ** 2 for item in returns) / (len(returns) - 1)
    hv = number(math.sqrt(variance) * math.sqrt(252.), .01, 1.5)
    return hv * 100


def premium(now, vix, hv):
    source = "Cboe VIX / " + hv["source"]
    if not all(item["status"] == "fresh" for item in (vix, hv)):
        return missing(source)
    if vix["observed_at"] != hv["observed_at"]:
        return missing(source, "session_mismatch")
    value = round(vix["value"] - hv["value"], 2)
    regime = "RICH_PREMIUM" if value > 3 else "BALANCED" if value >= 0 else "NEGATIVE_VRP"
    return reading(now, source, hv["observed_at"], value, regime, require_latest=True, eod=True)

