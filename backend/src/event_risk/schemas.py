"""Browser event registry contracts, deliberately separate from trading parameters."""
import calendar
from datetime import UTC, date, datetime
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

EventType = Literal['clinical_result', 'regulatory_decision']
Status = Literal['pending_review', 'approved', 'rejected', 'withdrawn']


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Source(StrictModel):
    source_url: str = Field(min_length=8, max_length=2048)
    source_authority: Literal['issuer', 'regulator']
    source_published_at: AwareDatetime
    source_excerpt: str = Field(min_length=1, max_length=12000)

    @field_validator('source_url')
    @classmethod
    def source_url_valid(cls, value):
        parsed = urlparse(value)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Official source must be an HTTPS URL without credentials')
        return value

    @field_validator('source_published_at')
    @classmethod
    def already_published(cls, value):
        if value > datetime.now(UTC):
            raise ValueError('The official source must already have been published')
        return value


class EventContent(Source):
    title: str = Field(min_length=1, max_length=200)
    earliest_date: date
    latest_date: date
    date_precision: Literal['day', 'month', 'quarter']
    lifecycle: Literal['expected', 'resolved', 'cancelled'] = 'expected'
    actual_date: date | None = None

    @model_validator(mode='after')
    def dates(self):
        start, end = self.earliest_date, self.latest_date
        if start > end:
            raise ValueError('earliest_date must not exceed latest_date')
        if self.date_precision == 'day' and start != end:
            raise ValueError('Day precision requires one exact day')
        if self.date_precision == 'month' and (start.day != 1 or end != date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])):
            raise ValueError('Month precision requires the complete calendar month')
        if self.date_precision == 'quarter' and (start.month not in (1, 4, 7, 10) or start.day != 1 or end != date(start.year, start.month + 2, calendar.monthrange(start.year, start.month + 2)[1])):
            raise ValueError('Quarter precision requires the complete calendar quarter')
        if (self.lifecycle == 'resolved') != (self.actual_date is not None):
            raise ValueError('Only resolved events require actual_date')
        if self.actual_date and self.actual_date > self.source_published_at.astimezone(ZoneInfo('America/New_York')).date():
            raise ValueError('Actual event date cannot follow its public confirmation')
        return self


class EventCreate(EventContent):
    instrument_id: int = Field(gt=0)
    event_type: EventType


class EventEdit(EventContent):
    expected_revision: int = Field(ge=1)


class EventImport(StrictModel):
    events: list[EventCreate] = Field(min_length=1, max_length=100)


class EventRiskReview(StrictModel):
    decision: Literal['approve', 'reject', 'withdraw']
    expected_status: Status
    reason: str = Field(min_length=1, max_length=4000)


class FrozenEventRevisionOut(EventCreate):
    symbol: str | None
    id: str
    event_id: str
    revision: int
    source_sha256: str
    status: Status
    recorded_at: datetime
    reviewed_at: datetime | None
    review_reason: str | None
    withdrawn_at: datetime | None
    withdrawal_reason: str | None


class EventRevisionOut(FrozenEventRevisionOut):
    current_revision: int


class EventDetailOut(StrictModel):
    event_id: str
    current_revision: int
    revisions: list[EventRevisionOut]


class EventPage(StrictModel):
    items: list[EventRevisionOut]
    total: int
    limit: int
    offset: int


class CoverageCreate(StrictModel):
    instrument_id: int = Field(gt=0)
    date_start: date
    date_end: date
    sources: list[Source] = Field(min_length=1, max_length=100)
    note: str = Field(min_length=1, max_length=4000)

    @model_validator(mode='after')
    def dates(self):
        if self.date_start > self.date_end:
            raise ValueError('date_start must not exceed date_end')
        return self


class EventRiskCoverageOut(CoverageCreate):
    symbol: str | None
    id: str
    source_sha256: str
    status: Status
    recorded_at: datetime
    reviewed_at: datetime | None
    review_reason: str | None
    withdrawn_at: datetime | None
    withdrawal_reason: str | None


class CoveragePage(StrictModel):
    items: list[EventRiskCoverageOut]
    total: int
    limit: int
    offset: int


class InstrumentCoverage(StrictModel):
    instrument_id: int
    symbol: str | None
    state: Literal['unknown', 'covered_no_event', 'known_events']
    event_count: int
    attestation_ids: list[str]


class CoverageSummary(StrictModel):
    date_start: date
    date_end: date
    qualified: bool
    total_instruments: int
    counts: dict[str, int]
    unknown_instrument_ids: list[int]
    items: list[InstrumentCoverage]
