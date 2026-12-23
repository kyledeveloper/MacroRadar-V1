"""Validate a full SPY option-chain snapshot before computing exposure."""
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from radar.core.gex import compute_gex
from radar.core.market_sessions import NY_TZ, is_nyse_trading_day, session_close
from .http import alpaca_headers
from . import opra

OCC = re.compile(r'SPY(\d{6})([CP])(\d{8})')


class MissingCredentials(Exception):
    """No eligible source for both contract inventory and dated OI."""


@dataclass(frozen=True)
class Row:
    expiry: str
    cp: str
    strike: float
    bid: float | None
    ask: float | None
    open_interest: int


@dataclass(frozen=True)
class Chain:
    rows: list[Row]
    spot: float
    observed: datetime
    source: str
    oi_day: str


def number(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0:
        raise ValueError('Invalid quote')
    return x


def read_chain(payload, now, source='SPY snapshot', source_zone=None):
    stamp = payload.get('timestamp')
    if not isinstance(stamp, str):
        raise ValueError('Missing observation time')
    observed = datetime.fromisoformat(stamp)
    if not observed.tzinfo and source_zone:
        observed = observed.replace(tzinfo=ZoneInfo(source_zone))
    if not observed.tzinfo or not timedelta(0) <= now - observed <= timedelta(hours=96):
        raise ValueError('Invalid observation time')
    if not is_nyse_trading_day(observed.astimezone(NY_TZ).date()):
        raise ValueError('Not a market session')
    data = payload['data']
    spot = number(data['current_price'])
    options = data['options']
    if not spot or not isinstance(options, list) or len(options) > 100000:
        raise ValueError('Invalid chain')
    # The inventory comes from a separate listing, never from the quote rows.
    contracts = payload.get('contracts')
    if (not isinstance(contracts, list) or len(contracts) != len(options)
            or len(set(contracts)) != len(contracts)
            or set(contracts) != {item['option'] for item in options}):
        raise ValueError('Missing or mismatched contract inventory')
    oi_day = observed.astimezone(NY_TZ).date() - timedelta(days=1)
    while not is_nyse_trading_day(oi_day):
        oi_day -= timedelta(days=1)
    if payload.get('open_interest_date') != oi_day.isoformat():
        raise ValueError('Missing or stale open interest')
    for item in (data, payload):
        if (item.get('next_page_token') or item.get('next_url') or item.get('truncated')
                or item.get('total', len(options)) != len(options)):
            raise ValueError('Truncated chain')
    rows = {}
    expiries = {}
    for item in options:
        match = OCC.fullmatch(item['option'])
        if not match:
            raise ValueError('Unexpected contract')
        exp, side, strike = match.groups()
        day = datetime.strptime(exp, '%y%m%d').date()
        close = datetime.combine(day, session_close(day, 'options_regular'), tzinfo=NY_TZ)
        if not timedelta(0) < close - observed <= timedelta(days=45.05):
            continue
        oi = number(item['open_interest'])
        if not float(oi).is_integer() or not int(strike):
            raise ValueError('Invalid OI or strike')
        bid, ask = item.get('bid'), item.get('ask')
        if bid is None or ask is None or number(bid) > number(ask):
            bid = ask = None
        row = Row(day.isoformat(), side, int(strike)/1000, bid, ask, int(oi))
        if rows.setdefault(item['option'], row) != row:
            raise ValueError('Conflicting contract')
        if bid and ask and oi:
            expiries.setdefault(day, set()).add(side)
    dates = {row.expiry for row in rows.values()}
    if (len(expiries) != len(dates) or len(dates) < 2
            or any(sides != {'C','P'} for sides in expiries.values())
            or (max(expiries) - observed.astimezone(NY_TZ).date()).days < 38
            or (min(expiries) - observed.astimezone(NY_TZ).date()).days > 7):
        raise ValueError('Incomplete expiry coverage')
    return Chain(list(rows.values()), spot, observed, source, oi_day.isoformat())


def calculate(chain, rates):
    if rates.is_fallback:
        raise ValueError('Verified curve required')
    result = compute_gex(chain.rows, spot=chain.spot, now=chain.observed, r=rates)
    if result['included_sides'] != ['C', 'P']:
        raise ValueError('Missing solved contracts')
    net = result['total_gex']
    if not math.isfinite(net) or abs(net) > 1e15:
        raise ValueError('Invalid total exposure')
    regime = 'POSITIVE_GAMMA' if net > 0 else 'NEGATIVE_GAMMA' if net < 0 else 'NEUTRAL_GAMMA'
    flip = result['gamma_flip']
    price = flip.get('price') if flip['status'] == 'found' else None
    found = price is not None and 0 < price <= 1e7
    fallback = result['forward_fallback_expiries']
    common = dict(source=chain.source, observed_at=chain.observed.isoformat(), status='fresh',
                  reason='forward_fallback' if fallback else None, rate_asof=rates.asof,
                  open_interest_date=chain.oi_day)
    gex = dict(common, value=round(net/1e9, 4), regime=regime, included=result['counts']['included'],
               counts=result['counts'], spot=chain.spot, forward_fallback_expiries=fallback,
               unit=result['unit'], oi_asof_note=result['oi_asof_note'], assumption=result['assumption'])
    level = dict(common, value=round(price, 2) if found else None)
    if not found:
        level.update(status='unavailable', reason='no_crossing')
    return {'gex': gex, 'flip': level}


def collect(now, rates, path: Path | None = None, source_zone=None):
    if path and path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError('Snapshot too large')
    start = time.monotonic()
    headers = alpaca_headers()
    if path:
        source, payload = 'SPY snapshot', json.loads(path.read_bytes())
    elif headers:
        payload, oi_day = opra.fetch(now, headers)
        payload['open_interest_date'] = oi_day
        source = 'Alpaca OPRA / SIP'
    else:
        raise MissingCredentials
    chain = read_chain(payload, now + timedelta(seconds=time.monotonic()-start), source, source_zone)
    return calculate(chain, rates)

