"""Event-weighted inference using shared calendar blocks, never iid event samples."""
import math
import numpy as np


def descriptive_statistics(events, definitions, directions):
    """All valid event labels, including overlaps; no resampling or inference."""
    values = {f"{key}:{direction}:{horizon}": [] for key in definitions for direction in directions
        for horizon in (1, 5, 10, 20, 40)}
    for event in events:
        for horizon, label in event['labels'].items():
            value = label.get('excess')
            if value is not None and math.isfinite(value):
                values[f"{event['definition_key']}:{event['direction']}:{horizon}"].append(value)
    return {key: {'count': len(items), 'mean': math.fsum(value / len(items) for value in items) if items else None,
        'median': float(np.median(items)) if items else None,
        'positive_fraction': sum(value > 0 for value in items) / len(items) if items else None}
        for key, items in values.items()}


def holm(p_values):
    """NA hypotheses retain their place in the approved comparison family."""
    ordered = sorted(p_values, key=lambda key: (1.0 if p_values[key] is None else p_values[key], key))
    adjusted = {}; previous = 0.0
    for rank, key in enumerate(ordered):
        value = 1.0 if p_values[key] is None else p_values[key]
        previous = min(1.0, max(previous, (len(ordered) - rank) * value))
        adjusted[key] = None if p_values[key] is None else previous
    return adjusted


def infer(events, sessions, definitions, directions, protocol, *, max_cells, cancel_check=lambda: False):
    """Labels are already computed and deduplicated on the real time line.

    Each calendar row contains the sum/count for every frozen hypothesis. A shared
    block draw preserves cross-sectional dependence and within-block overlap.
    """
    from src.research.service import ResearchError
    horizons = (1, 5, 10, 20, 40)
    family = [(key, direction, horizon) for key in definitions for direction in directions for horizon in horizons]
    descriptive = descriptive_statistics(events, definitions, directions)
    length = len(sessions); draws = protocol.replicates; block = protocol.block_length
    if draws * length * len(family) > max_cells:
        raise ResearchError("signal_statistics_budget", "The approved statistical computation budget is exhausted")
    index = {day: offset for offset, day in enumerate(sessions)}
    columns = {key: offset for offset, key in enumerate(family)}
    sums = np.zeros((length, len(family))); counts = np.zeros_like(sums)
    minima = np.full(len(family), np.inf); maxima = np.full(len(family), -np.inf)
    for event in events:
        if not event["included"]:
            continue
        for horizon in horizons:
            label = event["labels"][str(horizon)]
            if label.get("excess") is None:
                continue
            column = columns[(event["definition_key"], event["direction"], horizon)]
            row = index[event["origin_date"]]
            sums[row, column] += label["excess"]
            counts[row, column] += 1
            minima[column] = min(minima[column], label["excess"])
            maxima[column] = max(maxima[column], label["excess"])
    totals = counts.sum(axis=0)
    means = np.divide(sums.sum(axis=0), totals, out=np.full(len(family), np.nan), where=totals > 0)
    rows = []; eligible = []
    for column, (key, direction, horizon) in enumerate(family):
        occupied = sum(bool(counts[start:start + block, column].sum()) for start in range(0, length, block))
        reasons = []
        if totals[column] < 30: reasons.append("fewer_than_30_events")
        if length < 10 * block: reasons.append("fewer_than_10_calendar_blocks")
        if occupied < 10: reasons.append("fewer_than_10_event_bearing_blocks")
        # Check raw label spread before calendar prefix summation can introduce
        # artificial variation into a constant series at floating-point precision.
        scale = max(abs(minima[column]), abs(maxima[column]), np.finfo(float).tiny)
        if not reasons and maxima[column] - minima[column] <= 64 * np.finfo(float).eps * scale:
            reasons.append("empty_or_degenerate_resampling")
        rows.append({"key": f"{key}:{direction}:{horizon}", "definition_key": key, "direction": direction,
            "horizon": horizon, "primary": horizon == 20, "count": int(totals[column]), "event_bearing_blocks": occupied,
            "all_events": descriptive[f"{key}:{direction}:{horizon}"],
            "mean": float(means[column]) if totals[column] else None, "lower95": None, "upper95": None,
            "p_value": None, "adjusted_p_value": None, "rejected": False,
            "inference_status": "insufficient" if reasons else "computed", "reasons": reasons,
            "effect_direction": ("unavailable" if not totals[column] else "positive" if means[column] > 0 else "negative" if means[column] < 0 else "zero")})
        if not reasons: eligible.append(column)
    if eligible:
        # Prefix sums avoid allocating B x calendar x hypotheses; each draw uses
        # complete blocks and one final partial block, all with identical indices.
        s = np.vstack([np.zeros((1, len(eligible))), np.cumsum(sums[:, eligible], axis=0)])
        n = np.vstack([np.zeros((1, len(eligible))), np.cumsum(counts[:, eligible], axis=0)])
        block_count = math.ceil(length / block)
        widths = np.full(block_count, block); widths[-1] = length - (block_count - 1) * block
        rng = np.random.default_rng(protocol.seed)
        replicates = np.empty((draws, len(eligible)))
        for offset in range(0, draws, 64):
            if cancel_check(): raise ResearchError("signal_cancelled", "Signal study was cancelled")
            size = min(64, draws - offset)
            starts = rng.integers(0, length - block + 1, size=(size, block_count))
            ends = starts + widths
            numerator = (s[ends] - s[starts]).sum(axis=1)
            denominator = (n[ends] - n[starts]).sum(axis=1)
            replicates[offset:offset + size] = np.divide(numerator, denominator,
                out=np.full_like(numerator, np.nan), where=denominator > 0)
        for target, column in enumerate(eligible):
            row = rows[column]; values = replicates[:, target]
            scale = max(abs(means[column]), float(np.max(np.abs(values))), np.finfo(float).tiny)
            if not np.isfinite(values).all() or float(np.ptp(values)) <= 64 * np.finfo(float).eps * scale:
                row.update(inference_status="insufficient", reasons=["empty_or_degenerate_resampling"])
                continue
            delta = values - means[column]
            lo, hi = np.quantile(delta, [0.025, 0.975], method="linear")
            row["lower95"] = float(means[column] - hi); row["upper95"] = float(means[column] - lo)
            row["p_value"] = float((1 + np.count_nonzero(np.abs(delta) >= abs(means[column]))) / (draws + 1))
    corrected = holm({row["key"]: row["p_value"] for row in rows})
    for row in rows:
        row["adjusted_p_value"] = corrected[row["key"]]
        row["rejected"] = row["adjusted_p_value"] is not None and row["adjusted_p_value"] <= protocol.alpha
    return {"method": protocol.model_dump(), "confidence_interval": "pointwise_basic_95",
        "null_hypothesis": "mean_directional_benchmark_excess_equals_zero", "family_size": len(family),
        "calendar_sessions": length, "statistic_cells": draws * length * len(family), "hypotheses": rows,
        "limitations": ["approximate_weak_dependence_inference", "fixed_blocks_do_not_remove_regime_change",
            "minimum_sample_rules_are_operational_not_mathematical_guarantees"]}
