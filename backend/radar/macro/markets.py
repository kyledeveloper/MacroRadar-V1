"""Treasury, FRED and daily price observations."""
import csv
from datetime import date, datetime, timedelta, timezone
import json
import math
from urllib.parse import quote
from xml.etree import ElementTree

from radar.core.market_sessions import is_nyse_trading_day, latest_completed_session_date, to_ny_time
from radar.core.rates import RateCurve
from radar.data import daily, http
from .observations import missing, number, previous_sessions, reading, release_reading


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


def _treasury(now, table, *, prior_day=False):
    completed = latest_completed_session_date(now)
    if prior_day:
        completed = min(completed, (to_ny_time(now).date() - timedelta(days=1)).isoformat())
    cutoff = date.fromisoformat(completed)
    for year in dict.fromkeys((cutoff.year, (cutoff - timedelta(days=7)).year)):
        entries = treasury_year(year, table)
        eligible = [day for day in entries if day <= completed]
        if eligible:
            day = max(eligible)
            return day, entries[day]
    raise ValueError("missing_treasury_date")


def spread_regime(value):
    return "INVERTED" if value < 0 else "STEEP"


def rates(now, *, prior_day=False):
    day, fields = _treasury(now, "daily_treasury_yield_curve", prior_day=prior_day)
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


def fred_series(series, first, *, low=-math.inf, high=math.inf, scale=1.0):
    """Read one FRED CSV series with a strict header and range validation."""
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={first}"
    rows = csv.reader(http.get(url).decode("utf-8-sig").splitlines())
    header = next(rows, None)
    if not header or len(header) != 2 or header[1].strip() != series:
        raise ValueError("wrong_fred_series")
    values = {}
    for row in rows:
        if len(row) != 2:
            raise ValueError("invalid_fred_row")
        day, raw = row
        if raw in ("", "."):
            continue
        parsed = date.fromisoformat(day)
        if parsed.isoformat() != day or day in values:
            raise ValueError("invalid_fred_date")
        values[day] = number(raw, low, high) * scale
    if not values:
        raise ValueError("missing_fred_series")
    return values


def credit_rows(first):
    values = fred_series("BAMLH0A0HYM2", first, low=1, high=30)
    return {day: round(value * 100, 1) for day, value in values.items()}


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


def _latest_day(values, up_to, *, trading=False):
    eligible = [day for day in values if day <= up_to and (
        not trading or is_nyse_trading_day(date.fromisoformat(day)))]
    return max(eligible) if eligible else None


def _fred_daily(now, series, source, *, low, high, digits=2, scale=1.0, regime=None, lookback=20):
    completed = latest_completed_session_date(now)
    first = date.fromisoformat(completed) - timedelta(days=lookback)
    values = fred_series(series, first, low=low, high=high, scale=scale)
    day = _latest_day(values, completed, trading=True)
    if day is None:
        raise ValueError("missing_fred_series")
    value = round(values[day], digits)
    return reading(now, source, day, value, regime(value) if callable(regime) else regime)


def breakeven(now, series="T10YIE"):
    if series not in ("T10YIE", "T5YIFR"):
        raise ValueError("unknown_breakeven_series")
    return _fred_daily(now, series, "FRED " + series, low=-2, high=15, digits=2)


def ig_oas(now):
    # FRED reports the ICE BofA index in percent; the dashboard presents bp.
    return _fred_daily(now, "BAMLC0A0CM", "FRED BAMLC0A0CM", low=0.01, high=30,
                       scale=100, digits=1)


def fed_funds(now):
    def stance(value):
        if value < 2:
            return "ACCOMMODATIVE"
        if value > 3:
            return "RESTRICTIVE"
        return "NEUTRAL"
    return _fred_daily(now, "DFF", "FRED DFF", low=0, high=30, digits=2, regime=stance)


def reverse_repo(now):
    return _fred_daily(now, "RRPONTSYD", "FRED RRPONTSYD", low=0, high=10000, digits=2)


def yahoo_chart(symbol, period="6mo"):
    ticker = quote(symbol, safe="")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range={period}"
    result = json.loads(http.get(url))["chart"]["result"][0]
    if result["meta"]["symbol"] != symbol:
        raise ValueError("wrong_chart_symbol")
    return result


_YAHOO_METRICS = {
    "dxy": ("DX-Y.NYB", "Yahoo Finance DX-Y.NYB", 20, 200, 2),
    "wti": ("CL=F", "Yahoo Finance CL=F", 1, 500, 2),
    "gold": ("GC=F", "Yahoo Finance GC=F", 100, 10000, 2),
    "copper": ("HG=F", "Yahoo Finance HG=F", 0.1, 50, 3),
}


