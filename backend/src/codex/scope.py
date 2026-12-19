"""Trusted execution identity, set by the MCP process or worker, never by tool arguments."""
from contextvars import ContextVar
from datetime import UTC, datetime
from sqlalchemy import inspect, select
from src.models.tables import CodexConversation, CodexTurn, AITask

actor = ContextVar("quant_codex_actor", default=None)


def check_write(db, topic_id):
    from src.research.service import ResearchError
    identity = actor.get()
    # An installation without the additive chat schema still supports external research.
    if not inspect(db.bind).has_table("codex_conversations"):
        return
    conversation = db.scalar(select(CodexConversation).where(CodexConversation.id == topic_id).execution_options(populate_existing=True))
    if identity is None:
        if conversation and conversation.driver == "platform_codex":
            raise ResearchError("platform_owned", "This topic is controlled by platform Codex", 403)
        return
    if identity.get("human"):
        return
    if not conversation or conversation.driver != "platform_codex" or identity.get("topic_id") != topic_id or conversation.generation != identity["generation"]:
        raise ResearchError("stale_executor", "Research execution ownership changed", 403)
    check_active(db, identity)


def check_active(db, identity):
    from src.research.service import ResearchError
    conversation_id = identity.get('conversation_id') or identity.get('topic_id')
    conversation = db.scalar(select(CodexConversation).where(CodexConversation.id == conversation_id).execution_options(populate_existing=True))
    turn = db.scalar(select(CodexTurn).where(CodexTurn.id == identity['turn_id']).execution_options(populate_existing=True))
    expired = turn and turn.lease_until and (turn.lease_until if turn.lease_until.tzinfo else turn.lease_until.replace(tzinfo=UTC)) < datetime.now(UTC)
    if not conversation or conversation.driver != 'platform_codex' or not turn or expired or turn.conversation_id != conversation.id or turn.status != 'running' or turn.generation != conversation.generation or identity['generation'] != conversation.generation or turn.interrupt_requested:
        raise ResearchError('stale_executor', 'The Codex turn is no longer active', 403)
    return conversation, turn


def check_operation(db, operation):
    if operation.startswith(("save_plan:", "plan_persist_level:", "cancel:")):
        check_write(db, operation.split(":", 1)[1])
    elif operation.startswith("ai_result:"):
        task = db.get(AITask, operation.split(":", 1)[1])
        if task:
            check_write(db, task.topic_id)
            identity = actor.get()
            if identity and not identity.get("human"):
                turn = db.get(CodexTurn, identity["turn_id"])
                from src.research.service import ResearchError
                if turn.ai_task_id != task.id or turn.task_version != task.version:
                    raise ResearchError("wrong_ai_task", "Only the assigned analysis task may be submitted", 403)
