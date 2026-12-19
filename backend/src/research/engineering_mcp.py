"""Separate scoped file/build MCP; ordinary research chat never receives these tools."""
import asyncio
from datetime import UTC, datetime
import json
import os
from uuid import UUID
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp import types
from pydantic import Field, ValidationError
from src.core.db import SessionLocal
from src.research.schemas import StrictModel
from src.research.engineering_models import EngineeringRun
from src.models.tables import ResearchTopic
from src.research import engineering_service as service
from src.research.service import ResearchError, get

TOOLS = {"engineering_context", "engineering_read_file", "engineering_search", "engineering_write_file", "engineering_patch_file", "engineering_build"}
server = Server("quant-engineering")


class Empty(StrictModel):
    pass


class ReadFile(StrictModel):
    path: str = Field(min_length=1, max_length=500)
    offset: int = Field(default=0, ge=0)


class WriteFile(StrictModel):
    path: str = Field(min_length=1, max_length=500)
    content: str = Field(max_length=128000)


class PatchFile(StrictModel):
    path: str = Field(min_length=1, max_length=500)
    old_text: str = Field(min_length=1, max_length=32768)
    new_text: str = Field(max_length=32768)


class Search(StrictModel):
    query: str = Field(min_length=1, max_length=200)
    path: str = Field(default="backend/native/src", min_length=1, max_length=500)
    max_results: int = Field(default=30, ge=1, le=100)


SCHEMAS = {"engineering_context": Empty, "engineering_read_file": ReadFile,
    "engineering_search": Search, "engineering_write_file": WriteFile, "engineering_patch_file": PatchFile, "engineering_build": Empty}


def active(db):
    identity = str(UUID(os.environ["QUANT_ENGINEERING_RUN_ID"]))
    topic_id = get(db, EngineeringRun, identity).topic_id
    get(db, ResearchTopic, topic_id, lock=True)
    run = get(db, EngineeringRun, identity, lock=True)
    db.refresh(run)
    lease = run.lease_until.replace(tzinfo=UTC) if run.lease_until and run.lease_until.tzinfo is None else run.lease_until
    if (run.status not in {"developing", "validating"} or run.cancel_requested or not lease or lease <= datetime.now(UTC)
            or run.generation != int(os.environ["QUANT_ENGINEERING_GENERATION"])
            or run.dispatch_id != os.environ["QUANT_ENGINEERING_DISPATCH_ID"]):
        raise ResearchError("stale_engineering_executor", "This engineering turn no longer owns execution", 403)
    return run


def cancelled():
    with SessionLocal() as db:
        try:
            active(db)
        except ResearchError:
            return True
    return False


@server.list_tools()
async def list_tools():
    descriptions = {"engineering_context": "Read the human-approved rules, parameter/data contract, budgets and file boundaries.",
        "engineering_read_file": "Read a bounded source file or directory in this run's isolated worktree. No shell or arbitrary paths.",
        "engineering_search": "Search literal text in permitted source paths; returns bounded file, line and snippet matches. No regex, shell, symlinks or credential files.",
        "engineering_write_file": "Replace one UTF-8 source file inside the approved native/test paths. Symlinks are forbidden.",
        "engineering_patch_file": "Replace exactly one literal source fragment in an approved file up to 1 MiB. Old text must be unique; each patch fragment is limited to 32 KiB.",
        "engineering_build": "Build the candidate and run fixed native regressions plus candidate tests in a credential-free offline container. Successful validation freezes the artifact."}
    return [types.Tool(name=name, description=descriptions[name], inputSchema=model.model_json_schema()) for name, model in SCHEMAS.items()]


def invoke(name, arguments):
    if name not in TOOLS:
        raise ResearchError("engineering_tool_disabled", "This engineering capability is unavailable", 403)
    values = SCHEMAS[name].model_validate(arguments)
    with SessionLocal() as db:
        run = active(db)
        if name in {"engineering_write_file", "engineering_patch_file", "engineering_build"} and run.status != "developing":
            raise ResearchError("engineering_build_active", "The immutable build snapshot is currently being validated")
        if name == "engineering_context":
            result = {"spec": run.spec, "base_commit": run.base_commit, "last_error": run.error_message,
                "turns_used": run.turn_count, "builds_used": run.build_count}
        elif name == "engineering_read_file":
            result = service.read_file(run, values.path, values.offset)
        elif name == "engineering_search":
            result = service.search(run, values.query, values.path, values.max_results)
        elif name == "engineering_write_file":
            result = service.write_file(run, values.path, values.content)
        elif name == "engineering_patch_file":
            result = service.patch_file(run, values.path, values.old_text, values.new_text)
        else:
            result = service.freeze_build(db, run, cancel_check=cancelled)
        db.commit()
        return result


@server.call_tool()
async def call_tool(name, arguments):
    try:
        result = await asyncio.to_thread(invoke, name, arguments)
    except (ResearchError, ValueError, OSError) as exc:
        result = {"error_code": getattr(exc, "code", "engineering_tool_failed"), "message": str(exc)[-12000:]}
    return [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False, default=str))]


async def main():
    async with stdio_server() as streams:
        await server.run(*streams, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
