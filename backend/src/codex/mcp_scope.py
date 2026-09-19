"""Capability checks for the platform-owned, Topic-bound STDIO MCP process."""
import os
from uuid import UUID
from src.codex.scope import actor, check_write
from src.models.tables import AITask, CodexTurn, ResearchExperiment
from src.research import service as research

PLATFORM_TOOLS = {"list_strategies", "get_strategy", "list_stock_baskets", "check_data_coverage",
    "get_backtest_status", "get_backtest_summary", "compare_results", "get_research_topic",
    "validate_research_plan", "save_research_plan", "get_research_context", "submit_ai_task_result"}


PROJECT_TOOLS = {'get_project_context', 'list_project_topics', 'get_project_evidence', 'create_research_topic', 'save_project_summary'}


def identity():
    owner_id = os.environ.get('QUANT_CODEX_CONVERSATION_ID')
    if not owner_id: return None
    kind = os.environ['QUANT_CODEX_SCOPE_KIND']
    if kind not in {'topic', 'project'}: raise ValueError('Invalid Codex scope')
    return {'conversation_id': str(UUID(owner_id)), f'{kind}_id': str(UUID(owner_id)),
        'turn_id': str(UUID(os.environ['QUANT_CODEX_TURN_ID'])), 'generation': int(os.environ['QUANT_CODEX_GENERATION'])}


def allowed_tools():
    scope = identity()
    return PROJECT_TOOLS if scope and scope.get('project_id') else PLATFORM_TOOLS


def guard(db, name, arguments, resource=False):
    scope = identity()
    if scope is None: return
    actor.set(scope)
    from src.codex.scope import check_active
    conversation, turn = check_active(db, scope)
    if scope.get('project_id'):
        if conversation.project_id != scope['project_id'] or resource or name not in PROJECT_TOOLS:
            raise research.ResearchError('tool_disabled', 'This capability is unavailable in project chat', 403)
        if str(arguments.get('project_id')) != scope['project_id']:
            raise research.ResearchError('wrong_project', 'This session is bound to one project', 403)
        from src.research import projects
        projects.require_active(db, scope['project_id'])
        if name == 'create_research_topic' and arguments.get('source_id'):
            kind = arguments.get('source_type')
            projects.read_evidence(db, scope['project_id'], f"quant://{kind}/{arguments['source_id']}" + ('/summary' if kind == 'backtest' else ''))
        return
    check_write(db, scope["topic_id"])
    if resource:
        from urllib.parse import urlparse
        uri = urlparse(arguments["uri"])
        if uri.netloc == "research" and uri.path.strip('/').split('/')[0] != scope["topic_id"]:
            raise research.ResearchError("wrong_topic", "This session is bound to one topic", 403)
        if uri.netloc == "experiment":
            experiment = research.get(db, ResearchExperiment, UUID(uri.path.strip('/').split('/')[0]))
            if experiment.research_topic_id != scope["topic_id"]:
                raise research.ResearchError("wrong_topic", "Experiment belongs to another topic", 403)
        return
    if name not in PLATFORM_TOOLS:
        raise research.ResearchError("tool_disabled", "This tool is disabled in platform research", 403)
    if "topic_id" in arguments and str(arguments["topic_id"]) != scope["topic_id"]:
        raise research.ResearchError("wrong_topic", "This session is bound to one topic", 403)
    if name == "submit_ai_task_result":
        task = research.get(db, AITask, str(arguments["task_id"]))
        turn = research.get(db, CodexTurn, scope["turn_id"])
        if task.topic_id != scope["topic_id"] or task.id != turn.ai_task_id or task.version != turn.task_version:
            raise research.ResearchError("wrong_ai_task", "Only the assigned analysis may be submitted", 403)