def _yahoo_metric(now, key):
    symbol, source, low, high, digits = _YAHOO_METRICS[key]
    chart = yahoo_chart(symbol)
    bars = daily.chart_bars(chart)
    completed = latest_completed_session_date(now)
    values = {}
    for day, close in sorted(bars.items()):
        if close is None or day.isoformat() > completed or not is_nyse_trading_day(day):
            continue
        values[day] = number(close, low, high)
    if not values:
        raise ValueError("missing_chart_series")
    days = sorted(values)
    last = days[-1]
    value = round(values[last], digits)
    previous = values[days[-2]] if len(days) > 1 else None
    change = round(value - previous, digits) if previous is not None else None
    change_pct = round((value / previous - 1) * 100, 2) if previous else None
    extra = dict(change=change, change_pct=change_pct)
    if key == "dxy":
        momentum = None
        if len(days) >= 51:
            momentum = round((values[last] / values[days[-51]] - 1) * 100, 2)
            extra["momentum_50d"] = momentum
        if momentum is None:
            regime = "DOLLAR_FLAT"
        else:
            regime = "DOLLAR_STRENGTHENING" if momentum > 1 else (
                "DOLLAR_WEAKENING" if momentum < -1 else "DOLLAR_FLAT")
    elif key == "wti":
        regime = "OIL_SOFT" if value < 60 else "OIL_INFLATION_PRESSURE" if value > 90 else "OIL_NORMAL"
    else:
        regime = "FLAT" if change is None or abs(change) < 10 ** -digits else (
            "RISING" if change > 0 else "FALLING")
    return reading(now, source, last.isoformat(), value, regime, **extra)


def fx(now):
    return _yahoo_metric(now, "dxy")


def commodity(now, key):
    if key not in ("wti", "gold", "copper"):
        raise ValueError("unknown_commodity")
    return _yahoo_metric(now, key)


def _weekly(now, calendar, key, series, source, *, low, high, digits, scale=1.0, regime=None):
    if calendar is None:
        raise ValueError("release_calendar_missing")
    if calendar.expired(now, key):
        raise ValueError("release_calendar_expired")
    local = to_ny_time(now).date().isoformat()
    first = date.fromisoformat(local) - timedelta(days=400)
    values = fred_series(series, first, low=low, high=high, scale=scale)
    day = max((day for day in values if day <= local and calendar.weekly_release(key, day) <= now),
              default=None)
    if day is None:
        raise ValueError("missing_fred_series")
    following = calendar.weekly_next(key, day)
    label = None
    if callable(regime):
        label = regime(values, day)
    elif regime is not None:
        label = regime
    observed = calendar.weekly_release(key, day).date().isoformat()
    item = release_reading(now, source, observed, round(values[day], digits), following, label,
                           reference_period=day, calendar_version=calendar.version)
    return item, values, day


def nfci(now, calendar):
    item, _, _ = _weekly(now, calendar, "nfci", "NFCI", "FRED NFCI", low=-5, high=5, digits=3)
    return item


def initial_claims(now, calendar):
    item, _, _ = _weekly(now, calendar, "claims", "ICSA", "FRED ICSA", low=0, high=10_000_000,
                         digits=1, scale=1 / 1000)
    return item


def fed_balance(now, calendar):
    def regime(values, day):
        days = sorted(values)
        index = days.index(day)
        if index < 13:
            raise ValueError("insufficient_history")
        change = values[day] - values[days[index - 13]]
        if change > 0.005:
            return "BALANCE_SHEET_EXPANDING"
        if change < -0.005:
            return "BALANCE_SHEET_CONTRACTING"
        return "BALANCE_SHEET_FLAT"

    item, values, day = _weekly(now, calendar, "fedbal", "WALCL", "FRED WALCL", low=0,
                                high=20_000_000, digits=3, scale=1 / 1_000_000, regime=regime)
    days = sorted(day_key for day_key in values if day_key <= day)
    index = days.index(day)
    if index >= 13:
        item["change_13w"] = round(values[day] - values[days[index - 13]], 3)
    return item


def _monthly(now, calendar, key, series, source, *, low, high, digits, compute):
    if calendar is None:
        raise ValueError("release_calendar_missing")
    if calendar.expired(now, key):
        raise ValueError("release_calendar_expired")
    current, following = calendar.release_for(key, now)
    first = current.period - timedelta(days=800)
    values = fred_series(series, first, low=low, high=high)
    eligible = {day: value for day, value in values.items() if day <= current.period.isoformat()}
    if not eligible:
        raise ValueError("missing_fred_series")
    latest = max(eligible)
    if latest < current.period.isoformat():
        raise ValueError("release_not_published")
    if max(values) > current.period.isoformat():
        raise ValueError("release_calendar_outdated")
    result = compute(eligible, current.period)
    if isinstance(result, tuple):
        value, change = result
    else:
        value, change = result, None
    item = release_reading(now, source, current.release_date, round(value, digits),
                           following.release_at if following else None,
                           reference_period=current.period.isoformat(),
                           calendar_version=calendar.version)
    if change is not None:
        item["change"] = round(change, digits)
    return item


def _level(eligible, period):
    return eligible[period.isoformat()]


def _yoy(eligible, period):
    previous = period.replace(year=period.year - 1).isoformat()
    base = eligible.get(previous)
    if base is None or base <= 0:
        raise ValueError("missing_prior_year")
    return (eligible[period.isoformat()] / base - 1) * 100


