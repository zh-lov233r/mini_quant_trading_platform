"""Capability checks for the platform-owned, Topic-bound STDIO MCP process."""
import os
from uuid import UUID
from src.codex.scope import actor, check_write
from src.models.tables import AITask, CodexTurn, ResearchExperiment, ResearchStep
from src.research import service as research

PLATFORM_TOOLS = {"list_strategies", "get_strategy", "list_stock_baskets", "check_data_coverage",
    "get_backtest_status", "get_backtest_summary", "compare_results", "get_research_topic",
    "validate_research_plan", "save_research_plan", "get_research_context", "submit_ai_task_result",
    "get_engineering_spec", "save_engineering_spec"}


PROJECT_TOOLS = {'get_project_context', 'list_project_topics', 'get_project_evidence', 'save_research_task_draft', 'promote_research_task_draft', 'search_research_sources', 'read_research_source', 'save_project_summary'}
CONTEXT_TOOLS = {'get_attached_context', 'read_attached_context', 'read_attached_image', 'read_research_history', 'save_research_document'}
KNOWLEDGE_READ_TOOLS = {'search_knowledge', 'read_knowledge'}
KNOWLEDGE_TOOLS = {'get_knowledge_extraction_context', 'save_knowledge_extraction'}
PROJECT_TOOLS |= CONTEXT_TOOLS
PLATFORM_TOOLS |= CONTEXT_TOOLS
PROJECT_TOOLS |= KNOWLEDGE_READ_TOOLS
PLATFORM_TOOLS |= KNOWLEDGE_READ_TOOLS


def identity():
    owner_id = os.environ.get('QUANT_CODEX_CONVERSATION_ID')
    if not owner_id: return None
    kind = os.environ['QUANT_CODEX_SCOPE_KIND']
    if kind not in {'topic', 'project', 'knowledge'}: raise ValueError('Invalid Codex scope')
    return {'conversation_id': str(UUID(owner_id)), f'{kind}_id': str(UUID(owner_id)),
        'turn_id': str(UUID(os.environ['QUANT_CODEX_TURN_ID'])), 'generation': int(os.environ['QUANT_CODEX_GENERATION'])}


def allowed_tools():
    scope = identity()
    if scope and scope.get('knowledge_id'): return KNOWLEDGE_TOOLS
    return PROJECT_TOOLS if scope and scope.get('project_id') else PLATFORM_TOOLS


def guard(db, name, arguments, resource=False):
    scope = identity()
    if scope is None: return
    actor.set(scope)
    from src.codex.scope import check_active
    from src.research import projects
    conversation, turn = check_active(db, scope)
    if scope.get('knowledge_id'):
        if resource or name not in KNOWLEDGE_TOOLS: raise research.ResearchError('tool_disabled', 'Only the assigned knowledge extraction tools are available', 403)
        from src.knowledge.extraction import bound
        bound(db)
        return
    if not resource and name in KNOWLEDGE_READ_TOOLS:
        from src.models.tables import ResearchTopic
        from src.research.projects import require_active
        project_id = projects.project_for_turn(db, conversation, turn) or research.get(db, ResearchTopic, conversation.topic_id).project_id
        require_active(db, project_id)
        return
    if not resource and name in CONTEXT_TOOLS:
        from src.research import context_service
        bound = context_service.scope_for_turn(db, turn)
        if name == 'read_research_history' and bound is None and conversation.project_id:
            from src.research.projects import require_active
            require_active(db, conversation.project_id)
            return
        if not bound:
            raise research.ResearchError('context_scope_required', 'Select a research before using reference tools', 422)
        from src.research.projects import require_active
        require_active(db, bound['project_id'])
        return
    if scope.get('project_id'):
        if conversation.project_id != scope['project_id'] or resource or name not in PROJECT_TOOLS:
            raise research.ResearchError('tool_disabled', 'This capability is unavailable in project chat', 403)
        project_id = projects.project_for_turn(db, conversation, turn)
        if str(arguments.get('project_id')) != project_id:
            raise research.ResearchError('wrong_project', 'This session is bound to one project', 403)
        projects.require_active(db, project_id)
        if name in {'save_research_task_draft', 'promote_research_task_draft', 'search_research_sources', 'read_research_source'}:
            from src.research.task_drafts import bound_turn
            bound_turn(db, project_id, str(arguments['draft_id']) if arguments.get('draft_id') else None)
        return
    check_write(db, scope["topic_id"])
    if resource:
        from urllib.parse import urlparse
        uri = urlparse(arguments["uri"])
        if uri.netloc == "research" and uri.path.strip('/').split('/')[0] != scope["topic_id"]:
            raise research.ResearchError("wrong_topic", "This session is bound to one topic", 403)
        if uri.netloc in {"study", "research-step"}:
            step = research.get(db, ResearchStep, str(UUID(uri.path.strip('/').split('/')[0])))
            if step.topic_id != scope['topic_id']:
                raise research.ResearchError('wrong_topic', 'Study belongs to another topic', 403)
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
