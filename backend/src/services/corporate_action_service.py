"""Resolve vendor observations once, identically for adjustment and execution.

Only ambiguous groups require stored review. A review is valid for its complete
source fingerprint, so new aliases and vendor corrections cannot inherit it.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from typing import Any, Mapping
from urllib.parse import urlsplit

from psycopg.rows import dict_row
from sqlalchemy import text
from sqlalchemy.orm import Session

SPLIT_TYPES = frozenset({"split", "reverse_split", "stock_dividend"})
SOURCE_FIELDS = (
    "id", "instrument_id", "action_type", "ex_date", "announcement_date", "record_date", "payable_date",
    "split_from", "split_to", "cash_amount", "currency", "vendor_source", "vendor_event_id", "vendor_payload",
)
PRELISTING_MULTICLASS = "prelisting_multiclass_recapitalization"
TICKER_REUSE_WRONG_SECURITY = "ticker_reuse_wrong_security"
SYMBOL_SCOPE_FIELDS = ('instrument_id', 'exchange', 'symbol', 'currency', 'valid_from', 'valid_to', 'is_primary')


class CorporateActionResolutionError(ValueError):
    def __init__(self, issues: list[dict]):
        self.issues = issues
        first = issues[0]
        super().__init__(f"{first['error_code']}: {len(issues)} corporate-action group(s) blocked; "
                         f"instrument={first.get('instrument_id')} date={first.get('ex_date')}")


def _json_value(value):
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"unsupported corporate-action value: {type(value).__name__}")


def canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_json_value, allow_nan=False)


def _day(value) -> date:
    return date.fromisoformat(value) if isinstance(value, str) else value


def action_family(action_type: str) -> str:
    return "split" if action_type in SPLIT_TYPES else action_type


def group_key(source: Mapping) -> tuple[int, date, str]:
    return int(source["instrument_id"]), _day(source["ex_date"]), action_family(source["action_type"])


def source_fingerprint(sources: list[Mapping]) -> str:
    observations = [{name: source.get(name) for name in SOURCE_FIELDS}
                    for source in sorted(sources, key=lambda item: int(item["id"]))]
    return sha256(canonical_json(observations).encode()).hexdigest()


def symbol_history_fingerprint(intervals: list[Mapping]) -> str:
    semantic = [{name: item[name] for name in SYMBOL_SCOPE_FIELDS} for item in intervals]
    semantic.sort(key=lambda item: (item['instrument_id'], item['exchange'], item['symbol'], item['valid_from']))
    return sha256(canonical_json(semantic).encode()).hexdigest()


def reuse_review_fingerprint(raw: str, history: str) -> str:
    """Append an immutable review for one source group and one primary history."""
    return sha256(canonical_json([TICKER_REUSE_WRONG_SECURITY, raw, history]).encode()).hexdigest()


def _positive_decimal(value, *, allow_zero=False) -> Decimal:
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("economic amount must be a decimal") from exc
    if not result.is_finite() or result < 0 or (not allow_zero and result == 0):
        raise ValueError("economic amount must be finite and positive")
    return result


def _economic_action(item: Mapping, key: tuple[int, date, str], source_ids: list[int]) -> dict:
    kind = item.get("action_type")
    if kind not in (*SPLIT_TYPES, "cash_dividend") or action_family(kind) != key[2]:
        raise ValueError("canonical action must retain its group family")
    currency = item.get("currency")
    if not isinstance(currency, str) or len(currency) != 3 or currency != currency.upper():
        raise ValueError("currency must be a three-letter uppercase code")
    result = dict(instrument_id=key[0], ex_date=key[1], action_type=kind, currency=currency,
                  source_ids=sorted(source_ids), split_from=None, split_to=None, cash_amount=None)
    if kind in SPLIT_TYPES:
        result.update(split_from=_positive_decimal(item.get("split_from")),
                      split_to=_positive_decimal(item.get("split_to")))
    else:
        result["cash_amount"] = _positive_decimal(item.get("cash_amount"), allow_zero=True)
    return result


def _validate_prelisting_applicability(resolution, sources, context):
    scope = resolution["evidence"]["applicability"]
    if not isinstance(scope, dict) or scope.get("kind") != PRELISTING_MULTICLASS:
        raise ValueError("Empty canonical actions require a typed prelisting multiclass disposition")
    fields = {'kind', 'source_ids', 'instrument_id', 'share_class_figi', 'cik', 'security_class',
              'economic_date', 'listed_from', 'old_shares', 'class_a_shares', 'class_b_shares',
              'economic_reference', 'listing_reference'}
    if set(scope) != fields:
        raise ValueError("The prelisting disposition has missing or unsupported typed fields")
    expected = sorted(int(source["id"]) for source in sources)
    ids = scope.get("source_ids")
    if (not isinstance(ids, list) or any(type(value) is not int for value in ids)
            or sorted(ids) != expected):
        raise ValueError("The prelisting disposition must partition every source identity exactly once")
    identity = resolution["instrument_id"]
    if (type(scope.get("instrument_id")) is not int or scope["instrument_id"] != int(identity)
            or scope.get("security_class") != "A" or resolution["action_family"] != "split"):
        raise ValueError("The prelisting disposition must identify this listed Class A security")
    figi, cik = scope.get("share_class_figi"), scope.get("cik")
    if (not isinstance(figi, str) or not re.fullmatch(r"BBG[A-Z0-9]{9}", figi)
            or not isinstance(cik, str) or not re.fullmatch(r"[0-9]{10}", cik)):
        raise ValueError("The prelisting disposition requires an exact share-class FIGI and CIK")
    economic_date, listed_from = _day(scope["economic_date"]), _day(scope["listed_from"])
    if not economic_date < listed_from or _day(resolution["ex_date"]) != listed_from:
        raise ValueError("The economic recapitalization must precede the reviewed listing boundary")
    for field in ("economic_reference", "listing_reference"):
        reference = scope.get(field)
        if not isinstance(reference, str) or reference not in resolution["evidence"]["references"]:
            raise ValueError("The economic date and listing boundary require separate retained SEC references")
        url = urlsplit(reference)
        if (url.scheme != "https" or url.netloc not in {"www.sec.gov", "sec.gov"}
                or url.query or url.fragment
                or not re.fullmatch(rf"/Archives/edgar/data/{int(cik)}/[0-9]{{18}}/[^/]+\.(htm|html|txt)", url.path)):
            raise ValueError("The prelisting references must identify this issuer's SEC filings")
    if scope['economic_reference'] == scope['listing_reference']:
        raise ValueError("Retain separate SEC evidence for the economic event and actual listing")
    old, class_a, class_b = (_positive_decimal(scope.get(field))
                             for field in ("old_shares", "class_a_shares", "class_b_shares"))
    if old <= class_a:
        raise ValueError("The reviewed legacy component must be a reverse split")
    kinds = set()
    for source in sources:
        kind = source["action_type"]
        ratio = _positive_decimal(source["split_from"]) / _positive_decimal(source["split_to"])
        expected_ratio = {"reverse_split": old / class_a, "stock_dividend": class_a / (class_a + class_b)}
        if kind not in expected_ratio or ratio != expected_ratio[kind]:
            raise ValueError("Vendor components must match the reviewed legacy multiclass entitlements")
        kinds.add(kind)
    if kinds != {"reverse_split", "stock_dividend"}:
        raise ValueError("A prelisting multiclass disposition requires both recapitalization components")
    if context is None:
        raise ValueError("Prelisting applicability requires live security and stored-price context")
    if (context["share_class_figi"] != figi or context["cik"] != cik
            or context["share_class"] not in {None, "A"}):
        raise ValueError("The live security identity differs from the reviewed listed Class A")
    first = context["first_observation"]
    if first is None or first < listed_from:
        raise ValueError("Stored prelisting prices or missing price history invalidate Class A applicability")
    start, end = context["position_start"], context["position_end"]
    if (context.get('position_context_required') and start is None
            or (start is None) != (end is None)
            or (start is not None and (start < listed_from or end < start))):
        raise ValueError("Legacy holding/execution ranges are unsupported by listed Class A applicability")
    return scope


def _validate_ticker_reuse_applicability(resolution, sources, context):
    scope = resolution['evidence']['applicability']
    fields = {'kind', 'source_ids', 'instrument_id', 'share_class_figi', 'cik', 'source_ticker',
              'predecessor_ticker', 'successor_ticker', 'marketplace_effective_on', 'foreign_security_name',
              'foreign_market', 'supported_domain', 'reuse_reference', 'merger_reference', 'symbol_history_fingerprint'}
    if not isinstance(scope, dict) or set(scope) != fields or scope['kind'] != TICKER_REUSE_WRONG_SECURITY:
        raise ValueError('Ticker reuse requires the complete typed wrong-security disposition')
    ids = scope['source_ids']
    if (not isinstance(ids, list) or any(type(value) is not int for value in ids)
            or sorted(ids) != sorted(int(item['id']) for item in sources)):
        raise ValueError('The wrong-security disposition must partition every source identity exactly once')
    if (type(scope['instrument_id']) is not int or scope['instrument_id'] != int(resolution['instrument_id'])
            or resolution['action_family'] != 'cash_dividend'):
        raise ValueError('Ticker-reuse applicability supports this reviewed cash-dividend group only')
    figi, cik = scope['share_class_figi'], scope['cik']
    if (not isinstance(figi, str) or not re.fullmatch(r'BBG[A-Z0-9]{9}', figi)
            or not isinstance(cik, str) or not re.fullmatch(r'[0-9]{10}', cik)):
        raise ValueError('Ticker reuse requires an exact current share-class FIGI and CIK')
    for field in ('source_ticker', 'predecessor_ticker', 'successor_ticker'):
        if not isinstance(scope[field], str) or not re.fullmatch(r'[A-Z][A-Z0-9.]{0,14}', scope[field]):
            raise ValueError('Ticker-reuse identities require exact uppercase symbols')
    if scope['source_ticker'] != scope['successor_ticker'] or scope['predecessor_ticker'] == scope['successor_ticker']:
        raise ValueError('The reused symbol must differ from the Nasdaq predecessor')
    if (scope['foreign_market'] != 'OTC' or any(not isinstance(scope[field], str) or not scope[field].strip()
            for field in ('foreign_security_name', 'supported_domain'))):
        raise ValueError('Retain the foreign OTC identity and the supported Nasdaq history explicitly')
    boundary = _day(scope['marketplace_effective_on'])
    for item in sources:
        if (item['action_type'] != 'cash_dividend' or item['currency'] != 'USD'
                or not isinstance(item.get('vendor_payload'), dict)
                or item['vendor_payload'].get('ticker') != scope['source_ticker']
                or _day(item['ex_date']) >= boundary):
            raise ValueError('Every source must be the foreign ticker cash event strictly before symbol reuse')
        _positive_decimal(item['cash_amount'])
    for field in ('reuse_reference', 'merger_reference'):
        if scope[field] not in resolution['evidence']['references']:
            raise ValueError('Retain the Nasdaq reuse notice and issuer SEC evidence in references')
    reuse, merger = urlsplit(scope['reuse_reference']), urlsplit(scope['merger_reference'])
    if (reuse.scheme != 'https' or reuse.netloc != 'www.nasdaqtrader.com'
            or reuse.path != '/TraderNews.aspx' or reuse.fragment
            or not re.fullmatch(r'id=dn[0-9]{4}-[0-9]+', reuse.query)):
        raise ValueError('Symbol reuse requires an explicit Nasdaq data technical notice')
    if (merger.scheme != 'https' or merger.netloc not in {'www.sec.gov', 'sec.gov'}
            or merger.query or merger.fragment
            or not re.fullmatch(rf'/Archives/edgar/data/{int(cik)}/[0-9]{{18}}/[^/]+\.(htm|html|txt)', merger.path)):
        raise ValueError('The merger reference must identify the current issuer SEC filing')
    if context is None:
        raise ValueError('Ticker reuse requires live security, price and primary-symbol context')
    if (context['share_class_figi'] != figi or context['cik'] != cik or context['exchange'] != 'XNAS'
            or context['ticker_canonical'] != scope['successor_ticker'] or context['share_class'] not in {None, 'A'}):
        raise ValueError('The current Nasdaq security identity differs from the reviewed symbol-reuse chain')
    primary = context['primary_intervals']
    own = [item for item in primary if item['instrument_id'] == scope['instrument_id']]
    predecessor = [item for item in own if item['symbol'] == scope['predecessor_ticker']]
    successor = [item for item in own if item['symbol'] == scope['successor_ticker']]
    if (len(own) != 2 or len(predecessor) != 1 or len(successor) != 1
            or any(item['exchange'] != 'XNAS' or item['currency'] != 'USD' for item in own)
            or predecessor[0]['valid_to'] != boundary - timedelta(days=1)
            or successor[0]['valid_from'] != boundary or successor[0]['valid_to'] is not None):
        raise ValueError('Correct the live primary predecessor/successor intervals before reviewing foreign sources')
    if (not isinstance(scope['symbol_history_fingerprint'], str)
            or not re.fullmatch(r'[a-f0-9]{64}', scope['symbol_history_fingerprint'])
            or scope['symbol_history_fingerprint'] != symbol_history_fingerprint(primary)):
        raise ValueError('The reviewed primary symbol-history scope changed')
    first = context['first_observation']
    if first is None or first < predecessor[0]['valid_from']:
        raise ValueError('The stored price history is outside the reviewed Nasdaq predecessor domain')
    for day, symbol in [(_day(item['ex_date']), scope['predecessor_ticker']) for item in sources] + [(boundary, scope['successor_ticker'])]:
        active = [item for item in primary if item['symbol'] == symbol and item['valid_from'] <= day
                  and (item['valid_to'] is None or day <= item['valid_to'])]
        if len(active) != 1 or active[0]['instrument_id'] != scope['instrument_id']:
            raise ValueError('The reviewed Nasdaq symbol is not uniquely primary at the event/reuse date')
    start, end = context['position_start'], context['position_end']
    if (context.get('position_context_required') and start is None or (start is None) != (end is None)
            or start is not None and (start < predecessor[0]['valid_from'] or end < start)):
        raise ValueError('Raw execution requires a complete window within the reviewed Nasdaq security history')
    return scope


def validate_resolution(resolution: Mapping, sources: list[Mapping], *, applicability_context=None) -> list[dict]:
    """Validate a reviewed partition; each source belongs to exactly one economic event."""
    key = group_key(sources[0])
    if (int(resolution["instrument_id"]), _day(resolution["ex_date"]), resolution["action_family"]) != key:
        raise ValueError("resolution group differs from source group")
    expected = source_fingerprint(sources)
    evidence = resolution.get("evidence")
    if isinstance(evidence, dict) and "reassessed_source" in evidence:
        scope = evidence.get("applicability")
        if (evidence["reassessed_source"] != expected or not isinstance(scope, dict)
                or scope.get("kind") != TICKER_REUSE_WRONG_SECURITY):
            raise ValueError("Reassessment requires the original ticker reuse source group")
        expected = reuse_review_fingerprint(expected, scope.get("symbol_history_fingerprint"))
    if resolution.get("source_fingerprint") != expected:
        raise ValueError("source fingerprint changed; review the current complete group")
    reviewer = resolution.get("reviewed_by")
    if not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 200:
        raise ValueError("reviewed_by must identify the reviewer")
    if (not isinstance(evidence, dict) or not isinstance(evidence.get("reason"), str)
            or not evidence["reason"].strip() or not isinstance(evidence.get("references"), list)
            or not evidence["references"]
            or any(not isinstance(item, str) or not item.strip() for item in evidence["references"])):
        raise ValueError("evidence requires a reason and non-empty source references")
    decisions = resolution.get("canonical_actions")
    if decisions == [] and evidence.get("applicability") is not None:
        scope = evidence['applicability']
        if isinstance(scope, dict) and scope.get('kind') == TICKER_REUSE_WRONG_SECURITY:
            _validate_ticker_reuse_applicability(resolution, sources, applicability_context)
        else:
            _validate_prelisting_applicability(resolution, sources, applicability_context)
        return []
    if evidence.get("applicability") is not None:
        raise ValueError("An applicability disposition cannot fabricate executable canonical actions")
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("canonical_actions must contain at least one economic event")
    expected = sorted(int(source["id"]) for source in sources)
    assigned = []
    actions = []
    for decision in decisions:
        ids = decision.get("source_ids")
        if not isinstance(ids, list) or not ids or any(type(value) is not int or value <= 0 for value in ids):
            raise ValueError("source_ids must be a non-empty list of positive integer identities")
        assigned.extend(ids)
        actions.append(_economic_action(decision, key, ids))
    if sorted(assigned) != expected:
        raise ValueError("canonical events must partition every source identity exactly once")
    return sorted(actions, key=lambda item: tuple(item["source_ids"]))


def analyze_corporate_actions(sources: list[Mapping], resolutions: list[Mapping], *, applicability_context=None) -> dict:
    grouped: dict[tuple, list[Mapping]] = defaultdict(list)
    reviewed: dict[tuple, dict[str, Mapping]] = defaultdict(dict)
    for item in sources:
        if item["action_type"] in (*SPLIT_TYPES, "cash_dividend"):
            grouped[group_key(item)].append(item)
    for item in resolutions:
        key = int(item["instrument_id"]), _day(item["ex_date"]), item["action_family"]
        reviewed[key][item["source_fingerprint"]] = item
    for key, reviews in reviewed.items():
        context = (applicability_context or {}).get(key[0], {})
        if key not in grouped or not context.get("primary_intervals"):
            continue
        raw = source_fingerprint(grouped[key])
        original = reviews.get(raw)
        scope = (original.get("evidence") or {}).get("applicability") if original else None
        if isinstance(scope, dict) and scope.get("kind") == TICKER_REUSE_WRONG_SECURITY:
            history = symbol_history_fingerprint(context["primary_intervals"])
            revision = reviews.get(reuse_review_fingerprint(raw, history))
            if revision is not None:
                reviews[raw] = revision
    # Conflicting stock-dividend alternatives with cash may describe one election.
    # Bind both families, including a singleton/unequal cash observation, together.
    joint_days = {key[:2] for key, reviews in reviewed.items()
                  if any(isinstance(item.get("evidence"), dict) and item["evidence"].get("joint_source_fingerprint")
                         for item in reviews.values())}
    for key, observations in grouped.items():
        if key[2] != "split" or (*key[:2], "cash_dividend") not in grouped:
            continue
        try:
            ratios = {_positive_decimal(item["split_to"]) / _positive_decimal(item["split_from"])
                      for item in observations if item["action_type"] == "stock_dividend"}
        except ValueError:
            continue  # The ordinary source-validation gate reports invalid ratios below.
        if len(ratios) > 1:
            joint_days.add(key[:2])
    joint_errors = {}
    for day in joint_days:
        keys = [(*day, family) for family in ("split", "cash_dividend")]
        observations = [item for key in keys for item in grouped.get(key, [])]
        fingerprint = source_fingerprint(observations)
        pair = [reviewed[key].get(source_fingerprint(grouped.get(key, []))) for key in keys]
        if any(item is None for item in pair):
            stale = any(item is None and reviewed[key] for item, key in zip(pair, keys))
            joint_errors[day] = ("corporate_action_joint_resolution_stale" if stale else "corporate_action_joint_resolution_required",
                                 "Review both stock and cash families under one explicit election policy")
        elif any(not isinstance(item.get("evidence"), dict)
                 or item["evidence"].get("joint_source_fingerprint") != fingerprint for item in pair):
            joint_errors[day] = ("corporate_action_joint_resolution_stale",
                                 "Combined stock/cash sources changed or lack a shared review fingerprint")
        else:
            policies = [item["evidence"] for item in pair]
            try:
                for evidence in policies:
                    date.fromisoformat(evidence["policy_authorized_on"])
                if (any(evidence.get("policy") != "cash_election" for evidence in policies)
                        or policies[0]["policy_authorized_on"] != policies[1]["policy_authorized_on"]):
                    raise ValueError("inconsistent election policy")
                for item, key in zip(pair, keys):
                    validate_resolution(item, grouped[key])
            except (KeyError, TypeError, ValueError):
                joint_errors[day] = ("corporate_action_joint_resolution_invalid",
                                     "Both families need valid canonical events and the same authorized cash-election policy/date")
    issues, groups, actions, unsupported_legacy, reviewed_out_of_scope = [], [], [], [], []
    verified_reuses = {}
    for key, reviews in reviewed.items():
        current = reviews.get(source_fingerprint(grouped[key])) if key in grouped else None
        scope = (current.get('evidence') or {}).get('applicability') if current else None
        if isinstance(scope, dict) and scope.get('kind') == TICKER_REUSE_WRONG_SECURITY:
            try:
                validate_resolution(current, grouped[key], applicability_context=(applicability_context or {}).get(key[0]))
            except (KeyError, TypeError, ValueError):
                continue  # The reviewed group's ordinary validation reports this failure below.
            verified_reuses[(key[0], scope['source_ticker'])] = _day(scope['marketplace_effective_on'])
    moved_source_ids = set()
    for key, reviews in reviewed.items():
        current_fingerprint = source_fingerprint(grouped[key]) if key in grouped else None
        for item in reviews.values():
            scope = (item.get('evidence') or {}).get('applicability')
            if scope is not None and current_fingerprint not in reviews:
                issues.append(dict(instrument_id=key[0], ex_date=key[1].isoformat(), action_family=key[2],
                    source_fingerprint=item['source_fingerprint'], error_code='corporate_action_resolution_stale',
                    message='The reviewed applicability source group changed, moved or disappeared'))
                if isinstance(scope, dict) and isinstance(scope.get('source_ids'), list):
                    moved_source_ids.update(value for value in scope['source_ids'] if type(value) is int)
    for key, observations in sorted(grouped.items()):
        fingerprint = source_fingerprint(observations)
        identity = dict(instrument_id=key[0], ex_date=key[1].isoformat(), action_family=key[2],
                        source_fingerprint=fingerprint, source_ids=sorted(int(s["id"]) for s in observations))
        if any(source['id'] in moved_source_ids for source in observations):
            groups.append(dict(identity, sources=observations, status='stale'))
            continue
        if key[:2] in joint_errors:
            code, message = joint_errors[key[:2]]
            issues.append(dict(identity, error_code=code, message=message))
            groups.append(dict(identity, sources=observations, status="joint_review_required"))
            continue
        current = reviewed[key].get(fingerprint)
        if current is not None:
            try:
                context = (applicability_context or {}).get(key[0])
                resolved = validate_resolution(current, observations, applicability_context=context)
            except (KeyError, TypeError, ValueError) as exc:
                issues.append(dict(identity, error_code="corporate_action_invalid_resolution", message=str(exc)))
                groups.append(dict(identity, sources=observations, status="invalid_resolution"))
                continue
            actions.extend(resolved)
            scope = current["evidence"].get("applicability")
            status = 'resolved'
            if scope is not None and scope['kind'] == TICKER_REUSE_WRONG_SECURITY:
                audit = dict(identity, applicability=scope, reason=TICKER_REUSE_WRONG_SECURITY,
                    supported_domain=scope['supported_domain'], first_observation=context['first_observation'],
                    symbol_history_fingerprint=symbol_history_fingerprint(context['primary_intervals']))
                unsupported_legacy.append(audit)
                reviewed_out_of_scope.append(audit)
                status = 'reviewed_out_of_scope'
            elif scope is not None:
                unsupported_legacy.append(dict(identity, applicability=scope,
                    supported_domain="stored_listed_class_a_fa_ba",
                    master_listed_at_conflict=context["listed_at"] != _day(scope["listed_from"]),
                    master_listed_at=context["listed_at"], first_observation=context["first_observation"]))
                status = 'not_applicable_to_listed_class_a'
            groups.append(dict(identity, sources=observations, status=status, canonical_actions=resolved))
            continue
        unreviewed_foreign = any(isinstance(item.get('vendor_payload'), dict)
            and isinstance(item['vendor_payload'].get('ticker'), str)
            and (key[0], item['vendor_payload']['ticker']) in verified_reuses
            and key[1] < verified_reuses[(key[0], item['vendor_payload']['ticker'])] for item in observations)
        if unreviewed_foreign:
            issues.append(dict(identity, error_code='corporate_action_resolution_required',
                message='Review this new source group against the established ticker-reuse boundary'))
            groups.append(dict(identity, sources=observations, status='unresolved'))
            continue
        try:
            raw_actions = [_economic_action(item, key, [int(item["id"])]) for item in observations]
        except ValueError as exc:
            issues.append(dict(identity, error_code="corporate_action_invalid_source", message=str(exc)))
            groups.append(dict(identity, sources=observations, status="invalid"))
            continue
        # Same-day independent dividends remain additive. Equal cash economics require review.
        cash_keys = [(item["cash_amount"], item["currency"]) for item in raw_actions]
        suspicious = len(observations) > 1 and (key[2] == "split" or len(set(cash_keys)) < len(cash_keys))
        if suspicious or reviewed[key]:
            code = "corporate_action_resolution_stale" if reviewed[key] else "corporate_action_resolution_required"
            issues.append(dict(identity, error_code=code, message="Review all current sources before calculation"))
            groups.append(dict(identity, sources=observations, status="stale" if reviewed[key] else "unresolved"))
        else:
            actions.extend(raw_actions)
    actions.sort(key=lambda item: (item["ex_date"], item["instrument_id"], item["action_type"], tuple(item["source_ids"])))
    return dict(actions=actions, issues=issues, groups=groups, source_count=len(sources),
                economic_action_count=len(actions), unsupported_legacy=unsupported_legacy,
                reviewed_out_of_scope=reviewed_out_of_scope)


def resolve_corporate_actions(sources: list[Mapping], resolutions: list[Mapping], *, applicability_context=None) -> list[dict]:
    report = analyze_corporate_actions(sources, resolutions, applicability_context=applicability_context)
    if report["issues"]:
        raise CorporateActionResolutionError(report["issues"])
    return report["actions"]


def _rows(db, query, parameters):
    if isinstance(db, Session):
        return [dict(row) for row in db.execute(text(query), parameters).mappings()]
    with db.cursor(row_factory=dict_row) as cursor:
        cursor.execute(query, parameters)
        return cursor.fetchall()


def load_applicability_context(db, resolutions, *, position_start=None, position_end=None,
                               position_instrument_ids=None, require_position_context=False):
    """Read the live listed-security domain; never infer listing from vendor metadata."""
    identities = sorted({int(item["instrument_id"]) for item in resolutions
                         if isinstance(item.get("evidence"), dict)
                         and item["evidence"].get("applicability") is not None})
    if not identities:
        return {}
    marker = ':instrument_ids' if isinstance(db, Session) else '%(instrument_ids)s'
    records = _rows(db, 'SELECT i.id, i.share_class_figi, i.cik, i.share_class, i.listed_at, i.exchange, i.ticker_canonical, '
        '(SELECT min(b.dt_ny) FROM eod_bars b WHERE b.instrument_id=i.id) AS first_observation '
        f'FROM instruments i WHERE i.id = ANY({marker})', {'instrument_ids': identities})
    context = {item['id']: {**item,
        'position_context_required': require_position_context or (
            position_instrument_ids is not None and item['id'] in position_instrument_ids),
        'position_start': position_start if position_instrument_ids is None or item['id'] in position_instrument_ids else None,
        'position_end': position_end if position_instrument_ids is None or item['id'] in position_instrument_ids else None}
        for item in records}
    reuse = [item['evidence']['applicability'] for item in resolutions
             if isinstance(item.get('evidence'), dict) and isinstance(item['evidence'].get('applicability'), dict)
             and item['evidence']['applicability'].get('kind') == TICKER_REUSE_WRONG_SECURITY
             and type(item['evidence']['applicability'].get('instrument_id')) is int
             and all(isinstance(item['evidence']['applicability'].get(name), str)
                     for name in ('predecessor_ticker', 'successor_ticker'))]
    if reuse:
        scope_ids = sorted({item['instrument_id'] for item in reuse})
        symbols = sorted({item[name] for item in reuse for name in ('predecessor_ticker', 'successor_ticker')})
        id_marker = ':scope_ids' if isinstance(db, Session) else '%(scope_ids)s'
        symbol_marker = ':symbols' if isinstance(db, Session) else '%(symbols)s'
        primary = _rows(db, 'SELECT ' + ','.join(SYMBOL_SCOPE_FIELDS) + ' FROM symbol_history WHERE is_primary '
            f'AND (instrument_id = ANY({id_marker}) OR symbol = ANY({symbol_marker})) '
            'ORDER BY instrument_id,exchange,symbol,valid_from', {'scope_ids': scope_ids, 'symbols': symbols})
        for item in reuse:
            identity = item['instrument_id']
            if identity in context:
                relevant = [row for row in primary if row['instrument_id'] == identity
                            or row['symbol'] in {item['predecessor_ticker'], item['successor_ticker']}]
                context[identity]['primary_intervals'] = relevant
                context[identity]['symbol_history_fingerprint'] = symbol_history_fingerprint(relevant)
    return context


def _load(db, *, instrument_ids=None, start_date=None, end_date=None, forward_adjusted=False, flat_start=False,
        position_instrument_ids=(), position_start=None, position_end=None, require_position_context=False) -> dict:
    """Use each caller's transaction; never commit or repair while reading."""
    sqlalchemy = isinstance(db, Session)
    parameters: dict[str, Any] = {}
    conditions = []
    for name, value, predicate in (("instrument_ids", instrument_ids, "instrument_id = ANY({})"),
                                   ("start_date", start_date, "ex_date >= {}"),
                                   ("end_date", end_date, "ex_date <= {}")):
        if value is not None:
            parameters[name] = value
            conditions.append(predicate.format(f":{name}" if sqlalchemy else f"%({name})s"))
    where = " WHERE " + " AND ".join(conditions) if conditions else ""

    def rows(query, params):
        return _rows(db, query, params)

    sources = rows("SELECT " + ", ".join(SOURCE_FIELDS) + " FROM corporate_actions" + where
                   + " ORDER BY instrument_id, ex_date, id", parameters)
    installed = rows("SELECT to_regclass('corporate_action_resolutions') IS NOT NULL AS installed", {})[0]["installed"]
    identity_where = '' if instrument_ids is None else ' WHERE instrument_id = ANY(' + (
        ':instrument_ids' if sqlalchemy else '%(instrument_ids)s') + ')'
    identity_parameters = {} if instrument_ids is None else {'instrument_ids': instrument_ids}
    # A request window may omit the vendor-misdated group. Its reviewed security
    # boundary still constrains every load of this identity, including raw fills.
    resolutions = rows("SELECT * FROM corporate_action_resolutions" + identity_where, identity_parameters) if installed else []
    scoped_keys = {(int(item['instrument_id']), _day(item['ex_date']), item['action_family']) for item in resolutions
                   if isinstance(item.get('evidence'), dict) and item['evidence'].get('applicability') is not None}
    reuse_ids = {int(item['instrument_id']) for item in resolutions
                 if isinstance(item.get('evidence'), dict) and isinstance(item['evidence'].get('applicability'), dict)
                 and item['evidence']['applicability'].get('kind') == TICKER_REUSE_WRONG_SECURITY}
    if scoped_keys:
        scope_ids = sorted({key[0] for key in scoped_keys})
        marker = ':scope_ids' if sqlalchemy else '%(scope_ids)s'
        scoped_sources = rows('SELECT ' + ', '.join(SOURCE_FIELDS) + ' FROM corporate_actions '
            f'WHERE instrument_id = ANY({marker}) ORDER BY instrument_id, ex_date, id', {'scope_ids': scope_ids})
        sources = sorted({item['id']: item for item in sources + [item for item in scoped_sources
            if group_key(item) in scoped_keys or item['instrument_id'] in reuse_ids]}.values(),
            key=lambda item: (item['instrument_id'], item['ex_date'], item['id']))
    context = load_applicability_context(db, resolutions,
        position_start=position_start if forward_adjusted else start_date,
        position_end=position_end if forward_adjusted else end_date,
        position_instrument_ids=set(position_instrument_ids) if forward_adjusted else None,
        require_position_context=require_position_context)
    if flat_start:
        # A newly funded simulation cannot own shares before its first observed bar.
        # Never apply this narrowing to an existing position or a raw execution import.
        for item in resolutions:
            scope = item["evidence"].get("applicability") if isinstance(item.get("evidence"), dict) else None
            if isinstance(scope, dict) and scope.get("kind") == PRELISTING_MULTICLASS:
                identity = context.get(item["instrument_id"])
                if identity is None or not identity["position_context_required"]:
                    continue
                first, start, end = identity["first_observation"], identity["position_start"], identity["position_end"]
                if first is not None and start is not None and end is not None and start < first <= end:
                    identity["position_start"] = first
    all_sources = sources
    excluded = []
    if forward_adjusted:
        marker = ':instrument_ids' if sqlalchemy else '%(instrument_ids)s'
        first_dates = {row['instrument_id']: row['first_observation'] for row in rows(
            'SELECT instrument_id, min(dt_ny) AS first_observation FROM eod_bars '
            f'WHERE instrument_id = ANY({marker}) GROUP BY instrument_id', {'instrument_ids': instrument_ids})}
        position_ids = set(position_instrument_ids)
        sources = []
        for source in all_sources:
            identity, day = source['instrument_id'], _day(source['ex_date'])
            first = first_dates.get(identity)
            held_window = identity in position_ids and (position_start is None or position_end is None
                                                        or position_start <= day <= position_end)
            # Forward adjustment multiplies only bars strictly before the event.
            # Full-history FA-derived EMA inputs therefore have no earlier rows
            # affected by an event on/before the first stored observation.
            if (group_key(source) not in scoped_keys and identity not in reuse_ids
                    and not held_window and (first is None or day <= first)):
                excluded.append(dict(instrument_id=identity, source_id=source['id'], ex_date=day,
                    first_observation=first, reason='no_prior_forward_adjusted_observation'))
            else:
                sources.append(source)
    report = analyze_corporate_actions(sources, resolutions, applicability_context=context)
    report['actions'] = [item for item in report['actions']
                         if (start_date is None or item['ex_date'] >= start_date)
                         and (end_date is None or item['ex_date'] <= end_date)]
    report['economic_action_count'] = len(report['actions'])
    if forward_adjusted:
        report.update(source_count=len(all_sources), source_fingerprint=sha256(canonical_json(all_sources).encode()).hexdigest(),
            excluded_non_dependency=excluded)
    report["schema_ready"] = bool(installed)
    if not installed:
        report["issues"].insert(0, dict(error_code="corporate_action_schema_missing",
                                        message="Install the reviewed corporate-action resolution schema"))
    return report


def inspect_corporate_actions(db, *, instrument_ids=None, start_date=None, end_date=None) -> dict:
    """Read-only report for SQLAlchemy Session or psycopg Connection."""
    return _load(db, instrument_ids=instrument_ids, start_date=start_date, end_date=end_date)


def inspect_forward_adjusted_actions(db, instrument_ids, *, position_instrument_ids, position_start, position_end,
                                     flat_start=False) -> dict:
    """Audit all FA/feature dependencies plus actual position-event windows.

    This is not a global FA/BA repair clearance: excluded events can still affect
    backward-adjusted prices. Their original sources remain fingerprinted.
    """
    return _load(db, instrument_ids=instrument_ids, forward_adjusted=True, flat_start=flat_start,
        position_instrument_ids=position_instrument_ids, position_start=position_start, position_end=position_end)


def load_effective_actions(db, instrument_ids, start_date=None, end_date=None, *, flat_start=False) -> list[dict]:
    report = _load(db, instrument_ids=instrument_ids, start_date=start_date, end_date=end_date,
                   require_position_context=True, flat_start=flat_start)
    if report["issues"]:
        raise CorporateActionResolutionError(report["issues"])
    return report["actions"]
