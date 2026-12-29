"""Public projection of the latest complete publication, with freshness checked on every read."""
from datetime import date, datetime, time, timedelta

from .core import study
from .core.market_sessions import (
    is_completed_baseline_fresh, is_nyse_trading_day, latest_completed_session_date, session_close,
    to_ny_time,
)
from .macro import catalog, cboe, extreme_fear, markets, release_calendar
from .demo import example
from .data.history import KEYS
from .data.store import collector_status, publish, read
from .equities.reference import SERIES

EMPTY_POOL = dict(name="S&P 500", total=0, eligible=0, breadth_count=0, max_days=0,
                  required_days=90, session=None)


def missing(reason="collecting"):
    return dict(value=None, source="", observed_at=None, status="unavailable", reason=reason)


def _aware_timestamp(stamp):
    try:
        sampled = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return sampled if sampled.tzinfo is not None else None


def _recent_cash_session(sampled, now):
    if sampled is None or not timedelta(0) <= now - sampled <= timedelta(minutes=45):
        return False
    local_sample = to_ny_time(sampled)
    local_now = to_ny_time(now)
    day = local_now.date()
    return (local_sample.date() == day and is_nyse_trading_day(day)
            and time(9, 30) <= local_sample.time() <= local_now.time() < session_close(day, "cash_regular"))


def _spy_session_reference(m, now, fetched, underlying, table_stamp):
    if (m.get("status") not in {"fresh", "unavailable"} or m.get("quote_time_unknown") is not True
            or m.get("source_date_conflict") is not False or fetched is None or fetched > now):
        return False
    local = to_ny_time(now)
    day = local.date()
    regular = is_nyse_trading_day(day) and time(9, 30) <= local.time() < session_close(day, "cash_regular")
    session = day.isoformat() if regular else latest_completed_session_date(now, publication_buffer_minutes=0)
    if m.get("source_asof") != session or to_ny_time(fetched).date().isoformat() < session:
        return False
    for field, stamp in (("underlying_timestamp", underlying), ("table_timestamp", table_stamp)):
        if m.get(field) is not None and (
            stamp is None or stamp > fetched or to_ny_time(stamp).date().isoformat() != session
        ):
            return False
    if underlying is None:
        return True
    trade = to_ny_time(underlying)
    return not regular and time(9, 30) <= trade.time() <= session_close(trade.date(), "cash_regular")


def _current_spy(m, now):
    estimated = m.get("quality") == "estimated"
    stamp = _aware_timestamp(m.get("fetched_at") if estimated else m.get("observed_at"))
    valid = _recent_cash_session(stamp, now)
    reference = False
    if estimated:
        underlying = _aware_timestamp(m.get("underlying_timestamp"))
        table_stamp = _aware_timestamp(m.get("table_timestamp"))
        valid = (valid and m.get("quote_time_unknown") is True
                 and m.get("source_asof") == to_ny_time(now).date().isoformat()
                 and m.get("source_date_conflict") is False
                 and _recent_cash_session(underlying, now) and underlying <= stamp
                 and (m.get("table_timestamp") is None
                      or (_recent_cash_session(table_stamp, now) and table_stamp <= stamp)))
        reference = not valid and _spy_session_reference(m, now, stamp, underlying, table_stamp)
        m = dict(m, quote_time_unknown=True)
    if m.get("quote_time_unknown") and "regime" in m:
        m = dict(m, regime="UNAVAILABLE")
    search = m.get("search_status") is not None or m.get("reason") == "no_crossing"
    if m.get("value") is None and not search:
        return m
    if reference:
        m = dict(m, regime="UNAVAILABLE")
        if m.get("value") is not None:
            m.update(status="reference", reason="nasdaq_reference")
        m.pop("model_regime", None)
        m.pop("crossings", None)
        return m
    if not valid or m.get("status") == "stale":
        reason = m.get("reason") if m.get("status") == "stale" else "stale"
        stale = dict(m, status="stale", reason=reason, regime="UNAVAILABLE")
        stale.pop("model_regime", None)
        stale.pop("crossings", None)
        return stale
    if m.get("status") == "fresh" and m.get("coverage_limited") is not False:
        m = dict(m, coverage_limited=True, regime="UNAVAILABLE")
        m.pop("model_regime", None)
    return m


