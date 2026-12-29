"""Read public SPY option quotes without inventing quote or OI timestamps."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import re
from time import monotonic
from urllib.parse import urlencode

from radar.core.market_sessions import NY_TZ, is_nyse_trading_day, latest_completed_session_date, session_close
from . import http


@dataclass(frozen=True)
class Snapshot:
    rows: list[dict]
    spot: float
    fetched: datetime
    source_asof: str | None
    oi_known: int
    oi_total: int
    valuation: datetime
    table_asof: str | None = None
    source_date_conflict: bool = False
    table_timestamp: datetime | None = None
    underlying_timestamp: datetime | None = None


MONTHS = {
    name: month
    for month, full in enumerate((
        "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE",
        "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER",
    ), 1)
    for name in (full, full[:3])
}


def _english_date(label):
    match = re.fullmatch(r"([A-Z]+)\s+(\d{1,2}),\s*(\d{4})", label.strip().upper())
    if match:
        month, day, year = match.groups()
        try:
            return date(int(year), MONTHS[month], int(day))
        except (KeyError, ValueError):
            pass
    return None


def _underlying_evidence(label):
    clock = re.fullmatch(r"(.+)\s+(0?[1-9]|1[0-2]):([0-5]\d)\s+(AM|PM)\s+ET", label.strip().upper())
    if not clock:
        return _english_date(label), None
    day = _english_date(clock[1])
    if day is None:
        return None, None
    hour = int(clock[2]) % 12 + (12 if clock[4] == "PM" else 0)
    return day, datetime.combine(day, time(hour, int(clock[3])), NY_TZ)


def _table_evidence(label):
    try:
        return date.fromisoformat(label), None
    except ValueError:
        try:
            stamp = datetime.fromisoformat(label)
        except ValueError:
            return _english_date(label), None
    if stamp.tzinfo is None:
        return None, None
    return stamp.astimezone(NY_TZ).date(), stamp


def _number(value):
    if isinstance(value, bool):
        raise ValueError("Invalid Nasdaq number")
    try:
        n = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        raise ValueError("Invalid Nasdaq number") from None
    if not math.isfinite(n) or n < 0:
        raise ValueError("Invalid Nasdaq number")
    return n


def _optional(value):
    return None if value is None or value in ("", "--", "N/A") else _number(value)


def _regular_session(stamp):
    day = stamp.date()
    return is_nyse_trading_day(day) and time(9, 30) <= stamp.time() < session_close(day, "cash_regular")


def parse(payload, fetched):
    if fetched.tzinfo is None:
        raise ValueError("Aware fetch time required")
    data = payload["data"]
    table = data["table"]
    raw = table["rows"]
    total = data["totalRecord"]
    if (not isinstance(raw, list) or type(total) is not int or total != len(raw)
            or not 1 <= total <= 100000):
        raise ValueError("Incomplete Nasdaq response")
    last_trade = data["lastTrade"]
    match = re.search(r"LAST TRADE:\s*\$([\d,.]+)", last_trade, re.I)
    spot = _number(match[1]) if match else 0
    if not 0 < spot <= 1e7:
        raise ValueError("Missing Nasdaq SPY price")
    label = re.search(r"\(AS OF\s+([^()]+)\)\s*$", last_trade, re.I)
    source_day, underlying_timestamp = _underlying_evidence(label[1]) if label else (None, None)
    fetch_day = fetched.astimezone(NY_TZ).date()
    if source_day and (source_day > fetch_day or not is_nyse_trading_day(source_day)):
        source_day = None
    future_trade = underlying_timestamp is not None and underlying_timestamp > fetched
    if source_day is None or future_trade:
        underlying_timestamp = None
    table_asof = str(table["asOf"]) if table.get("asOf") else None
    table_day, table_timestamp = _table_evidence(table_asof) if table_asof else (None, None)
    source_date_conflict = future_trade or (table_asof is not None and (
        source_day is None or table_day != source_day
        or (table_timestamp is not None and table_timestamp > fetched)
    ))
    valuation = fetched
    if source_day and not source_date_conflict:
        local = fetched.astimezone(NY_TZ)
        close = datetime.combine(source_day, session_close(source_day, "cash_regular"), NY_TZ)
        if close <= fetched:
            valuation = close
        elif underlying_timestamp is None and _regular_session(local):
            # The open is a model convention for date-only estimates, not a quote time.
            valuation = datetime.combine(source_day, time(9, 30), NY_TZ)
    valuation_utc = valuation.astimezone(timezone.utc)
    rows, seen = [], set()
    for item in raw:
        if item.get("strike") is None and item.get("expirygroup"):
            continue
        occ = re.fullmatch(r"spy-*(\d{6})c(\d{8})", item["drillDownURL"].rsplit("/",1)[-1], re.I)
        if not occ:
            raise ValueError("Unexpected Nasdaq contract")
        expiry = datetime.strptime(occ[1], "%y%m%d").date()
        strike = _number(item["strike"])
        if strike <= 0 or abs(strike - int(occ[2])/1000) > 1e-8:
            raise ValueError("Mismatched Nasdaq strike")
        key = expiry, strike
        if key in seen:
            raise ValueError("Duplicate Nasdaq contract")
        seen.add(key)
        close = datetime.combine(expiry, session_close(expiry,"options_regular"), NY_TZ)
        if not timedelta(0) < close.astimezone(timezone.utc)-valuation_utc <= timedelta(days=45.05):
            continue
        for side in "CP":
            prefix = side.lower()+"_"
            oi = _optional(item.get(prefix+"Openinterest"))
            if oi is not None and not oi.is_integer():
                raise ValueError("Noninteger open interest")
            bid, ask = _optional(item.get(prefix+"Bid")), _optional(item.get(prefix+"Ask"))
            if bid is None or ask is None or bid > ask:
                bid = ask = None
            rows.append(dict(expiry=expiry.isoformat(),cp=side,strike=strike,bid=bid,ask=ask,
                             open_interest=int(oi) if oi is not None else None))
    dates = sorted({r["expiry"] for r in rows})
    if len(dates)<2 or (date.fromisoformat(dates[0])-valuation.astimezone(NY_TZ).date()).days>7:
        raise ValueError("Insufficient Nasdaq expirations")
    return Snapshot(rows, spot, fetched, source_day.isoformat() if source_day else None,
                    sum(r["open_interest"] is not None for r in rows), len(rows),
                    valuation, table_asof, source_date_conflict, table_timestamp, underlying_timestamp)


def fetch(now):
    local = now.astimezone(NY_TZ)
    day = local.date() if _regular_session(local) else date.fromisoformat(
        latest_completed_session_date(now, publication_buffer_minutes=0)
    )
    params = dict(assetclass="etf",limit=0,fromdate=str(day),todate=str(day+timedelta(days=46)),
                  money="all",type="all",callput="callput",excode="oprac")
    start = monotonic()
    headers = {"Accept":"application/json","Origin":"https://www.nasdaq.com",
               "Referer":"https://www.nasdaq.com/market-activity/etf/spy/option-chain"}
    payload = json.loads(http.get("https://api.nasdaq.com/api/quote/SPY/option-chain?"+urlencode(params),headers))
    return parse(payload,now+timedelta(seconds=monotonic()-start))
