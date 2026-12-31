"""Market conditions at the signal close for optional native execution profiles."""
from datetime import date, timedelta
from math import isfinite, prod, sqrt
from statistics import pstdev

from src.services.backtest_benchmark_service import load_benchmark_input


def profile_regime(params):
    name = params.get("signal", {}).get("execution_profile", "off")
    if name == "off":
        return None
    regime = name.rsplit("_", 1)[-1]
    return None if regime == "always" else regime


def market_states(closes, start, end):
    prices = []
    days = {}
    for iso, price in closes:
        day = date.fromisoformat(iso)
        if day > end:
            break
        prices.append(price)
        if day < start:
            continue
        if len(prices) < 64:
            raise ValueError("Execution profile requires 63 prior SPY closes")
        change = price / prices[-64] - 1.
        recent = prices[-21:]
        volatility = pstdev((b - a) / a for a, b in zip(recent, recent[1:])) * sqrt(252)
        direction = "up" if change > .05 else "down" if change < -.05 else "range"
        days[iso] = (direction, "high" if volatility >= .25 else "normal")
    return days


def require_profile_us_instruments(db, instrument_ids):
    from sqlalchemy import select
    from src.models.tables import Instrument

    ids = set(instrument_ids)
    us_ids = set(db.scalars(select(Instrument.id).where(Instrument.id.in_(ids), Instrument.currency == "USD")))
    if ids != us_ids:
        raise ValueError("cross_market_filter_unsupported: SPY execution profiles require US instruments")


def load_profile_market(db, start, end):
    benchmark = load_benchmark_input(db, "SPY", start - timedelta(days=140), end)
    return market_states(benchmark["closes"], start, end)


def bind_profile_calendar(runtime, states, *, expected_days=()):
    regime = profile_regime(runtime["params"])
    if regime is None:
        return runtime
    if not states or any(day.isoformat() not in states for day in expected_days):
        raise ValueError("Execution profile is missing required SPY sessions")
    return {**runtime, "profile_signal_dates": [
        date.fromisoformat(iso).toordinal() for iso, conditions in states.items() if regime in conditions
    ]}


def freeze_paper_opening_basis(db, signals, day):
    """Store the signal close and ATR in the listed share unit for the subsequent broker quote."""
    from sqlalchemy import text
    entries = [event for event in signals if "opening_budget_basis" in event.metadata]
    if not entries:
        return
    closes = dict(db.execute(text("""
        SELECT instrument_id, close_u FROM eod_bars WHERE dt_ny=:day AND instrument_id=ANY(:ids)
    """), {"day": day, "ids": sorted({event.instrument_id for event in entries})}).all())
    for signal in entries:
        close = closes.get(signal.instrument_id)
        if close is None or not isfinite(close) or close <= 0:
            raise ValueError("Opening budget requires the unadjusted signal-day close")
        basis = signal.metadata["opening_budget_basis"]
        signal.metadata["opening_budget_basis"] = {"close": float(close), "atr": basis["atr"] * float(close) / basis["close"]}


def paper_opening_scale(db, asset, signal_day, opening_day, basis, price):
    import quant_kernel
    from src.services.corporate_action_service import SPLIT_TYPES, load_effective_actions
    actions = load_effective_actions(db, [asset], signal_day + timedelta(days=1), opening_day)
    ratio = prod(float(a["split_to"] / a["split_from"]) for a in actions if a["action_type"] in SPLIT_TYPES)
    return quant_kernel.opening_budget_scale(basis["close"] / ratio, basis["atr"] / ratio, price)
