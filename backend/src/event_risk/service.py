"""Versioned official event evidence and fail-closed historical coverage."""
from datetime import UTC, date, datetime, time, timedelta
import hashlib
import json
from zoneinfo import ZoneInfo
from sqlalchemy import func, inspect, or_, select, text
from src.codex.scope import actor
from src.models.tables import Instrument
from src.event_risk.models import EventRiskCoverage, EventRiskEvent, EventRiskOperation, EventRiskRevision

TABLES = {'event_risk_events', 'event_risk_revisions', 'event_risk_coverage', 'event_risk_operations'}
REGISTRY_LOCK = 918736420


class EventRiskError(ValueError):
    def __init__(self, code, message, status=409):
        self.code, self.status = code, status
        super().__init__(message)

    def payload(self):
        return {'error_code': self.code, 'message': str(self), 'retryable': False}


def json_value(value):
    def convert(item):
        if isinstance(item, datetime):
            return (item.replace(tzinfo=UTC) if item.tzinfo is None else item.astimezone(UTC)).isoformat()
        if isinstance(item, date):
            return item.isoformat()
        raise TypeError(type(item).__name__)
    return json.loads(json.dumps(value, default=convert, allow_nan=False))


def digest(value):
    return hashlib.sha256(json.dumps(json_value(value), sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def row(item):
    return json_value({column.name: getattr(item, column.name) for column in item.__table__.columns})


def require_schema(db):
    if not TABLES.issubset(inspect(db.connection()).get_table_names()):
        raise EventRiskError('event_risk_schema_missing', 'Run the reviewed explicit event_risk_schema.py upgrade first.', 503)


def registry_lock(db, *, shared=False):
    if db.get_bind().dialect.name == 'postgresql':
        name = 'pg_advisory_xact_lock_shared' if shared else 'pg_advisory_xact_lock'
        db.execute(text(f'SELECT {name}(:key)'), {'key': REGISTRY_LOCK})


def mutation(db, operation, key, arguments, action):
    if not key or len(key) > 128:
        raise EventRiskError('invalid_idempotency_key', 'Idempotency key must contain 1 to 128 characters', 422)
    registry_lock(db)
    identity, request_hash = digest([operation, key]), digest(arguments)
    previous = db.get(EventRiskOperation, identity)
    if previous:
        if previous.request_hash != request_hash:
            raise EventRiskError('idempotency_conflict', 'Key already belongs to different arguments')
        return previous.result
    result = json_value(action())
    db.add(EventRiskOperation(id=identity, operation=operation, arguments=json_value(arguments), request_hash=request_hash, result=result))
    db.flush()
    return result


def require_instrument(db, identity):
    if db.get(Instrument, identity) is None:
        raise EventRiskError('instrument_not_found', 'Select an existing instrument identity', 422)


def get(db, model, identity):
    result = db.get(model, identity)
    if result is None:
        raise EventRiskError('not_found', 'Event registry record not found', 404)
    return result


def symbols(db, identities):
    return dict(db.execute(select(Instrument.id, Instrument.ticker_canonical).where(Instrument.id.in_(identities))).all())


def revision_out(event, revision, symbol):
    return {**row(revision), 'symbol': symbol, 'instrument_id': event.instrument_id, 'event_type': event.event_type, 'current_revision': event.current_revision}


def coverage_out(db, record):
    return {**row(record), 'symbol': db.get(Instrument, record.instrument_id).ticker_canonical}


def detail(db, event_id):
    event = get(db, EventRiskEvent, event_id)
    revisions = db.scalars(select(EventRiskRevision).where(EventRiskRevision.event_id == event_id).order_by(EventRiskRevision.revision)).all()
    symbol = db.get(Instrument, event.instrument_id).ticker_canonical
    return {'event_id': event.id, 'current_revision': event.current_revision, 'revisions': [revision_out(event, revision, symbol) for revision in revisions]}


def list_events(db, instrument_id=None, status=None, limit=20, offset=0, q='', event_type=None):
    stmt = select(EventRiskEvent, EventRiskRevision).join(EventRiskRevision, (EventRiskRevision.event_id == EventRiskEvent.id) & (EventRiskRevision.revision == EventRiskEvent.current_revision))
    if instrument_id is not None:
        stmt = stmt.where(EventRiskEvent.instrument_id == instrument_id)
    if status:
        stmt = stmt.where(EventRiskRevision.status == status)
    if event_type:
        stmt = stmt.where(EventRiskEvent.event_type == event_type)
    if q.strip():
        term = '%' + q.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        stmt = stmt.join(Instrument).where(or_(EventRiskRevision.title.ilike(term, escape='\\'), Instrument.ticker_canonical.ilike(term, escape='\\')))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    records = db.execute(stmt.order_by(EventRiskEvent.recorded_at.desc(), EventRiskEvent.id).limit(limit).offset(offset)).all()
    names = symbols(db, [event.instrument_id for event, _ in records])
    return {'items': [revision_out(event, revision, names[event.instrument_id]) for event, revision in records], 'total': total, 'limit': limit, 'offset': offset}


def revision_fields(payload):
    values = payload.model_dump(exclude={'instrument_id', 'event_type', 'expected_revision'})
    values['source_sha256'] = digest({key: values[key] for key in ('source_url', 'source_authority', 'source_published_at', 'source_excerpt')})
    return values


def create_one(db, payload):
    require_instrument(db, payload.instrument_id)
    event = EventRiskEvent(instrument_id=payload.instrument_id, event_type=payload.event_type)
    db.add(event)
    db.flush()
    db.add(EventRiskRevision(event_id=event.id, revision=1, **revision_fields(payload)))
    db.flush()
    return detail(db, event.id)


def create(db, payload, key):
    return mutation(db, 'create_event', key, payload.model_dump(mode='json'), lambda: create_one(db, payload))


def import_events(db, payload, key):
    return mutation(db, 'import_events', key, payload.model_dump(mode='json'), lambda: [create_one(db, event) for event in payload.events])


def edit(db, event_id, payload, key):
    def action():
        event = get(db, EventRiskEvent, event_id)
        if event.current_revision != payload.expected_revision:
            raise EventRiskError('revision_conflict', 'Event changed; reload before saving')
        event.current_revision += 1
        db.add(EventRiskRevision(event_id=event.id, revision=event.current_revision, **revision_fields(payload)))
        db.flush()
        return detail(db, event.id)
    return mutation(db, f'edit_event:{event_id}', key, payload.model_dump(mode='json'), action)


def review_record(record, payload):
    if actor.get() != {'human': True}:
        raise EventRiskError('human_review_required', 'Event evidence approval requires browser confirmation', 403)
    if record.status != payload.expected_status:
        raise EventRiskError('review_conflict', 'Review status changed; reload before reviewing')
    if payload.decision == 'withdraw':
        if record.status != 'approved':
            raise EventRiskError('invalid_review_transition', 'Only approved evidence can be withdrawn')
        record.status = 'withdrawn'
        record.withdrawn_at = datetime.now(UTC)
        record.withdrawal_reason = payload.reason
    else:
        if record.status != 'pending_review':
            raise EventRiskError('invalid_review_transition', 'Only pending evidence can be approved or rejected')
        record.status = 'approved' if payload.decision == 'approve' else 'rejected'
        record.reviewed_at = datetime.now(UTC)
        record.review_reason = payload.reason


def review_event(db, event_id, revision, payload, key):
    if actor.get() != {'human': True}:
        raise EventRiskError('human_review_required', 'Event evidence approval requires browser confirmation', 403)
    def action():
        record = db.scalar(select(EventRiskRevision).where(EventRiskRevision.event_id == event_id, EventRiskRevision.revision == revision))
        if record is None:
            raise EventRiskError('not_found', 'Event revision not found', 404)
        review_record(record, payload)
        db.flush()
        return detail(db, event_id)
    return mutation(db, f'review_event:{event_id}:{revision}', key, payload.model_dump(mode='json'), action)


def create_coverage(db, payload, key):
    def action():
        require_instrument(db, payload.instrument_id)
        values = payload.model_dump(mode='json')
        record = EventRiskCoverage(**payload.model_dump(exclude={'sources'}), sources=values['sources'], source_sha256=digest(values))
        db.add(record)
        db.flush()
        return coverage_out(db, record)
    return mutation(db, 'create_coverage', key, payload.model_dump(mode='json'), action)


def list_coverage(db, instrument_id=None, status=None, limit=20, offset=0):
    stmt = select(EventRiskCoverage)
    if instrument_id is not None:
        stmt = stmt.where(EventRiskCoverage.instrument_id == instrument_id)
    if status:
        stmt = stmt.where(EventRiskCoverage.status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    records = db.scalars(stmt.order_by(EventRiskCoverage.recorded_at.desc(), EventRiskCoverage.id).limit(limit).offset(offset)).all()
    names = symbols(db, [record.instrument_id for record in records])
    return {'items': [{**row(record), 'symbol': names[record.instrument_id]} for record in records], 'total': total, 'limit': limit, 'offset': offset}


def review_coverage(db, identity, payload, key):
    if actor.get() != {'human': True}:
        raise EventRiskError('human_review_required', 'Event evidence approval requires browser confirmation', 403)
    def action():
        record = get(db, EventRiskCoverage, identity)
        review_record(record, payload)
        db.flush()
        return coverage_out(db, record)
    return mutation(db, f'review_coverage:{identity}', key, payload.model_dump(mode='json'), action)


def covered(intervals, start, end):
    cursor = start
    for interval in sorted(intervals, key=lambda item: (item.date_start, item.date_end)):
        if interval.date_start > cursor:
            return False
        if interval.date_end >= end:
            return True
        cursor = max(cursor, interval.date_end + timedelta(days=1))
    return False


def snapshot_data(db, instrument_ids, start, end):
    if not instrument_ids or any(not isinstance(identity, int) or identity < 1 for identity in instrument_ids) or start > end:
        raise EventRiskError('invalid_coverage_scope', 'Positive instrument identities and an ordered non-empty date window are required', 422)
    identities = sorted(set(instrument_ids))
    require_schema(db)
    registry_lock(db, shared=True)
    attestations = db.scalars(select(EventRiskCoverage).where(EventRiskCoverage.instrument_id.in_(identities), EventRiskCoverage.status == 'approved', EventRiskCoverage.date_start <= end, EventRiskCoverage.date_end >= start).order_by(EventRiskCoverage.instrument_id, EventRiskCoverage.date_start, EventRiskCoverage.id)).all()
    # Retain pre-window notices and future expected dates; native policy applies session windows.
    cutoff = datetime.combine(end + timedelta(days=1), time.min, ZoneInfo('America/New_York'))
    records = db.execute(select(EventRiskEvent, EventRiskRevision).join(EventRiskRevision).where(EventRiskEvent.instrument_id.in_(identities), EventRiskRevision.status == 'approved', EventRiskRevision.source_published_at < cutoff).order_by(EventRiskEvent.instrument_id, EventRiskEvent.id, EventRiskRevision.source_published_at, EventRiskRevision.revision)).all()
    names = symbols(db, identities)
    per_instrument = {identity: [] for identity in identities}
    event_ids = {identity: set() for identity in identities}
    for attestation in attestations:
        per_instrument[attestation.instrument_id].append(attestation)
    for event, _ in records:
        event_ids[event.instrument_id].add(event.id)
    items, counts = [], {'unknown': 0, 'covered_no_event': 0, 'known_events': 0}
    for identity in identities:
        complete = covered(per_instrument[identity], start, end)
        state = ('known_events' if event_ids[identity] else 'covered_no_event') if complete else 'unknown'
        counts[state] += 1
        items.append({'instrument_id': identity, 'symbol': names.get(identity), 'state': state, 'event_count': len(event_ids[identity]), 'attestation_ids': [item.id for item in per_instrument[identity]]})
    coverage = {'date_start': start.isoformat(), 'date_end': end.isoformat(), 'qualified': counts['unknown'] == 0, 'total_instruments': len(identities), 'counts': counts, 'unknown_instrument_ids': [item['instrument_id'] for item in items if item['state'] == 'unknown'], 'items': items}
    events = [{key: value for key, value in revision_out(event, revision, names[event.instrument_id]).items() if key != 'current_revision'} for event, revision in records]
    return identities, coverage, events, [{**row(record), 'symbol': names[record.instrument_id]} for record in attestations]


def coverage(db, instrument_ids, start, end):
    return snapshot_data(db, instrument_ids, start, end)[1]


def freeze_snapshot(db, instrument_ids, start, end, *, require_coverage=True):
    """Freeze reviewed evidence; execution must select revisions by source_published_at.

    Historical availability uses the official publication time, independently of
    today's recording/review times. No event dates are backfilled into prior revisions.
    """
    identities, summary, events, attestations = snapshot_data(db, instrument_ids, start, end)
    if require_coverage and not summary['qualified']:
        raise EventRiskError('event_coverage_incomplete', f"Historical event coverage is unknown for {summary['counts']['unknown']} of {summary['total_instruments']} instruments")
    result = {'schema_version': 1, 'date_start': start.isoformat(), 'date_end': end.isoformat(), 'instrument_ids': identities, 'coverage': summary, 'events': events, 'coverage_attestations': attestations}
    result['sha256'] = digest(result)
    return result
