"""Read a standard SPY contract inventory, preceding-session OI and synchronized quotes."""
from datetime import datetime, time, timedelta
import json
import math
import os
import re
from time import monotonic
from urllib.parse import urlencode

from radar.core.market_sessions import NY_TZ, is_nyse_trading_day, latest_completed_session_date, session_close
from . import http

_CONTRACT_HOST = {"paper": "paper-api.alpaca.markets", "live": "api.alpaca.markets"}
_DATA = "https://data.alpaca.markets"
_STANDARD = re.compile(r"SPY([0-9]{6})[CP][0-9]{8}")


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate Alpaca field")
    return result


def _pages(url, params, headers):
    seen = set()
    for _ in range(32):
        page = json.loads(http.get(url + "?" + urlencode(params), headers=headers),
                          object_pairs_hook=_object)
        if not isinstance(page, dict) or "error" in page or "message" in page:
            raise ValueError("Invalid Alpaca page")
        yield page
        token = page.get("next_page_token")
        if token is None:
            return
        if not isinstance(token, str) or not token or len(token) > 4096 or token in seen:
            raise ValueError("Invalid pagination token")
        seen.add(token)
        params["page_token"] = token
    raise ValueError("Too many Alpaca pages")


def _quote(row, clock, reference=None):
    stamp = row.get("t")
    if not isinstance(stamp, str):
        raise ValueError("Missing quote time")
    at = datetime.fromisoformat(stamp)
    if at.tzinfo is None:
        raise ValueError("Naive quote time")
    at = at.astimezone(NY_TZ)
    day = at.date()
    if (not is_nyse_trading_day(day) or not time(9,30) <= at.time() <= session_close(day,"cash_regular")
            or not timedelta(0) <= clock()-at <= timedelta(minutes=15)):
        raise ValueError("Quote outside current session")
    if reference and (at.date() != reference.date() or abs(at-reference) > timedelta(minutes=5)):
        raise ValueError("OPRA and SIP quotes not aligned")
    bid, ask = row.get("bp"), row.get("ap")
    for value in (bid, ask):
        if isinstance(value, bool) or not isinstance(value, (float,int)) or not math.isfinite(value):
            raise ValueError("Bad quote price")
    if not 0 <= bid <= ask or ask <= 0 or (reference is None and bid <= 0):
        raise ValueError("Invalid bid/ask")
    return at, bid, ask


def _within_window(symbol, observed):
    match = _STANDARD.fullmatch(symbol)
    if not match:
        raise ValueError("Unexpected option root")
    day = datetime.strptime(match[1], "%y%m%d").date()
    end = datetime.combine(day, session_close(day, "options_regular"), NY_TZ)
    return timedelta(0) < end - observed <= timedelta(days=45.05)


def _inventory(host, dates, headers, observed, oi_day):
    params = dict(dates, underlying_symbols="SPY", root_symbol="SPY", status="active", limit=1000)
    inventory = {}
    for page in _pages(f"https://{host}/v2/options/contracts", params, headers):
        for row in page["option_contracts"]:
            symbol = row["symbol"]
            if not _within_window(symbol, observed):
                continue
            oi = row.get("open_interest")
            if (symbol in inventory or row.get("underlying_symbol") != "SPY" or row.get("root_symbol") != "SPY"
                    or row.get("status") != "active" or str(row.get("size")) != "100"
                    or str(row.get("multiplier", "100")) != "100"
                    or row.get("open_interest_date") != oi_day or not re.fullmatch("[0-9]{1,12}", str(oi))):
                raise ValueError("Missing or inconsistent SPY open interest")
            inventory[symbol] = int(oi)
    if not inventory:
        raise ValueError("Empty SPY inventory")
    return inventory


def _options(dates, headers, observed, clock, inventory):
    quotes = {}
    params = dict(dates, feed="opra", limit=1000)
    for page in _pages(_DATA + "/v1beta1/options/snapshots/SPY", params, headers):
        for symbol, snapshot in page["snapshots"].items():
            if not _within_window(symbol, observed):
                continue
            if symbol not in inventory or symbol in quotes:
                raise ValueError("Unlisted or duplicate SPY quote")
            try:
                _, bid, ask = _quote(snapshot.get("latestQuote") or {}, clock, observed)
            except ValueError:
                if inventory[symbol]:
                    raise
                bid = ask = None
            quotes[symbol] = bid, ask
    rows = []
    for symbol, oi in inventory.items():
        if oi and symbol not in quotes:
            raise ValueError("Incomplete SPY quotes")
        bid, ask = quotes.get(symbol, (None, None))
        rows.append(dict(option=symbol, bid=bid, ask=ask, open_interest=oi))
    return rows


def fetch(now: datetime, headers: dict, *, on_spot=None) -> tuple[dict, str]:
    """Read-only, strict OPRA/SIP. Never substitute indicative quotes for missing data."""
    host = _CONTRACT_HOST.get(os.getenv("RADAR_ALPACA_ENV", "paper"))
    if not host or not now.tzinfo or not headers:
        raise ValueError("Missing credentials, aware clock or valid Alpaca environment")
    start = monotonic()

    def clock():
        return now + timedelta(seconds=monotonic()-start)

    spot = next(_pages(_DATA + "/v2/stocks/quotes/latest", dict(symbols="SPY",feed="sip"), headers))
    observed, bid, ask = _quote(spot["quotes"]["SPY"], clock)
    if on_spot is not None:
        on_spot(observed, (bid + ask) / 2)
    oi_day = latest_completed_session_date(datetime.combine(observed.date(), time(), NY_TZ))
    dates = dict(expiration_date_gte=observed.date().isoformat(),
                 expiration_date_lte=(observed.date()+timedelta(days=45)).isoformat())
    inventory = _inventory(host, dates, headers, observed, oi_day)
    options = _options(dates, headers, observed, clock, inventory)
    if clock()-observed > timedelta(minutes=15):
        raise ValueError("SPY collection expired")
    return dict(timestamp=observed.isoformat(), contracts=sorted(inventory),
                data=dict(current_price=(bid+ask)/2, options=options)), oi_day

