"""External AI handoff. No provider SDK, subprocess, credentials or billing dependency."""
from typing import Protocol
from src.models.tables import AITask
from src.research.schemas import AIResult


class AIExecutor(Protocol):
    def prepare(self, *, topic_id: str, step_id: str, task_type: str, context: dict) -> AITask: ...


class ExternalCodexExecutor:
    def prepare(self, *, topic_id: str, step_id: str, task_type: str, context: dict) -> AITask:
        return AITask(topic_id=topic_id, step_id=step_id, task_type=task_type,
            executor_type="external_codex", status="waiting_external",
            context_manifest=context, requested_output_schema=AIResult.model_json_schema())


def research_executor() -> AIExecutor:
    return ExternalCodexExecutor()