def _stale(m, reason):
    return dict(m, status="stale", reason=reason, regime="UNAVAILABLE")


def _release_current(key, m, now, calendar):
    if calendar is None:
        return _stale(m, "release_calendar_invalid")
    if calendar.expired(now):
        return _stale(m, "release_calendar_expired")
    stamp = m.get("observed_at")
    if not isinstance(stamp, str) or not stamp:
        return missing("unavailable")
    try:
        observed = date.fromisoformat(stamp)
    except ValueError:
        return _stale(m, "release_calendar_missing")
    if observed > to_ny_time(now).date():
        return missing("unavailable")
    boundary_raw = m.get("next_release_at")
    try:
        boundary = datetime.fromisoformat(boundary_raw) if boundary_raw is not None else None
    except (TypeError, ValueError):
        return _stale(m, "release_calendar_missing")
    if boundary is not None and boundary.tzinfo is None:
        return _stale(m, "release_calendar_missing")
    if m.get("calendar_version") != calendar.version:
        return _stale(m, "release_calendar_changed")
    if key in catalog.MONTHLY_KEYS:
        try:
            expected, following = calendar.release_for(key, now)
        except ValueError as exc:
            return _stale(m, str(exc))
        if (m.get("reference_period") != expected.period.isoformat()
                or stamp != expected.release_date
                or boundary != (following.release_at if following else None)):
            return _stale(m, "release_overdue")
        return m
    if boundary is None:
        return _stale(m, "release_calendar_missing")
    if boundary <= now:
        return _stale(m, "release_overdue")
    if key in catalog.WEEKLY_KEYS:
        try:
            reference = date.fromisoformat(m.get("reference_period"))
            expected = calendar.weekly_next(key, reference)
            released = calendar.weekly_release(key, reference)
        except (TypeError, ValueError):
            return _stale(m, "release_calendar_missing")
        if expected != boundary or observed != released.date() or released > now:
            return _stale(m, "release_calendar_changed")
    return m


def _current(key, m, now, calendar=None):
    if key in ("gex", "flip"):
        return _current_spy(m, now)
    if key in catalog.RELEASE_KEYS:
        if m.get("status") != "fresh" or m.get("value") is None:
            return m
        return _release_current(key, m, now, calendar)
    if m.get("status") != "fresh" or m.get("value") is None:
        return m
    stamp = m.get("observed_at")
    if not isinstance(stamp, str) or not stamp:
        return missing("unavailable")
    latest = latest_completed_session_date(now)
    if key == "spread":
        m = dict(m, regime=markets.spread_regime(m["value"]))
    if key in ("vix", "vix3m", "ratio", "skew", "vvix") and len(stamp) != 10:
        valid = cboe.current_quote(now, stamp)
    elif len(stamp) == 10:
        valid = is_completed_baseline_fresh(stamp, now)
        if key in ("ivr", "breadth", "pc", "vix", "vix3m", "vvix", "ratio", "skew", "vrp", "hv20"):
            valid = valid and stamp == latest
    else:
        observed = datetime.fromisoformat(stamp)
        day = to_ny_time(observed).date().isoformat()
        valid = (observed.tzinfo is not None and timedelta(0) <= now-observed <= timedelta(hours=96)
                 and day in (latest, to_ny_time(now).date().isoformat()))
    return m if valid else dict(m, status="stale", reason="stale", regime="UNAVAILABLE")


