from datetime import datetime
from typing import Any, Literal
from uuid import UUID
from pydantic import AwareDatetime, Field, model_validator
from src.research.schemas import StrictModel

ScopeKind = Literal['draft', 'topic']
ReferenceKind = Literal['file', 'strategy_type', 'strategy', 'backtest', 'plan', 'analysis', 'study', 'document']


class ContextReference(StrictModel):
    kind: ReferenceKind
    id: UUID | None = None
    strategy_type: str | None = Field(default=None, min_length=1, max_length=64)
    revision: int | None = Field(default=None, ge=1)
    pages: list[int] | None = Field(default=None, max_length=8)

    @model_validator(mode='after')
    def identity(self):
        if self.kind == 'strategy_type':
            if not self.strategy_type or self.id: raise ValueError('Strategy type references require only strategy_type')
        elif not self.id or self.strategy_type:
            raise ValueError('An exact object id is required')
        if self.kind == 'document' and self.revision is None:
            raise ValueError('Document references require an exact revision')
        if self.pages is not None and (self.kind != 'file' or any(page < 1 for page in self.pages) or len(set(self.pages)) != len(self.pages)):
            raise ValueError('Select up to eight distinct positive file pages')
        return self


class ContextUpdate(StrictModel):
    revision: int = Field(ge=0)
    references: list[ContextReference] = Field(max_length=40)


class ContextItem(StrictModel):
    reference: ContextReference
    title: str
    status: str
    strategy_type: str | None = Field(default=None, max_length=64)
    version: int | None = Field(default=None, ge=1)
    description: str | None = Field(default=None, max_length=240)
    summary: dict[str, Any] = Field(default_factory=dict)
    unavailable_reason: str | None = None
    created_at: datetime | None = None


class ContextSearchFilters(StrictModel):
    strategy_type: str | None = Field(default=None, min_length=1, max_length=64)
    selection: Literal['all', 'added', 'unadded'] = 'all'
    version: int | None = Field(default=None, ge=1)
    created_from: AwareDatetime | None = None
    created_before: AwareDatetime | None = None
    selected: list[ContextReference] = Field(default_factory=list, max_length=40)

    @model_validator(mode='after')
    def dates(self):
        if self.created_from and self.created_before and self.created_from >= self.created_before:
            raise ValueError('Creation range must end after it starts')
        return self


class ContextPage(StrictModel):
    items: list[ContextItem]
    total: int
    limit: int
    offset: int


class TableColumn(StrictModel):
    key: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    type: Literal['string', 'number', 'boolean']


class TableContent(StrictModel):
    columns: list[TableColumn] = Field(min_length=1, max_length=50)
    rows: list[dict[str, Any]] = Field(max_length=1000)

    @model_validator(mode='after')
    def cells(self):
        keys = {column.key for column in self.columns}
        if len(keys) != len(self.columns): raise ValueError('Column keys must be unique')
        for row in self.rows:
            if set(row) - keys: raise ValueError('Row contains an unknown column')
            for column in self.columns:
                value = row.get(column.key)
                if value is None: continue
                if column.type == 'number':
                    import math
                    try: valid = type(value) in (int, float) and math.isfinite(value)
                    except OverflowError: valid = False
                else: valid = type(value) is (str if column.type == 'string' else bool)
                if not valid: raise ValueError(f'Invalid cell type for {column.key}')
        import json
        if len(json.dumps(self.model_dump(), ensure_ascii=False).encode()) > 48000: raise ValueError('Table exceeds 48000 bytes')
        return self


class DocumentInput(StrictModel):
    kind: Literal['markdown', 'table', 'code']
    title: str = Field(min_length=1, max_length=160)
    content: str | TableContent
    language: str | None = Field(default=None, max_length=40)
    sources: list[ContextReference] = Field(default_factory=list, max_length=40)

    @model_validator(mode='after')
    def content_kind(self):
        if not self.title.strip(): raise ValueError('Title cannot be blank')
        if (self.kind == 'table') != isinstance(self.content, TableContent): raise ValueError('Content must match document kind')
        if isinstance(self.content, str) and len(self.content.encode()) > 48000: raise ValueError('Document content exceeds 48000 bytes')
        return self


class DocumentUpdate(StrictModel):
    base_revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=160)
    content: str | TableContent
    language: str | None = Field(default=None, max_length=40)
    sources: list[ContextReference] = Field(default_factory=list, max_length=40)


class DocumentOut(StrictModel):
    id: str
    kind: Literal['markdown', 'table', 'code']
    title: str
    revision: int
    current_revision: int
    content: str | TableContent
    language: str | None
    sources: list[ContextReference]
    created_by: str
    turn_id: str | None
    created_at: datetime
    editable: bool


class DocumentCard(StrictModel):
    id: str
    kind: str
    title: str
    revision: int
    status: str
    reference: ContextReference
    unavailable_reason: str | None = None


class ContextState(StrictModel):
    scope_kind: ScopeKind
    scope_id: str
    revision: int
    items: list[ContextItem]
    documents: list[DocumentCard]


class ContextRead(StrictModel):
    reference: ContextReference
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=100)
    page: int = Field(default=1, ge=1, le=300)
    sheet: str | None = Field(default=None, max_length=160)
    section: str | None = Field(default=None, max_length=80)
    query: str | None = Field(default=None, max_length=200)


class HistoryRead(StrictModel):
    turn_id: UUID | None = None
    field: Literal['user_text', 'assistant_text'] | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=10, ge=1, le=20)
    text_offset: int = Field(default=0, ge=0)
    text_limit: int = Field(default=2000, ge=1, le=4000)

    @model_validator(mode='after')
    def selected_text(self):
        if bool(self.turn_id) != bool(self.field):
            raise ValueError('Select both turn_id and field to read a message, or neither to list history')
        return self


class SaveDocumentTool(DocumentInput):
    idempotency_key: str = Field(min_length=1, max_length=128)
    document_id: UUID | None = None
    base_revision: int | None = Field(default=None, ge=1)
