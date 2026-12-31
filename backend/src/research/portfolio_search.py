"""Deterministic member selection and assignment on a frozen market."""
from copy import copy
from itertools import combinations
from math import comb
from dataclasses import replace
from collections import defaultdict

from src.services.portfolio_engine import Replay, reference_values, targets
from src.services.portfolio_metrics import portfolio_summary

from src.research.portfolio_schemas import PortfolioPlan

def member_candidates(plan):
    keys = [m.key for m in plan.members]
    yield keys
    for size in range(2, len(keys)):
        yield from combinations(keys, size)

def search_count(n):
    return sum(comb(n, k) for k in range(2,n+1))

def candidate_plan(plan, keys, cash, weighting, alternatives=(), tilt=None):
    variants={v["key"]:v for v in alternatives}
    originals={m.key:m for m in plan.members}
    members=[]
    for key in keys:
        variant=variants.get(key)
        member=originals[variant["parent_key"] if variant else key].model_copy()
        member.parameter_options=[]
        if variant:
            member.key=key
            member.strategy_overrides=member.strategy_overrides | variant["overrides"]
        members.append(member)
    if plan.distribution=="custom":
        total=sum(m.weight for m in members)
        for m in members:
            m.weight/=total
    payload=plan.model_dump() | dict(members=[m.model_dump() for m in members], search=False,
                                    cash_fraction=cash, weighting=weighting)
    candidate = PortfolioPlan.model_validate(payload)
    if tilt is not None:
        if tilt not in keys:
            raise ValueError("tilted member must belong to the candidate")
        adjusted = [w * (2 if m.key == tilt else 1) for m, w in
                    zip(candidate.members, candidate.policy().weights, strict=True)]
        candidate.distribution = "custom"
        total = sum(adjusted)
        for member, value in zip(candidate.members, adjusted, strict=True):
            member.weight = value / total
    return candidate

def candidate_market(market,plan):
    members={m.key:m for m in market.members}
    subset=copy(market)
    subset.members=[members[m.key] for m in plan.members]
    return subset

def neighbors(keys,alternatives):
    for i,key in enumerate(keys):
        for v in alternatives:
            if v["parent_key"]==key:
                yield [*keys[:i],v["key"],*keys[i+1:]]


WEIGHT_MODES = ("drift", "equal", "inverse", "market", "risk_budget", "combined")


def shortlist(entries, limit=5, *, explain=False):
    """Preserve non-dominated return, drawdown, Sharpe and tail candidates."""
    valid = [row for row in entries if row["metrics"].get("annual") is not None]
    active = [row for row in valid if row["metrics"].get("closed")]
    if explain:
        for row in entries:
            row["selection_reason"] = "unavailable"
        for row in valid:
            row["selection_reason"] = "no_closes"
    scored = []
    for row in active or valid:
        m = row["metrics"]
        scores = (m["annual"], -m["drawdown"], m["sharpe"] or 0., m["tail05"] or 0.)
        scored.append((scores, row))
    frontier = []
    for score, row in sorted(scored, key=lambda item: item[0], reverse=True):
        if any(all(a >= b for a, b in zip(other, score)) and other != score for other, _ in frontier):
            if explain:
                row["selection_reason"] = "dominated"
            continue
        if explain:
            row["selection_reason"] = "frontier"
        frontier.append((score, row))
    ordered = sorted(frontier, key=lambda item: -(item[0][0] + item[0][1]))
    if not ordered:
        return []
    # A balanced choice, then each distinct objective, then further balanced alternatives.
    extremes = [max(ordered, key=lambda item: item[0][i]) for i in range(4)]
    selected = []
    for _, row in [ordered[0], *extremes, *ordered]:
        if row not in selected:
            selected.append(row)
            if len(selected) == limit:
                break
    if explain:
        for row in selected:
            row["selection_reason"] = "shortlist"
    return selected


def upper_bound(n_members, n_options, folds=0):
    subsets = search_count(n_members)
    finalists = min(5, subsets)
    one = subsets + finalists * (len(WEIGHT_MODES) * 3 + n_options + n_members)
    return one + 1 + folds * (one + finalists + 1) + int(folds > 0)

