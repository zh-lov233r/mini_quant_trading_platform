"""Deterministic validation of native SRLab exports. No database writes."""
import csv
from datetime import date, datetime, timezone
import gzip
import math
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def records(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def timestamp_day(micros):
    return datetime.fromtimestamp(int(micros) / 1e6, timezone.utc).astimezone(NY).date()


def check_prefix(folder: Path, reference: str, truncated: str, cutoff: date):
    """Require identical daily ledgers, decisions and fills through the cutoff."""
    counts = {}
    for suffix, day in (
        (".csv", lambda r: date.fromisoformat(r["date"])),
        ("_signals.csv.gz", lambda r: timestamp_day(r["timestamp_us"])),
        ("_fills.csv", lambda r: date.fromordinal(int(r["execution_date_ordinal"]))),
    ):
        expected = [r for r in records(folder / (reference + suffix)) if day(r) <= cutoff]
        actual = list(records(folder / (truncated + suffix)))
        if suffix == ".csv" and not expected:
            raise ValueError("empty prefix")
        if actual != expected:
            raise ValueError(f"prefix mismatch {reference} {cutoff} {suffix}")
        counts[suffix] = len(expected)
    return counts


def check_universe(expected, actual):
    """Compare the complete coverage pool, before the per-session entry filter."""
    required = set(expected)
    present = set(actual)
    if not required or present != required or len(actual) != len(present):
        raise ValueError(f"universe mismatch: missing {sorted(required-present)}, extra {sorted(present-required)}")


def select_window(curves, calendar, year, *, years=3, max_drawdown=0.10, initial_cash=100000):
    """Only the preceding calendar years enter selection. Ties use the model ID."""
    first, last = date(year - years, 1, 1), date(year, 1, 1)
    days = [d for d in calendar if first <= d < last]
    if days != sorted(set(days)) or {d.year for d in days} != set(range(first.year, year)):
        raise ValueError("incomplete or unordered training calendar")
    prior = max((d for d in calendar if d < first), default=None)
    scores = {}
    for model, equity in curves.items():
        start = equity[prior] if prior else initial_cash
        peak, drawdown = start, 0.
        if not math.isfinite(start) or start <= 0:
            raise ValueError("invalid starting equity")
        for day in days:
            value = equity.get(day)
            if value is None or not math.isfinite(value) or value <= 0:
                raise ValueError(f"invalid equity {model} {day}")
            peak = max(peak, value)
            drawdown = max(drawdown, 1 - value / peak)
        scores[model] = dict(total=value / start - 1, drawdown=drawdown)
    eligible = [m for m in scores if scores[m]["drawdown"] <= max_drawdown + 1e-12]
    chosen = min(eligible, key=lambda m: (-scores[m]["total"], m), default=None)
    return dict(year=year, train_start=str(days[0]), train_end=str(days[-1]), model=chosen, scores=scores)
