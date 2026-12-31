"""Prepare a common trading calendar and per-member native signal state."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from math import isfinite
from typing import Any

import numpy as np
import quant_kernel


@dataclass(slots=True)
class Day:
    ordinal: int
    period: int
    spy: float
    active: frozenset[int]
    quotes: dict[int, tuple[float, float, str]] = field(default_factory=dict)
    splits: dict[int, float] = field(default_factory=dict)
    settlements: dict[int, dict] = field(default_factory=dict)
    delisted: dict[int, int] = field(default_factory=dict)

    @property
    def date(self):
        return date.fromordinal(self.ordinal)


@dataclass(slots=True)
class Member:
    key: str
    kind: str
    caps: list[int]
    signals: Any
    priority: int = 0
    opening_profile: bool = False


class Market:
    def __init__(self):
        self.days: list[Day] = []
        self.members: list[Member] = []
        self.periods: list[tuple[int, int]] = []

    def add_period(self, chunks, closes, active):
        calendar = {date.fromisoformat(str(d)).toordinal(): float(value) for d, value in closes}
        if not calendar or len(calendar) != len(closes) or list(calendar) != sorted(calendar):
            raise ValueError("benchmark dates must be unique and increasing")
        first, last = min(calendar), max(calendar)
        if self.days and self.days[-1].ordinal >= first:
            raise ValueError("overlapping market periods")
        roster = frozenset(int(x) for x in active)
        if not roster or not all(isfinite(p) and p > 0 for p in calendar.values()):
            raise ValueError("invalid roster or benchmark")
        index = len(self.periods)
        self.periods.append((first, last))
        daily = {d: Day(d, index, v, roster) for d, v in calendar.items()}
        mergers = {}
        actions = {}
        for ds in chunks:
            data = ds.sidecar
            for merger in data.get("merger_settlements", []):
                key = int(merger["instrument_id"])
                price = float(merger["price"])
                component = float(merger.get("cash_component",0.))
                if not isfinite(price) or price <= 0 or not 0 <= component <= price:
                    raise ValueError("invalid merger consideration")
                if mergers.setdefault(key, merger) != merger:
                    raise ValueError("conflicting settlements")
            factors = {}
            for d, instrument, ratio in data.get("corporate_actions", []):
                day = d if isinstance(d, int) else date.fromisoformat(str(d)).toordinal()
                if not isfinite(ratio) or ratio <= 0:
                    raise ValueError("invalid share adjustment")
                key = (day, int(instrument))
                factors[key] = factors.get(key, 1.) * ratio
            for key, ratio in factors.items():
                if actions.setdefault(key, ratio) != ratio:
                    raise ValueError("conflicting share adjustments")
            a, b = ds.integers, ds.floats
            if a.ndim != 2 or a.shape[1] != 9 or b.shape != (len(a), 35):
                raise ValueError("unexpected prepared data columns")
            symbols = data["symbols"]
            if np.any(np.diff(a[:,3]) < 0):
                raise ValueError("market dates out of sequence")
            dates, start, counts = np.unique(a[:, 3], return_index=True, return_counts=True)
            for d, begin, n in zip(dates.tolist(), start.tolist(), counts.tolist(), strict=True):
                if d < first or d > last:
                    continue
                day = daily[d]
                segment = slice(begin, begin + n)
                if np.any(np.diff(a[segment,1])<=0):
                    raise ValueError("expected unique ascending instrument identities")
                for instrument, op, cl, symbol, listed, delist in zip(
                    a[segment, 1].tolist(), b[segment, 0].tolist(), b[segment, 3].tolist(),
                    a[segment, 4].tolist(), a[segment, 7].tolist(), a[segment, 8].tolist(), strict=True,
                ):
                    if d < listed:
                        continue
                    if instrument in day.quotes or not 0 <= symbol < len(symbols):
                        raise ValueError("ambiguous prepared market identity")
                    day.quotes[instrument] = (op if 0 < op < float("inf") else 0.,
                                              cl if 0 < cl < float("inf") else 0., symbols[symbol])
                    if delist > 0:
                        day.delisted[instrument] = delist
        for (d, instrument), factor in sorted(actions.items()):
            if first <= d <= last:
                day = next(day for day in daily.values() if day.ordinal >= d)
                day.splits[instrument] = day.splits.get(instrument, 1.) * factor
        for instrument, merger in mergers.items():
            d = date.fromisoformat(str(merger["date"])).toordinal()
            if first <= d <= last:
                daily[d].settlements[instrument] = merger
        if any(not day.quotes for day in daily.values()):
            raise ValueError("market calendar has a missing session")
        self.days.extend(daily.values())

    def add_member(self, key, runtimes, chunks_by_period, priority=0):
        if any(m.key == key for m in self.members):
            raise ValueError("duplicate portfolio member")
        tape = quant_kernel.PortfolioSignals()
        caps = []
        for (first, last), rt, chunks in zip(self.periods, runtimes, chunks_by_period, strict=True):
            tape.add_period(rt, list(chunks), first, last)
            caps.append(rt["params"]["risk"]["max_positions"])
        kind = runtimes[0]["strategy_type"]
        opening_profile = kind == "double_bottom" and any(
            rt["params"]["signal"].get("execution_profile") in ("joint_range", "joint_normal") for rt in runtimes
        )
        self.members.append(Member(key, kind, caps, tape, priority, opening_profile))