def rolling_selection(market, plan, checkpoint, alternatives=(), saved=(), save_fold=None):
    """Rank members using two years, tune on the third, carry inventory into held-out years."""
    years = defaultdict(list)
    for i, day in enumerate(market.days):
        years[day.date.year].append(i)
    trained = {row["year"]: row for row in saved}
    decisions = []
    schedule = {}
    candidates = list(member_candidates(plan))
    for year, days in years.items():
        if year - 3 not in years or (year - 3 == plan.start.year and (plan.start.month, plan.start.day) > (1, 3)):
            continue
        start, validation, stop = years[year - 3][0], years[year - 1][0], days[0]

        def replay_settings(keys, cash, weighting, end, tilt=None):
            current = candidate_plan(plan, keys, cash, weighting, alternatives, tilt)
            subset = candidate_market(market, current)
            subset.days = subset.days[:end]
            policy = current.policy()
            reference = reference_values(subset, policy, checkpoint) if weighting in ("inverse", "risk_budget", "combined") else None
            return subset, policy, targets(subset, policy, reference)

        def evaluate(keys, cash, weighting, left, right, tilt=None):
            try:
                sub, policy, changes = replay_settings(keys, cash, weighting, right, tilt)
                policy = replace(policy, weights=changes.get(left, policy.weights))
                account = Replay(sub, policy, changes).run(left, right, checkpoint=checkpoint)
            except ValueError as exc:
                if not str(exc).startswith("unresolved delisting for "):
                    raise
                return dict(keys=list(keys), cash=cash, weighting=weighting, metrics={}, error=str(exc))
            return dict(keys=list(keys), cash=cash, weighting=weighting, tilt=tilt, metrics=portfolio_summary(account)["metrics"])

        decision = trained.get(year)
        if decision is None:
            first = [evaluate(keys, plan.cash_fraction, "drift", start, validation) for keys in candidates]
            finalists = shortlist(first)
            tuned = []
            for finalist in finalists:
                keys = finalist["keys"]
                for variant in [keys, *neighbors(keys, alternatives)]:
                    tuned.append(evaluate(variant, plan.cash_fraction, "drift", validation, stop))
            allocations = []
            for row in shortlist(tuned):
                for cash in sorted({0., .2, plan.cash_fraction}):
                    for weighting in WEIGHT_MODES:
                        allocations.append(evaluate(row["keys"], cash, weighting, validation, stop))
                for tilt in row["keys"]:
                    allocations.append(evaluate(row["keys"], plan.cash_fraction, "drift", validation, stop, tilt))
            selected = shortlist(allocations, 1)
            if not selected:
                raise ValueError(f"no evaluable rolling candidates for {year}")
            chosen = selected[0]
            decision = dict(year=year, trained_from=year-3, validated_on=year-1, keys=chosen["keys"],
                                  cash=chosen["cash"], weighting=chosen["weighting"], tilt=chosen["tilt"], validation_metrics=chosen["metrics"],
                                  screened=len(first), parameter_trials=len(tuned), allocation_trials=len(allocations),
                                  input_failures=sum("error" in row for row in [*first, *tuned, *allocations]))
            if save_fold:
                save_fold([*decisions, decision])
        decisions.append(decision)
        sub, policy, changes = replay_settings(decision["keys"], decision["cash"], decision["weighting"], days[-1] + 1, decision["tilt"])
        for i in days:
            if i != stop and i not in changes:
                continue
            values = changes.get(i, policy.weights)
            lookup = {member.key: w for member, w in zip(sub.members, values, strict=True)}
            schedule[i] = tuple(lookup.get(m.key, 0.) for m in market.members)
    if not decisions:
        return None
    start = min(schedule)
    policy = replace(plan.policy(), weights=schedule[start], weighting="drift", adjustment="natural",
                     year="retain" if plan.year == "reset" else plan.year)
    result = Replay(market, policy, schedule, detail=plan.persist=="full").run(start=start, checkpoint=checkpoint)
    return result, decisions

def search(market,plan,compute,progress,saved,alternatives=()):
    candidates=list(saved)
    seen={(tuple(c["keys"]),c["cash"],c["weighting"],c.get("tilt")):c for c in candidates}
    if len(candidates)!=len(seen):
        raise ValueError("duplicate saved candidate")
    total=upper_bound(len(plan.members),len(alternatives))
    def evaluate(keys,cash,weighting,tilt=None):
        key=(tuple(sorted(keys)),cash,weighting,tilt)
        if key in seen:return seen[key]
        current=candidate_plan(plan,keys,cash,weighting,alternatives,tilt)
        percent=60+int(38*len(candidates)/total)
        entry=dict(keys=[m.key for m in current.members],cash=cash,weighting=weighting,tilt=tilt,
                   weights=list(current.policy().weights),path=None,metrics={})
        try:
            result=compute(candidate_market(market,current),current,lambda _:progress(percent))
        except ValueError as exc:
            if not str(exc).startswith("unresolved delisting for "):
                raise
            entry["error"]=str(exc)
        else:
            summary=result["summary"]
            entry["path"]=summary["path"]
            entry["metrics"]={k:summary["metrics"].get(k) for k in
                ("annual","drawdown","sharpe","tail05","exposure","closed","turnover","win_rate","profit_factor")}
        candidates.append(entry)
        seen[key]=entry
        progress(percent,result={"candidates":list(candidates)})
        return entry
    first=[evaluate(keys,plan.cash_fraction,plan.weighting) for keys in member_candidates(plan)]
    finalists=shortlist(first)
    tuned=list(finalists)
    for entry in finalists:
        for keys in neighbors(entry["keys"],alternatives):
            tuned.append(evaluate(keys,plan.cash_fraction,plan.weighting))
    for entry in shortlist(tuned):
        for cash in sorted({0.,.2,plan.cash_fraction}):
            for weighting in WEIGHT_MODES:
                evaluate(entry["keys"],cash,weighting)
        for tilt in entry["keys"]:
            evaluate(entry["keys"],plan.cash_fraction,"drift",tilt)
    winners=shortlist(candidates,explain=True)
    for row in candidates:
        row["shortlisted"]=row in winners
    return candidates
