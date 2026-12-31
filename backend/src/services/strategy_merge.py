"""Three-way merges compare saved snapshots, never today's defaults."""
from src.schemas.strategy_history import ConflictOut, PreviewOut
from src.services.strategy_registry import require_strategy_algorithm
from src.services.strategy_service import StrategyCreateConflictError


def ancestors(head, parents):
    seen, pending = set(), [head]
    while pending:
        node = pending.pop()
        if node not in seen:
            seen.add(node)
            pending.extend(parents[node])
    return seen


def merge_preview(versions, parents, target, source, choices=None):
    left = ancestors(target.id, parents)
    right = ancestors(source.id, parents)
    shared = left & right
    if not shared or source.id in left:
        raise StrategyCreateConflictError("no_common_version" if not shared else "already_merged")
    # Criss-cross merges can have two equally valid bases. Never guess between them.
    base_id = max(shared, key=lambda identity: versions[identity].version)
    if not shared.issubset(ancestors(base_id, parents)):
        raise StrategyCreateConflictError("ambiguous_merge_base")
    base = versions[base_id]
    fast_forward = base.id == target.id
    require_strategy_algorithm(source)
    if not fast_forward:
        for item in (target, base):
            require_strategy_algorithm(item)
            if item.strategy_type != source.strategy_type:
                raise StrategyCreateConflictError("incompatible_algorithms")
    conflicts = []
    missing = object()

    def combine(old, ours, theirs, path):
        if ours == theirs or old == theirs:
            return ours
        if old == ours:
            return theirs
        if all(isinstance(value, dict) for value in (old, ours, theirs)):
            result = {}
            for key in sorted(set(old) | set(ours) | set(theirs)):
                segment = key.replace("~", "~0").replace("/", "~1")
                value = combine(old.get(key, missing), ours.get(key, missing),
                                theirs.get(key, missing), path + "/" + segment)
                if value is not missing:
                    result[key] = value
            return result
        conflicts.append(ConflictOut(path=path, base=None if old is missing else old,
            ours=None if ours is missing else ours, theirs=None if theirs is missing else theirs))
        return theirs if choices and choices.get(path) == "theirs" else ours

    params = combine(base.params, target.params, source.params, "")
    if choices is not None and set(choices) != {conflict.path for conflict in conflicts}:
        raise ValueError("resolve_every_conflict")
    return PreviewOut(base_id=base_id, source_id=source.id, params=params,
                      conflicts=conflicts, fast_forward=fast_forward)
