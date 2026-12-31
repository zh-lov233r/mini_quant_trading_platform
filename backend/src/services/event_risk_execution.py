"""Frozen daily event-risk overlays; no strategy parameters or Paper execution change."""
from bisect import bisect_left
from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from src.models.tables import SignalMarketSession


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


class EventRiskPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["event-risk-v1"] = "event-risk-v1"
    entry_blackout_sessions: Literal[5] = 5
    resume_after_complete_sessions: Literal[2] = 2


def compile_event_risk(snapshot, sessions, policy):
    """Use only revisions public at the official close; retain unresolved blackouts."""
    policy = EventRiskPolicy.model_validate(policy).model_dump()
    if not snapshot["coverage"]["qualified"]:
        raise ValueError("event_coverage_incomplete")
    days = [date.fromisoformat(row["date"]) for row in sessions]
    closes = [datetime.fromisoformat(row["closes_at"]) for row in sessions]
    opens = [datetime.fromisoformat(row["opens_at"]) for row in sessions]
    start, end = map(date.fromisoformat, (snapshot["date_start"], snapshot["date_end"]))
    if days != sorted(set(days)) or not days or days[0] >= start or days[-1] <= end:
        raise ValueError("event_calendar_incomplete")
    if any(o.tzinfo is None or c.tzinfo is None or o >= c for o, c in zip(opens, closes)):
        raise ValueError("event_calendar_invalid")
    events = defaultdict(list)
    for revision in snapshot["events"]:
        if revision["event_type"] not in {"clinical_result", "regulatory_decision"}:
            continue
        published = datetime.fromisoformat(revision["source_published_at"])
        if published.tzinfo is None:
            raise ValueError("event_publication_timezone_required")
        events[(revision["instrument_id"], revision["event_id"])].append((published, revision))
    gates = defaultdict(lambda: {"ranges": [], "exit_position": False, "events": []})
    for (instrument, event_id), revisions in sorted(events.items()):
        revisions.sort(key=lambda item: (item[0], item[1]["revision"]))
        for index, day in enumerate(days):
            if not start <= day <= end:
                continue
            known = [(published, rev) for published, rev in revisions if published <= closes[index]]
            if not known:
                continue
            published, latest = known[-1]
            # A postponement is not evidence that a blackout has become safe.
            expected_dates = [date.fromisoformat(rev["earliest_date"]) for _, rev in known]
            earliest = min(expected_dates)
            if earliest > days[-1]:
                continue
            first = bisect_left(days, earliest) - policy["entry_blackout_sessions"]
            if first < 2:
                if earliest >= start:
                    raise ValueError("event_calendar_missing_lookback")
                first = 0  # An older unresolved window is already in force.
            stop = len(days)
            if latest["lifecycle"] in {"resolved", "cancelled"}:
                # Count complete sessions starting after publication, including early closes.
                complete_start = bisect_left(opens, published)
                stop = complete_start + policy["resume_after_complete_sessions"]
            if stop <= first:
                continue
            upper = days[stop].toordinal() if stop < len(days) else date.max.toordinal()
            lower = days[first].toordinal()
            if day.toordinal() >= upper or days[min(index + 1, len(days) - 1)].toordinal() < lower:
                # Exit signal is two closes before the blackout so its next-open fill precedes it.
                if index < first - 2 or day.toordinal() >= upper:
                    continue
            gate = gates[(day.toordinal(), instrument)]
            gate["ranges"].append([lower, upper])
            gate["exit_position"] |= index >= first - 2
            gate["events"].append({"event_id": event_id, "revision": latest["revision"],
                "source_published_at": latest["source_published_at"], "source_url": latest["source_url"]})
    rows = []
    for (ordinal, instrument), gate in sorted(gates.items()):
        index = bisect_left(days, date.fromordinal(ordinal))
        next_ordinal = days[index + 1].toordinal()
        rows.append({"date_ordinal": ordinal, "instrument_id": instrument,
            # Do not open a fresh position while existing positions are being cleared.
            "block_entry": (gate["exit_position"] and any(ordinal < a for a, _ in gate["ranges"]))
                or any(a <= next_ordinal < b for a, b in gate["ranges"]), **gate})
    return rows


def freeze_event_risk_context(db, instrument_ids, start, end, policy, *, market='US'):
    from src.event_risk.service import freeze_snapshot
    snapshot = freeze_snapshot(db, instrument_ids, start, end, require_coverage=True)
    lower, upper = start - timedelta(days=32), end + timedelta(days=32)
    calendar = list(db.scalars(select(SignalMarketSession).where(SignalMarketSession.market == market,
        SignalMarketSession.session_date.between(lower, upper)).order_by(SignalMarketSession.session_date)))
    if len(calendar) != (upper - lower).days + 1:
        raise ValueError("event_calendar_incomplete")
    sessions = [{"date": str(row.session_date), "opens_at": row.opens_at.isoformat(),
        "closes_at": row.closes_at.isoformat()} for row in calendar if row.is_open]
    context = {"policy": EventRiskPolicy.model_validate(policy).model_dump(), "snapshot": snapshot,
        "sessions": sessions}
    context["gates"] = compile_event_risk(snapshot, sessions, context["policy"])
    context["sha256"] = _hash(context)
    return context


def verify_event_risk_context(context, instrument_ids, start, end):
    if context["sha256"] != _hash({k: v for k, v in context.items() if k != "sha256"}):
        raise ValueError("event_context_fingerprint_mismatch")
    snapshot = context["snapshot"]
    from src.event_risk.service import digest
    if snapshot["sha256"] != digest({k: v for k, v in snapshot.items() if k != "sha256"}):
        raise ValueError("event_snapshot_fingerprint_mismatch")
    if (sorted(instrument_ids) != sorted(snapshot["instrument_ids"])
            or str(start) < snapshot["date_start"] or str(end) > snapshot["date_end"]):
        raise ValueError("event_context_scope_mismatch")
    if context["gates"] != compile_event_risk(snapshot, context["sessions"], context["policy"]):
        raise ValueError("event_context_gate_mismatch")


def require_current_event_snapshot(db, context):
    from src.event_risk.service import freeze_snapshot, EventRiskError
    saved = context['snapshot']
    current = freeze_snapshot(db, saved['instrument_ids'], date.fromisoformat(saved['date_start']),
        date.fromisoformat(saved['date_end']), require_coverage=True)
    if current['sha256'] != saved['sha256']:
        raise EventRiskError('event_inputs_changed', 'Event evidence or coverage changed after approval; approve a new snapshot')