def _nfp(eligible, period):
    latest = eligible[period.isoformat()]
    previous_period = (period - timedelta(days=1)).replace(day=1)
    previous = eligible.get(previous_period.isoformat())
    if previous is None:
        raise ValueError("missing_previous_month")
    return latest, latest - previous


def sahm(now, calendar):
    return _monthly(now, calendar, "sahm", "SAHMREALTIME", "FRED SAHMREALTIME",
                    low=-2, high=5, digits=2, compute=_level)


def unemployment(now, calendar):
    return _monthly(now, calendar, "unrate", "UNRATE", "FRED UNRATE",
                    low=0, high=30, digits=1, compute=_level)


def payrolls(now, calendar):
    return _monthly(now, calendar, "nfp", "PAYEMS", "FRED PAYEMS",
                    low=0, high=500_000, digits=0, compute=_nfp)


def cpi_yoy(now, calendar):
    return _monthly(now, calendar, "cpi", "CPIAUCSL", "FRED CPIAUCSL",
                    low=1, high=10_000, digits=2, compute=_yoy)


def core_cpi_yoy(now, calendar):
    return _monthly(now, calendar, "corecpi", "CPILFESL", "FRED CPILFESL",
                    low=1, high=10_000, digits=2, compute=_yoy)


def pce_yoy(now, calendar):
    return _monthly(now, calendar, "pce", "PCEPI", "FRED PCEPI",
                    low=0.1, high=10_000, digits=2, compute=_yoy)


def core_pce_yoy(now, calendar):
    return _monthly(now, calendar, "corepce", "PCEPILFE", "FRED PCEPILFE",
                    low=0.1, high=10_000, digits=2, compute=_yoy)


def industrial_production(now, calendar):
    return _monthly(now, calendar, "ip", "INDPRO", "FRED INDPRO",
                    low=1, high=10_000, digits=2, compute=_yoy)


def sentiment(now, calendar):
    return _monthly(now, calendar, "sent", "UMCSENT", "FRED UMCSENT",
                    low=0, high=200, digits=1, compute=_level)


CAPE_URL = "https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv"


def cape_rows():
    """Shiller PE10 from the reviewed monthly mirror of Shiller's workbook."""
    reader = csv.DictReader(http.get(CAPE_URL).decode("utf-8-sig").splitlines())
    if not reader.fieldnames or "Date" not in reader.fieldnames or "PE10" not in reader.fieldnames:
        raise ValueError("wrong_cape_series")
    values = {}
    for row in reader:
        raw = row.get("PE10")
        if raw in (None, ""):
            continue
        day = row.get("Date") or ""
        parsed = date.fromisoformat(day)
        if parsed.isoformat() != day or day in values:
            raise ValueError("invalid_cape_date")
        values[day] = number(raw, 1, 1000)
    if not values:
        raise ValueError("missing_cape_series")
    return values


def _cape_release(now, calendar):
    if calendar is None:
        raise ValueError("release_calendar_missing")
    if calendar.expired(now, "cape"):
        raise ValueError("release_calendar_expired")
    current, following = calendar.release_for("cape", now)
    values = cape_rows()
    day = current.period.isoformat()
    if day not in values:
        raise ValueError("release_not_published")
    return current, following, values[day]


def shiller_cape(now, calendar):
    current, following, value = _cape_release(now, calendar)
    return release_reading(now, "Shiller PE10 (datasets/s-and-p-500)", current.release_date,
                           round(value, 2), following.release_at if following else None,
                           reference_period=current.period.isoformat(),
                           calendar_version=calendar.version)


def cape_treasury_spread(release, cape, tenors):
    # The same day's Treasury close is unavailable at the noon CAPE cutoff.
    cutoff = release.release_at.date() - timedelta(days=1)
    day = _latest_day(tenors, cutoff.isoformat(), trading=True)
    if day is None:
        raise ValueError("missing_ten_year")
    ten_year = tenors[day]
    return 100 / cape - ten_year, ten_year, day


def equity_risk_premium(now, calendar):
    current, following, cape = _cape_release(now, calendar)
    first = current.period - timedelta(days=45)
    tenors = fred_series("DGS10", first, low=0, high=30)
    value, ten_year, day = cape_treasury_spread(current, cape, tenors)
    return release_reading(now, "Shiller PE10 / FRED DGS10", current.release_date, round(value, 2),
                           following.release_at if following else None, regime=None,
                           reference_period=current.period.isoformat(),
                           calendar_version=calendar.version,
                           cape_used=round(cape, 2), ten_year=round(ten_year, 2), rate_asof=day)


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
    source = ("FRED VIXCLS" if vix.get("source") == "FRED VIXCLS" else "Cboe VIX") + " / " + hv["source"]
    if not all(item["status"] == "fresh" for item in (vix, hv)):
        return missing(source)
    if vix["observed_at"] != hv["observed_at"]:
        return missing(source, "session_mismatch")
    value = round(vix["value"] - hv["value"], 2)
    regime = "RICH_PREMIUM" if value > 3 else "BALANCED" if value >= 0 else "NEGATIVE_VRP"
    return reading(now, source, hv["observed_at"], value, regime, require_latest=True, eod=True)
