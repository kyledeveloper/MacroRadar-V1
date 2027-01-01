"""Validate a full SPY option-chain snapshot before computing exposure."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import time
from zoneinfo import ZoneInfo

from radar.core import american
from radar.core.gex import compute_gex, solved_legs
from radar.core.market_sessions import NY_TZ, is_nyse_trading_day, session_close
from radar.core.rates import precedes_valuation
from .http import alpaca_headers
from . import nasdaq, opra

OCC = re.compile(r'SPY(\d{6})([CP])(\d{8})')


class MissingCredentials(Exception):
    """Explicit OPRA selection requires configured credentials."""


@dataclass(frozen=True)
class Row:
    expiry: str
    cp: str
    strike: float
    bid: float | None
    ask: float | None
    open_interest: int | None


@dataclass(frozen=True)
class Chain:
    rows: list[Row]
    spot: float
    observed: datetime
    source: str
    oi_day: str | None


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


def _own_quote(row):
    return (row.bid is not None and row.ask is not None
            and 0 < row.bid <= row.ask and math.isfinite(row.ask))


def _atm_coverage(rows, spot, solved, require_expiry_sides):
    by_expiry = {}
    for row in rows:
        by_expiry.setdefault(row.expiry, []).append(row)
    lower = math.nextafter(spot * 0.99, -math.inf)
    upper = math.nextafter(spot * 1.01, math.inf)
    breakdown, unknown_expiries = [], []
    for expiry, expiry_rows in sorted(by_expiry.items()):
        known = [row for row in expiry_rows if row.open_interest is not None]
        if not known:
            unknown_expiries.append(expiry)
        if require_expiry_sides and any(row.open_interest > 0 for row in known):
            quoted_sides = {row.cp for row in expiry_rows
                            if _own_quote(row) and (expiry, row.strike, row.cp) in solved}
            if quoted_sides != {"C", "P"}:
                raise ValueError("Missing solved Nasdaq expiration sides")
        atm = [row for row in expiry_rows if lower <= row.strike <= upper]
        nearest_outside_band = not atm
        if nearest_outside_band:
            nearest = min((row.strike for row in expiry_rows), key=lambda strike: (abs(strike - spot), strike))
            atm = [row for row in expiry_rows if row.strike == nearest]
        present = {(row.strike, row.cp) for row in atm}
        missing_sides = 2 * len({row.strike for row in atm}) - len(present)
        atm_known = [row for row in atm if row.open_interest is not None]
        atm_usable = sum(_own_quote(row) and (
            row.open_interest == 0 or (expiry, row.strike, row.cp) in solved
        ) for row in atm_known)
        breakdown.append(dict(expiry=expiry, atm_total=len(atm), atm_known=len(atm_known),
                              atm_usable=atm_usable, nearest_outside_band=nearest_outside_band,
                              atm_missing_sides=missing_sides))
    coverage = {key: sum(expiry[key] for expiry in breakdown)
                for key in ("atm_total", "atm_known", "atm_usable")}
    coverage_limited = any(expiry["atm_usable"] < expiry["atm_total"] or expiry["nearest_outside_band"]
                           or expiry["atm_missing_sides"] for expiry in breakdown)
    coverage.update(coverage_limited=coverage_limited,
                    oi_empty_expiries=unknown_expiries)
    return coverage, breakdown


def _billions(amount):
    return round(amount / 1e9, 4) if amount is not None else None


def _calendar(path, observed, last):
    file = Path(path)
    if not file.is_file() or file.stat().st_size > 65536:
        raise ValueError("Expected a small calendar")
    data = json.loads(file.read_bytes())
    known = datetime.fromisoformat(data["known_at"])
    day = observed.astimezone(NY_TZ).date()
    start = date.fromisoformat(data["covered_from"])
    end = date.fromisoformat(data["covered_through"])
    source = data["source"].strip()
    if (data["symbol"] != "SPY" or not source or known.tzinfo is None or known > observed
            or not start <= day <= last <= end or not isinstance(data["events"], list)):
        raise ValueError("Unverified dividend calendar")
    events = {}
    for item in data["events"]:
        ex = date.fromisoformat(item["ex_date"])
        pay = date.fromisoformat(item["payable_date"])
        amount = number(item["amount"])
        if (not start <= ex <= end or not is_nyse_trading_day(ex)
                or ex > pay or not amount or ex in events):
            raise ValueError("Invalid dividend")
        if day < ex <= last:
            def years(d):
                stamp = datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY_TZ)
                return (stamp.astimezone(timezone.utc) - observed.astimezone(timezone.utc)).total_seconds() / 31536000
            events[ex] = (years(ex), years(pay), amount)
    return dict(source=source, known_at=known.isoformat(), covered_from=str(start),
                covered_through=str(end), events=data["events"]), sorted(events.values())


def _comparison(chain, solved):
    result = dict(status="no_calendar", total=len(solved), matched=0, excluded={},
                  american=None, black76=None, difference=None, source="")
    path = os.getenv("RADAR_SPY_DIVIDENDS")
    if not path:
        return result
    try:
        evidence, events = _calendar(path, chain.observed, date.fromisoformat(max(k[0] for k in solved)))
    except (KeyError, TypeError, ValueError, OSError, AttributeError, ArithmeticError, RecursionError):
        return dict(result, status="invalid_calendar")
    result.update(evidence)
    quotes = {(r.expiry, r.strike, r.cp): r for r in chain.rows}
    base, tree = [], []
    for key, (leg, exposure, multiplier) in solved.items():
        row = quotes[key]
        reason = "no_quote"
        if _own_quote(row):
            try:
                cash = [event for event in events if event[0] <= leg.t]
                gamma = american.gamma(leg.cp, chain.spot, leg.strike, leg.t, leg.r,
                                       (row.bid + row.ask) / 2, cash)
                amount = gamma * multiplier
                if gamma < 0 or not math.isfinite(amount) or abs(amount) > 1e15:
                    raise ValueError("Invalid exposure")
            except (ValueError, ArithmeticError):
                reason = "unstable"
            else:
                base.append(exposure)
                tree.append(amount)
                continue
        result["excluded"][reason] = result["excluded"].get(reason, 0) + 1
    if not tree:
        return dict(result, status="no_matches")
    a, b = math.fsum(tree), math.fsum(base)
    return dict(result, status="available", matched=len(tree), black76=_billions(b),
                american=_billions(a), difference=_billions(a-b))


def calculate(chain, rates, *, require_expiry_sides=False):
    if rates.is_fallback:
        raise ValueError('Verified curve required')
    if not precedes_valuation(rates.asof, chain.observed):
        raise ValueError('Rate curve must predate the SPY valuation date')
    result = compute_gex(chain.rows, spot=chain.spot, now=chain.observed, r=rates)
    if result['included_sides'] != ['C', 'P']:
        raise ValueError('Missing solved contracts')
    net = result['total_gex']
    if not math.isfinite(net) or abs(net) > 1e15:
        raise ValueError('Invalid total exposure')
    solved = solved_legs(chain.rows, chain.spot, chain.observed, rates)
    coverage, breakdown = _atm_coverage(chain.rows, chain.spot, solved, require_expiry_sides)
    regime = 'POSITIVE_GAMMA' if net > 0 else 'NEGATIVE_GAMMA' if net < 0 else 'NEUTRAL_GAMMA'
    if coverage['coverage_limited']:
        regime = 'UNAVAILABLE'
    flip = result['gamma_flip']
    price = flip.get('price') if flip['status'] == 'found' else None
    found = price is not None and 0 < price <= 1e7
    fallback = result['forward_fallback_expiries']
    common = dict(source=chain.source, observed_at=chain.observed.isoformat(), status='fresh',
                  reason='forward_fallback' if fallback else None, rate_asof=rates.asof,
                  open_interest_date=chain.oi_day, quote_time_unknown=False, **coverage)
    gex = dict(common, value=_billions(net), regime=regime, atm_by_expiry=breakdown,
               included=result['counts']['included'],
               counts=result['counts'], spot=chain.spot, forward_fallback_expiries=fallback,
               unit=result['unit'], oi_asof_note=result['oi_asof_note'], assumption=result['assumption'])
    gex.update(method="black76-v1", net_usd=net, valuation_at=chain.observed.isoformat(),
               american=_comparison(chain, solved))
    analysis = result.get('analysis')
    if analysis:
        gex['analysis'] = {
            'buckets': {key: dict(item, value=_billions(item['value']))
                        for key, item in analysis['buckets'].items()},
            'scenarios': {key: _billions(amount) for key, amount in analysis['scenarios'].items()},
        }
    level = dict(common, value=round(price, 2) if found else None, search_status=flip['status'],
                 grid_sign=flip.get('grid_sign'), crossings=flip.get('crossings', []))
    if not found:
        reason = 'no_crossing'
        if flip['status'] == 'search_incomplete':
            reason = 'search_incomplete'
        elif flip.get('grid_sign') == 'pos_to_neg_only':
            reason = 'reverse_only'
        level.update(status='unavailable', reason=reason)
    return {'gex': gex, 'flip': level}


def estimate(snapshot, rates):
    rows = [Row(**r) for r in snapshot.rows]
    chain = Chain(rows,snapshot.spot,snapshot.valuation,"Nasdaq public delayed",None)
    result = calculate(chain, rates, require_expiry_sides=True)
    underlying_timestamp = snapshot.underlying_timestamp
    for item in result.values():
        item.update(quality="estimated",observed_at=None,fetched_at=snapshot.fetched.isoformat(),
                    valuation_at=snapshot.valuation.isoformat(),open_interest_date=None,
                    source_asof=snapshot.source_asof,table_asof=snapshot.table_asof,
                    table_timestamp=snapshot.table_timestamp.isoformat() if snapshot.table_timestamp else None,
                    underlying_timestamp=underlying_timestamp.isoformat() if underlying_timestamp else None,
                    source_date_conflict=snapshot.source_date_conflict,
                    oi_known=snapshot.oi_known,oi_total=snapshot.oi_total,
                    coverage="provider_reported",quote_time_unknown=True,oi_asof_note="unknown")
        if item['value'] is not None:
            item['reason'] = 'nasdaq_estimate'
    gex = result['gex']
    if not gex['coverage_limited']:
        gex['model_regime'] = gex['regime']
    gex['regime'] = 'UNAVAILABLE'
    return result


def collect(now, rates, path: Path | None = None, source_zone=None, *, on_spot=None,
            historical_rates=None):
    if path and path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError('Snapshot too large')
    start = time.monotonic()

    def valuation_rates(stamp):
        if (historical_rates is not None and not rates.is_fallback
                and not precedes_valuation(rates.asof, stamp)):
            return historical_rates(stamp)
        return rates

    selected = os.getenv("RADAR_SPY_SOURCE","auto")
    if selected not in ("auto","nasdaq","opra"):
        raise ValueError("Unknown SPY source")
    headers = alpaca_headers()
    if path:
        source, payload = 'SPY snapshot', json.loads(path.read_bytes())
    elif headers and selected != "nasdaq":
        source = 'Alpaca OPRA / SIP'

        def spot(observed, value):
            on_spot(dict(source=source, method="black76-v1", spot=value, spot_only=True,
                         underlying_timestamp=observed.isoformat(), valuation_at=observed.isoformat()))

        payload, oi_day = opra.fetch(now, headers, on_spot=spot if on_spot else None)
        payload['open_interest_date'] = oi_day
    else:
        if selected == "opra":
            raise MissingCredentials
        snapshot = nasdaq.fetch(now)
        return estimate(snapshot, valuation_rates(snapshot.valuation))
    chain = read_chain(payload, now + timedelta(seconds=time.monotonic()-start), source, source_zone)
    return calculate(chain, valuation_rates(chain.observed))

