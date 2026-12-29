"""Verified daily closes for SPY volatility and public equity breadth."""
from datetime import date, datetime, timedelta, time
from decimal import Decimal
import struct
import json
import math
import re

from radar.core.market_sessions import NY_TZ, is_nyse_trading_day
from . import http


def _price(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 1e7:
        raise ValueError("Invalid close")
    return value


def _chart(symbol, period):
    ticker = symbol.replace(".", "-")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range={period}"
    result = json.loads(http.get(url))["chart"]["result"][0]
    if result["meta"]["symbol"] != ticker:
        raise ValueError("Wrong Yahoo symbol")
    return result


def _previous(symbol, target, asof):
    day = target + timedelta(days=1)
    while not is_nyse_trading_day(day):
        day += timedelta(days=1)
    chart = _chart(symbol, "1d")
    meta = chart["meta"]
    stamp, = chart["timestamp"]
    trade = datetime.fromtimestamp(meta["regularMarketTime"], NY_TZ)
    bar = datetime.fromtimestamp(stamp, NY_TZ)
    observed = asof or datetime.now(NY_TZ)
    if (bar.date() != day or trade.date() != day or max(bar, trade) > observed
            or trade.time() < time(9, 30)):
        raise ValueError("Previous close does not refer to target session")
    return _price(meta["chartPreviousClose"])


def _comparable(price):
    # Yahoo may encode a cent-quoted close as binary32. Normalize only exact
    # binary32 representations of a cent price, never the actual calculation.
    cents = round(price, 2)
    binary32, = struct.unpack("!f", struct.pack("!f", cents))
    return Decimal(str(cents if binary32 == price else price))


def _verify(symbol, days, prices):
    kind = "e" if symbol == "SPY" else "s"
    url = f"https://api.stockanalysis.com/api/symbol/{kind}/{symbol}/history?range=6M"
    payload = json.loads(http.get(url))
    if payload["status"] != 200 or payload.get("symbol", symbol) != symbol:
        raise ValueError("Unexpected history response")
    other = {}
    for row in payload["data"]:
        day = date.fromisoformat(row["t"])
        if day in other:
            raise ValueError("Duplicate session")
        other[day] = row["c"]
    for day, price in zip(days, prices, strict=True):
        if abs(Decimal(str(_price(other.get(day)))) - _comparable(price)) > Decimal("0.005"):
            raise ValueError("Conflicting closes")


def closes(symbol: str, days: list[date], *, asof: datetime | None = None) -> tuple[list[float], str]:
    """Read ascending sessions, corroborating only an absent final close."""
    if not re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", symbol) or len(days) < 2 or days != sorted(set(days)):
        raise ValueError("Invalid history request")
    chart = _chart(symbol, "3mo")
    bars = chart_bars(chart, days[0], days[-1])
    if list(bars) not in (days, days[:-1]):
        raise ValueError("Nonconsecutive history")
    prices = [_price(bars[day]) for day in days[:-1]]
    last = bars.get(days[-1])
    if last is not None:
        return prices + [_price(last)], "Yahoo daily close"
    prices.append(_previous(symbol, days[-1], asof))
    _verify(symbol, days, prices)
    return prices, "Yahoo previous close verified by StockAnalysis"


def chart_bars(chart, first=date.min, last=date.max):
    values = chart["indicators"]["quote"][0]["close"]
    bars = {}
    for stamp, value in zip(chart["timestamp"], values, strict=True):
        day = datetime.fromtimestamp(stamp, NY_TZ).date()
        if first <= day <= last:
            if day in bars:
                raise ValueError("Duplicate daily bar")
            bars[day] = value
    return bars