def equity_update(db, now, summary):
    readings = {}
    pool = dict(summary, iv_series=SERIES)
    for key in ("ivr", "breadth"):
        value = pool.pop(key)
        if value is None:
            reason = pool.get("reason")
            if key == "breadth" and reason in {"missing_credentials", "insufficient_history", "rates_unavailable"}:
                # Public close coverage is independent of OPRA and the IV solver.
                reason = "insufficient_coverage"
            readings[key] = missing(reason or "insufficient_coverage")
            continue
        if key == "ivr":
            regime = "ELEVATED_IV" if value > 60 else "NEUTRAL" if value >= 40 else "SUBDUED_IV"
        else:
            regime = "BREADTH_EXPANSION" if value >= 60 else "NEUTRAL" if value >= 40 else "BREADTH_CONTRACTION"
        readings[key] = dict(value=value, regime=regime, source=pool["name"],
                             observed_at=pool["session"], status="fresh", reason=None)
    publish(db, now, readings, pool=pool)


def _curve(state, m):
    rates = state.get("rates", {})
    def spread(short):
        return round((rates["10Y"] - rates[short])*100, 1) if short in rates and "10Y" in rates else None
    return dict(asof=state.get("rate_asof"), rate_asof=state.get("rate_asof"), rates=rates,
                is_fallback=m["rate10"]["status"] != "fresh", spread_10y_2y_bps=spread("2Y"),
                spread_10y_3m_bps=spread("3M"), is_inverted=None if spread("2Y") is None else spread("2Y") < 0,
                is_inverted_10y_3m=None if spread("3M") is None else spread("3M") < 0)


def _legacy(state, m):
    def fb(k):
        return m[k]["status"] != "fresh"
    def val(k):
        return None if fb(k) else m[k]["value"]
    def regime(k):
        return "UNAVAILABLE" if fb(k) else m[k].get("regime")
    def quality(k):
        item = m[k]
        return dict(status=item["status"], source=item["source"], observed_at=item["observed_at"],
                    trusted=not fb(k))
    vix = dict(vix_spot=val("vix"), vix_3m=val("vix3m"), vix_ratio=val("ratio"), regime=regime("ratio"),
               asof=m["vix"]["observed_at"], is_fallback=fb("vix"), pc_ratio_10dma=val("pc"),
               pc_ratio_total=m["pc"].get("total") if not fb("pc") else None, pc_ratio_equity=None,
               is_extreme_fear=extreme_fear(m),
               quality={name:quality(key) for name,key in (("vix_spot","vix"),("vix_3m","vix3m"),
                        ("vix_ratio","ratio"),("pc_ratio_10dma","pc"))})
    skew = dict(skew_spot=val("skew"), risk_level=regime("skew"), asof=m["skew"]["observed_at"],
                observed_at=m["skew"]["observed_at"], retrieved_at=m["skew"].get("retrieved_at"),
                is_fallback=fb("skew"), change=m["skew"].get("change"), change_pct=m["skew"].get("change_pct"),
                quality=quality("skew"))
    vol = dict(vvix_spot=val("vvix"), vvix_change=m["vvix"].get("change"),
               vvix_change_pct=m["vvix"].get("change_pct"), vvix_regime=regime("vvix"),
               vvix_asof=m["vvix"]["observed_at"], quality={"vvix_spot":quality("vvix")},
               is_vvix_fallback=fb("vvix"), spy_hv20=val("hv20"), is_hv20_fallback=fb("hv20"),
               market_vrp=val("vrp"), market_vrp_regime=regime("vrp"), is_vrp_fallback=fb("vrp"),
               vrp_unavailable_reason=m["vrp"]["reason"], universe_median_iv_rank=val("ivr"),
               median_ivr_regime=regime("ivr"), is_ivr_fallback=fb("ivr"))
    dates = [m[k]["observed_at"] for k in ("hy","tips","move") if not fb(k)]
    liquidity = dict(hy_oas_bps=val("hy"), hy_oas_regime=regime("hy"), hy_oas_fallback=fb("hy"),
                     tips_10y_real_rate=val("tips"), tips_real_regime=regime("tips"), tips_fallback=fb("tips"),
                     move_index=val("move"), move_regime=regime("move"), move_fallback=fb("move"),
                     is_fallback=len(dates)<3, asof=min(dates, default=None))
    weak_coverage = m["gex"].get("coverage_limited") or m["flip"].get("coverage_limited")
    unknown_time = m["gex"].get("quote_time_unknown") or m["flip"].get("quote_time_unknown")
    gex_fallback = fb("gex") or bool(weak_coverage or unknown_time)
    breadth = dict(pct_above_50dma=val("breadth"), breadth_regime=regime("breadth"),
                   is_breadth_fallback=fb("breadth"), spy_net_gex_billions=val("gex"),
                   spy_gamma_regime="UNAVAILABLE" if gex_fallback else regime("gex"),
                   spy_zero_gamma_level=None if gex_fallback else val("flip"),
                   is_gex_fallback=gex_fallback,
                   spy_gex_quality=m["gex"].get("quality"), spy_gex_source=m["gex"]["source"],
                   spy_gex_fetched_at=m["gex"].get("fetched_at"),
                   spy_gex_observed_at=m["gex"].get("observed_at"))
    macro = dict(
        inflation=dict(breakeven_10y=val("be10"), breakeven_5y5y=val("be5y5y"),
                       cpi_yoy=val("cpi"), core_cpi_yoy=val("corecpi"),
                       pce_yoy=val("pce"), core_pce_yoy=val("corepce")),
        credit=dict(ig_oas_bps=val("igoas"), financial_conditions=val("nfci")),
        cross_asset=dict(dollar_index=val("dxy"), wti=val("wti"), gold=val("gold"),
                         copper=val("copper")),
        labor=dict(sahm=val("sahm"), unemployment_rate=val("unrate"),
                   initial_claims_thousands=val("claims"), nonfarm_payrolls_thousands=val("nfp")),
        policy=dict(effective_fed_funds_rate=val("ffr"), fed_balance_trillions=val("fedbal"),
                    reverse_repo_billions=val("rrp")),
        growth=dict(industrial_production_yoy=val("ip"), consumer_sentiment=val("sent")),
        valuation=dict(shiller_cape=val("cape"), equity_risk_premium=val("erp")),
        quality={key: quality(key) for key in catalog.NEW_KEYS},
    )
    return dict(yield_curve=_curve(state,m), vix_structure=vix, skew_index=skew,
                extended_macro=dict(tier1_volatility=vol, tier2_liquidity=liquidity,
                                    tier3_breadth=breadth, tier4_macro=macro))


