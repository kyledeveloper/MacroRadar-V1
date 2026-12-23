"""Public projection of the latest complete publication, with freshness checked on every read."""
from datetime import datetime, timedelta

from .core.market_sessions import latest_completed_session_date, is_completed_baseline_fresh, to_ny_time
from .macro import extreme_fear
from .demo import ASOF, example
from .data.store import publish, read

KEYS = "rate10 spread vix vix3m ratio pc skew vvix hv20 vrp ivr hy tips move breadth gex flip".split()
EMPTY_POOL = dict(name="S&P 500", total=0, eligible=0, breadth_count=0, max_days=0,
                  required_days=90, session=None)


def missing(reason="collecting"):
    return dict(value=None, source="", observed_at=None, status="unavailable", reason=reason)


def _current(key, m, now):
    if m.get("status") != "fresh" or m.get("value") is None:
        return m
    stamp = m.get("observed_at")
    if not stamp:
        return missing("unavailable")
    latest = latest_completed_session_date(now)
    if len(stamp) == 10:
        valid = is_completed_baseline_fresh(stamp, now)
        if key in ("ivr", "breadth", "pc", "vix", "vix3m", "vvix", "ratio", "skew", "vrp", "hv20"):
            valid = valid and stamp == latest
    else:
        observed = datetime.fromisoformat(stamp)
        day = to_ny_time(observed).date().isoformat()
        valid = (observed.tzinfo is not None and timedelta(0) <= now-observed <= timedelta(hours=96)
                 and day in (latest, to_ny_time(now).date().isoformat()))
        if key in ("gex", "flip"):
            valid = valid and now-observed <= timedelta(minutes=45)
    return m if valid else dict(m, status="stale", reason="stale", regime="UNAVAILABLE")


def equity_update(db, now, summary):
    readings = {}
    pool = dict(summary)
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
        return round((rates["10Y"] - rates[short])*100, 1) if short in rates else None
    return dict(asof=state.get("rate_asof"), rate_asof=state.get("rate_asof"), rates=rates,
                is_fallback=m["rate10"]["status"] != "fresh", spread_10y_2y_bps=spread("2Y"),
                spread_10y_3m_bps=spread("3M"), is_inverted=any((spread(k) or 0) < 0 for k in ("2Y","3M")))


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
    breadth = dict(pct_above_50dma=val("breadth"), breadth_regime=regime("breadth"),
                   is_breadth_fallback=fb("breadth"), spy_net_gex_billions=val("gex"),
                   spy_gamma_regime=regime("gex"), spy_zero_gamma_level=val("flip") if not fb("gex") else None,
                   is_gex_fallback=fb("gex"))
    return dict(yield_curve=_curve(state,m), vix_structure=vix, skew_index=skew,
                extended_macro=dict(tier1_volatility=vol, tier2_liquidity=liquidity, tier3_breadth=breadth))


def dashboard(root, now, mode="live"):
    if mode == "demo":
        state, now = example(), ASOF
    else:
        state = read(root)
    default = missing("offline" if mode == "offline" else "collecting")
    metrics = {k:_current(k, state["metrics"].get(k,default), now) for k in KEYS}
    return dict(schema_version=2, timestamp=state.get("timestamp"), mode=mode,
                pool=state.get("pool",EMPTY_POOL), metrics=metrics, **_legacy(state,metrics))

