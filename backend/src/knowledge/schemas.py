from typing import Literal
from uuid import UUID
from datetime import datetime
from typing import Any
from pydantic import Field, model_validator
from src.research.schemas import StrictModel

Kind = Literal['lesson', 'document']
Status = Literal['pending_review', 'published', 'rejected', 'withdrawn', 'stale', 'unavailable']


class KnowledgeContent(StrictModel):
    title: str = Field(min_length=1, max_length=160)
    summary: str = Field(min_length=1, max_length=1000)
    content: str = Field(min_length=1, max_length=24000)
    strategy_types: list[str] = Field(default_factory=list, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=20)
    applicability: str = Field(default='', max_length=3000)
    limitations: str = Field(default='', max_length=3000)
    conflicts_with: list[UUID] = Field(default_factory=list, max_length=20)


class CreateItem(KnowledgeContent):
    kind: Kind = 'lesson'


class EditItem(KnowledgeContent):
    base_revision: int = Field(ge=1)


class Review(StrictModel):
    decision: Literal['approve', 'reject']
    expected_source_fingerprint: str = Field(min_length=64, max_length=64)
    reason: str = Field(default='', max_length=1000)


class Withdraw(StrictModel):
    revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)


class DocumentCreate(StrictModel):
    asset_id: UUID
    title: str = Field(min_length=1, max_length=160)
    selected_pages: list[int] = Field(default_factory=list, max_length=8)
    @model_validator(mode='after')
    def pages(self):
        if any(x < 1 for x in self.selected_pages) or len(set(self.selected_pages)) != len(self.selected_pages):
            raise ValueError('Select distinct positive pages')
        return self


class ExtractionConfig(StrictModel):
    model: str = Field(min_length=1, max_length=128)
    effort: str = Field(min_length=1, max_length=24)
    max_auto_tokens: int = Field(gt=0, le=9007199254740991)
    max_auto_turns: int = Field(ge=1, le=10000)
    timeout_seconds: int = Field(ge=60, le=86400)


class JobControl(StrictModel):
    action: Literal['pause', 'resume', 'retry']


class HistoryScan(StrictModel):
    project_id: UUID | None = None
    topic_ids: list[UUID] = Field(default_factory=list, max_length=100)
    limit: int = Field(default=20, ge=1, le=100)


class SearchKnowledge(StrictModel):
    q: str = Field(default='', max_length=200)
    strategy_type: str | None = Field(default=None, max_length=64)
    kind: Kind | None = None
    limit: int = Field(default=5, ge=1, le=10)
    offset: int = Field(default=0, ge=0)


class ReadKnowledge(StrictModel):
    item_id: UUID
    revision: int = Field(ge=1)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=4000, ge=1, le=12000)


class ExtractionRead(StrictModel):
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=12000, ge=1, le=12000)


class ExtractionResult(StrictModel):
    lessons: list[KnowledgeContent] = Field(default_factory=list, max_length=8)
    coverage_note: str = Field(min_length=1, max_length=2000)
    @model_validator(mode='after')
    def bounded(self):
        import json
        if len(json.dumps(self.model_dump(), ensure_ascii=False)) > 12000:
            raise ValueError('Extraction output must fit 12000 characters for deterministic bounded merging')
        return self


class UsageOut(StrictModel):
    turns: int
    total_tokens: int
    unknown_turns: int


class SourceOut(StrictModel):
    kind: Literal['research', 'asset']
    uri: str
    project_id: str | None = None
    topic_id: str | None = None
    fingerprint: str
    asset_id: str | None = None
    pages: list[int] | None = None


class ItemOut(StrictModel):
    id: str
    kind: Kind
    title: str
    summary: str
    status: str
    current_revision: int
    published_revision: int | None
    revision: int
    source_project_id: str | None
    source_topic_id: str | None
    asset_id: str | None
    source_fingerprint: str
    unavailable_reason: str | None
    created_at: datetime
    updated_at: datetime


class DetailOut(ItemOut):
    content: str | None
    applicability: str
    limitations: str
    coverage_note: str
    strategy_types: list[str]
    tags: list[str]
    conflicts_with: list[str]
    sources: list[SourceOut]
    review_reason: str | None
    withdrawal_reason: str | None


class ItemPage(StrictModel):
    items: list[ItemOut]
    total: int
    limit: int
    offset: int


class AssetOut(StrictModel):
    id: str
    filename: str
    kind: str
    media_type: str
    size_bytes: int
    sha256: str
    status: str
    metadata: dict[str, Any]
    page_count: int | None
    needs_selected_pages: bool
    error_code: str | None
    created_at: datetime


class JobOut(StrictModel):
    id: str
    kind: Literal['document_extract', 'research_extract', 'history_scan']
    title: str
    status: Literal['queued', 'running', 'paused', 'completed', 'failed']
    block_reason: str | None
    source_project_id: str | None
    source_topic_id: str | None
    asset_id: str | None
    total_steps: int
    completed_steps: int
    current_step: int
    coverage_note: str
    item_ids: list[str]
    usage: UsageOut
    needs_call_reconciliation: bool
    created_at: datetime
    updated_at: datetime


class JobPage(StrictModel):
    items: list[JobOut]
    total: int
    limit: int
    offset: int


class ConfigValue(ExtractionConfig):
    id: str
    conversation_id: str
    revision: int
    created_at: datetime


class ConfigOut(StrictModel):
    configured: bool
    config: ConfigValue | None
    usage: UsageOut
    paused: bool
    block_reason: str | None


class HistoryCandidate(StrictModel):
    topic_id: str
    title: str
    project_id: str | None
    status: Literal['unprocessed', 'queued', 'extracted', 'stale', 'protected']
    already_extracted: bool
    source_fingerprint: str | None
    unavailable_reason: str | None


class HistoryPage(StrictModel):
    items: list[HistoryCandidate]
    total: int
    limit: int
    offset: int


class ReadOut(DetailOut):
    offset: int
    total_chars: int
    next_offset: int | None
    uri: str