def dashboard(root, now, mode="live"):
    state = example() if mode == "demo" else read(root, history_at=now)
    default = missing("offline" if mode == "offline" else "collecting")
    metrics = {key: state["metrics"].get(key, default) for key in KEYS}
    pool = state.get("pool", EMPTY_POOL)
    if mode != "demo":
        try:
            calendar = release_calendar.load()
        except (OSError, ValueError):
            calendar = None
        metrics = {key: _current(key, item, now, calendar) for key, item in metrics.items()}
        if calendar is not None and not calendar.expired(now):
            for key in catalog.MONTHLY_KEYS:
                if metrics[key].get("next_release_at"):
                    # Keep a missed/expired boundary visible; do not replace it
                    # with the following release and hide an overdue reading.
                    continue
                try:
                    _, following = calendar.release_for(key, now)
                except ValueError:
                    continue
                if following is not None:
                    metrics[key] = dict(metrics[key],
                                        next_release_at=following.release_at.isoformat())
        if metrics["ratio"]["status"] == "fresh" and not cboe.synchronized(now, metrics["vix"], metrics["vix3m"]):
            metrics["ratio"] = missing("quote_mismatch")
        if pool.get("iv_series") != SERIES and (
                pool.get("eligible") or pool.get("max_days") or metrics["ivr"].get("value") is not None):
            pool = dict(pool, eligible=0, max_days=0, reason="iv_method_changed")
            metrics["ivr"] = missing("iv_method_changed")
    return dict(schema_version=2, study=study.summarize(state.get("observations", []), now, outside=state.get("outside", 0)), timestamp=state.get("timestamp"), mode=mode,
                collector=collector_status(root, now) if mode == "live" else None, pool=pool, metrics=metrics, **_legacy(state,metrics))
