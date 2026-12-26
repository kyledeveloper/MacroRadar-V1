"""Dated 30-day call evidence, independent of transport and storage."""
from datetime import date, datetime, timedelta
import math
import re

from radar.core.market_sessions import NY_TZ, session_close, is_nyse_trading_day
from .iv_reference import eligible_atm_quote, select_reference_iv
from .iv_solver import solve_implied_volatility

FEED = "alpaca-opra-sip"
METHOD = "call30-v1"
SERIES = f"{FEED}:{METHOD}:atm-v2"
REQUIRED = 90
WINDOW = 252
FIELDS = ("symbol", "session", "contract", "bid", "ask", "quote_at", "close_symbol",
          "bar_at", "spot", "rate", "rate_date", "dividend_yield", "retrieved_at", "feed", "method")


def canonical(value):
    symbol = value.strip().upper().replace("-", ".")
    if not re.fullmatch(r"[A-Z]{1,6}(?:\.[A-Z])?", symbol):
        raise ValueError("invalid equity symbol")
    return symbol


def timestamp(value):
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)", value):
        raise ValueError("expected RFC3339 timestamp")
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("timestamp must include an offset")
    return stamp.astimezone(NY_TZ)


def _extra_ns(value):
    fraction = re.search(r"\.(\d+)", value)
    return int(fraction[1].ljust(9, "0")[6:]) if fraction else 0


def amount(value, low=1e-10, high=1e7):
    if isinstance(value, bool) or value is None:
        raise ValueError("missing numeric evidence")
    n = float(value)
    if not low <= n <= high or not math.isfinite(n):
        raise ValueError("numeric evidence outside valid range")
    return n


def contract_details(symbol, contract, day):
    match = re.fullmatch(r"([A-Z.]+)(\d{6})C(\d{8})", contract)
    if not match or match[1] not in (symbol, symbol.replace(".", "")):
        raise ValueError("wrong instrument or option side")
    expiry = datetime.strptime(match[2], "%y%m%d").date()
    dte = (expiry-day).days
    if not 21 <= dte <= 45 or not is_nyse_trading_day(expiry):
        raise ValueError("invalid call expiry")
    return expiry, dte, amount(match[3]) / 1000


def validate(row, now):
    if (row["feed"], row["method"]) != (FEED, METHOD):
        raise ValueError("unsupported feed or IV method")
    symbol = canonical(row["symbol"])
    day = date.fromisoformat(row["session"])
    if not is_nyse_trading_day(day) or row["session"] != day.isoformat():
        raise ValueError("invalid session")
    close = datetime.combine(day, session_close(day, "cash_regular"), NY_TZ)
    retrieved = timestamp(row["retrieved_at"])
    if not close+timedelta(minutes=15) <= retrieved <= now:
        raise ValueError("retrieved outside publication window")
    quote_at = timestamp(row["quote_at"])
    if not close-timedelta(minutes=5) <= quote_at <= close or (quote_at == close and _extra_ns(row["quote_at"])):
        raise ValueError("quote outside closing window")
    if canonical(row["close_symbol"]) != symbol or timestamp(row["bar_at"]) != close.replace(hour=0):
        raise ValueError("underlying daily bar does not match")
    rate_date = date.fromisoformat(row["rate_date"])
    if not 0 <= (day-rate_date).days <= 4 or not is_nyse_trading_day(rate_date):
        raise ValueError("rate date does not match")
    contract = row["contract"]
    expiry, dte, strike = contract_details(symbol, contract, day)
    bid = amount(row["bid"])
    ask = amount(row["ask"], bid)
    spot = amount(row["spot"])
    rate = amount(row["rate"], -.2, 1)
    dividend = amount(row["dividend_yield"], 0, 1)
    return dict(symbol=symbol, session=str(day), contract=contract, bid=bid, ask=ask,
                quote_at=row["quote_at"], close_symbol=symbol, bar_at=timestamp(row["bar_at"]).isoformat(),
                spot=spot, rate=rate, rate_date=str(rate_date), dividend_yield=dividend,
                retrieved_at=retrieved.isoformat(), feed=FEED, method=METHOD, strike=strike,
                expiry=str(expiry), days=dte)


def solve_reference(rows, now):
    """Use the closest solvable strike per expiry, then interpolate total variance."""
    quotes = [validate(row, now) for row in rows]
    if not quotes:
        raise ValueError("no valid closing quotes")
    keys = ("symbol", "session", "spot", "rate_date", "dividend_yield")
    if len({tuple(q[k] for k in keys) for q in quotes}) != 1:
        raise ValueError("inconsistent underlying evidence")
    spot = quotes[0]["spot"]
    day = date.fromisoformat(quotes[0]["session"])
    solved = {}
    quotes.sort(key=lambda q: (round(abs(math.log(q["strike"]/spot)), 12), q["strike"]))
    for q in quotes:
        if q["expiry"] in solved or not eligible_atm_quote(spot, q["strike"], q["bid"], q["ask"]):
            continue
        result = solve_implied_volatility((q["bid"]+q["ask"])/2, spot, q["strike"],
                                          q["days"]/365.25, q["rate"], q["dividend_yield"])
        if result.iv and result.status == "CONVERGED":
            solved[q["expiry"]] = dict(q, iv=result.iv, iv_source="solved", side="C")
    selection = select_reference_iv(solved.values(), spot=spot, asof=day, strategy="cc",
                                    side="C", tenor_days=30)
    if not selection:
        raise ValueError("no solved ATM quotes bracketing 30 days")
    legs = [solved[e] for e in sorted({selection.lower_expiry, selection.upper_expiry})]
    first, last = legs[0]["quote_at"], legs[-1]["quote_at"]
    elapsed_us = (timestamp(first)-timestamp(last)) // timedelta(microseconds=1)
    if abs(elapsed_us*1000 + _extra_ns(first) - _extra_ns(last)) > 60_000_000_000:
        raise ValueError("selected quotes not synchronized")
    return dict(symbol=legs[0]["symbol"], session=str(day), iv=selection.iv, legs=legs)


def rank(history):
    points = history[-WINDOW:]
    if len(points) < REQUIRED or not all(math.isfinite(n) and n > 0 for n in points):
        return None
    low, high = min(points), max(points)
    return (points[-1]-low)/(high-low) if high-low > 1e-6 else .5

