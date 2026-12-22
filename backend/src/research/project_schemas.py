from datetime import datetime
from uuid import UUID
from typing import Literal
from pydantic import Field, model_validator
from src.research.schemas import StrictModel, WorkspaceTopicOut, CreationOrigin
from src.research.project_asset_schemas import ProjectOverview


class ProjectInput(StrictModel):
    name: str = Field(min_length=1, max_length=160)
    goal: str = Field(min_length=1, max_length=4000)
    background: str = Field(default="", max_length=8000)
    scope: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def nonblank(self):
        self.name, self.goal = self.name.strip(), self.goal.strip()
        if not self.name or not self.goal:
            raise ValueError("Project name and goal must not be blank")
        return self


class ProjectUpdate(ProjectInput):
    revision: int = Field(ge=1)
    archived: bool = False


class ProjectOut(ProjectInput):
    id: str
    revision: int
    current_summary_id: str | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    topic_count: int = 0
    attention_count: int = 0
    progressing_count: int = 0
    last_activity_at: datetime | None = None
    summary_preview: str | None = None
    navigation_title: str = ''


class ProjectPage(StrictModel):
    items: list[ProjectOut]
    total: int
    limit: int
    offset: int


class MembershipInput(StrictModel):
    project_id: UUID
    previous_project_id: UUID


class TopicMembership(StrictModel):
    id: str
    project_id: str


class Finding(StrictModel):
    text: str = Field(min_length=1, max_length=2000)
    evidence_refs: list[str] = Field(min_length=1, max_length=15)


class SummaryInput(StrictModel):
    findings: list[Finding] = Field(default_factory=list, max_length=20)
    uncertainties: list[str] = Field(default_factory=list, max_length=20)
    questions: list[str] = Field(default_factory=list, max_length=20)
    next_steps: list[str] = Field(default_factory=list, max_length=20)
    coverage_note: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def bounded_text(self):
        if any(not text.strip() or len(text) > 2000 for text in self.uncertainties + self.questions + self.next_steps):
            raise ValueError("Summary items require 1 to 2000 characters")
        return self


class SummaryOut(StrictModel):
    id: str
    project_id: str
    revision: int
    project_revision: int
    turn_id: str
    content: SummaryInput | None
    sources: list[dict]
    evidence_fingerprint: str
    created_at: datetime
    stale: bool
    unavailable_reason: str | None


class SummaryPage(StrictModel):
    items: list[SummaryOut]
    total: int
    limit: int
    offset: int


class ProjectDetail(StrictModel):
    project: ProjectOut
    current_summary: SummaryOut | None
    counts: dict[str, int]
    previews: dict[str, list[WorkspaceTopicOut]]
    overview: ProjectOverview


class SummarySelection(StrictModel):
    summary_id: UUID


class SummarizeInput(StrictModel):
    config_id: str


class ProjectId(StrictModel):
    project_id: UUID


class ProjectTopics(ProjectId):
    limit: int = Field(default=10, ge=1, le=20)
    offset: int = Field(default=0, ge=0)


class ProjectEvidence(ProjectId):
    uri: str = Field(min_length=1, max_length=200)


class SaveSummary(ProjectId):
    summary: SummaryInput
    idempotency_key: str = Field(min_length=1, max_length=128)


from src.research.schemas import WorkspaceEvidenceOut

class ProjectEvidenceItem(StrictModel):
    topic_id: str
    title: str
    source: dict
    conclusion: dict | None
    evidence: list[WorkspaceEvidenceOut]

class ProjectEvidencePage(StrictModel):
    items: list[ProjectEvidenceItem]
    total: int
    limit: int
    offset: int


class ResearchNavigationItem(StrictModel):
    creation_origin: CreationOrigin
    entry_id: str
    draft_id: str | None
    topic_id: str | None
    project_id: str
    current_project_id: str | None
    project_name: str | None
    intake_project_id: str | None
    archived: bool
    snippet: str | None = Field(max_length=200)
    kind: Literal['draft', 'topic']
    title: str
    stage: str
    notice: str
    ai_state: str
    needs_attention: bool
    progressing: bool
    last_activity_at: datetime


class ResearchNavigationPage(StrictModel):
    items: list[ResearchNavigationItem]
    total: int
    limit: int
    offset: int
