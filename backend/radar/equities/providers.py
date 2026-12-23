"""Market adapters for dated constituents, prices and synchronized OPRA quotes."""
import csv
from datetime import date, datetime, timedelta
import io
import json
import os
import time
from urllib.parse import urlencode

from radar.core.market_sessions import NY_TZ, is_nyse_trading_day
from radar.data import http
from .reference import FEED, METHOD, amount, canonical, contract_details, timestamp, validate

MEMBERS = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"


def members():
    payload = http.get(MEMBERS).decode("utf-8-sig")
    symbols = {canonical(row["Symbol"]) for row in csv.DictReader(io.StringIO(payload))}
    if not 500 <= len(symbols) <= 520:
        raise ValueError("invalid constituent count")
    return sorted(symbols)


def pages(path, params, headers):
    seen = set()
    for _ in range(20):
        url = f"https://data.alpaca.markets/{path}?{urlencode(params)}"
        data = json.loads(http.get(url, headers=headers))
        if not isinstance(data, dict) or "message" in data or "error" in data:
            raise ValueError("unexpected provider response")
        yield data
        token = data.get("next_page_token")
        if token is None:
            return
        if not isinstance(token, str) or not token or token in seen:
            raise ValueError("invalid or repeated pagination token")
        seen.add(token)
        params["page_token"] = token
    raise ValueError("pagination exceeded limit")


def trading_dates(day):
    dates = []
    while len(dates) < 50:
        if is_nyse_trading_day(day):
            dates.append(day)
        day -= timedelta(days=1)
    return dates


def yahoo_closes(symbol, day):
    ticker = symbol.replace(".", "-")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=3mo"
    data = json.loads(http.get(url))["chart"]["result"][0]
    if data["meta"]["symbol"] != ticker:
        raise ValueError("wrong chart symbol")
    times, prices = data["timestamp"], data["indicators"]["quote"][0]["close"]
    bars = {datetime.fromtimestamp(t, NY_TZ).date(): price for t, price in zip(times, prices, strict=True)}
    return [amount(bars[d]) for d in trading_dates(day)]


def bars(symbols, day, headers, adjustment):
    start = trading_dates(day)[-1] if adjustment == "split" else day
    params = dict(symbols=",".join(symbols), start=str(start), end=str(day), timeframe="1Day",
                  adjustment=adjustment, feed="sip", limit=10000, asof="-")
    result = {s: {} for s in symbols}
    for page in pages("v2/stocks/bars", params, headers):
        for symbol, series in page["bars"].items():
            for bar in series:
                at = timestamp(bar["t"])
                if at.time().isoformat() != "00:00:00" or at.date() in result[symbol]:
                    raise ValueError("unexpected or duplicate daily bar")
                result[symbol][at.date()] = (amount(bar["c"]), bar["t"])
    return result


def dividends(symbols, day, headers):
    start = day-timedelta(days=365)
    params = dict(symbols=",".join(symbols), start=str(start), end=str(day),
                  types="cash_dividend,forward_split,reverse_split", limit=1000)
    events = {s: [] for s in symbols}
    for page in pages("v1/corporate-actions", params, headers):
        for kind, records in page["corporate_actions"].items():
            for event in records:
                ex_date = date.fromisoformat(event["ex_date"])
                if start < ex_date <= day:
                    events[event["symbol"]].append((ex_date, kind, event))
    cash = {}
    for symbol, rows in events.items():
        total = 0.
        for _, kind, event in sorted(rows, key=lambda r: r[0]):
            if kind == "cash_dividends":
                total += amount(event["rate"], 0)
            elif kind in ("forward_splits", "reverse_splits"):
                total *= amount(event["old_rate"])/amount(event["new_rate"])
            else:
                raise ValueError("unknown corporate action")
        cash[symbol] = total
    return cash


def calls(symbol, day, clock, rates, bars, dividend, headers):
    if rates.is_fallback:
        raise ValueError("no dated rate curve")
    spot, bar_at = bars[day]
    params = dict(feed="opra", type="call", limit=1000,
                  expiration_date_gte=str(day+timedelta(days=21)),
                  expiration_date_lte=str(day+timedelta(days=45)))
    rows = []
    seen = set()
    for page in pages(f"v1beta1/options/snapshots/{symbol}", params, headers):
        now = clock()
        for contract, snapshot in page["snapshots"].items():
            if contract in seen:
                raise ValueError("duplicate option contract")
            seen.add(contract)
            quote = snapshot.get("latestQuote")
            if not quote:
                continue
            try:
                _, dte, _ = contract_details(symbol, contract, day)
                row = dict(symbol=symbol, session=str(day), contract=contract,
                           bid=quote["bp"], ask=quote["ap"], quote_at=quote["t"],
                           close_symbol=symbol, bar_at=bar_at, spot=spot,
                           rate=rates.get_rate(dte/365.25), rate_date=rates.asof,
                           dividend_yield=dividend/spot, retrieved_at=now.isoformat(),
                           feed=FEED, method=METHOD)
                validate(row, now)
            except (KeyError, ValueError, TypeError, OverflowError):
                continue
            rows.append(row)
    return rows


def pace():
    time.sleep(amount(os.getenv("RADAR_EQUITY_INTERVAL_SECONDS", ".35"), 0, 60))

