"""Human-approved engineering specifications; filesystem tools never receive shell authority."""
from datetime import UTC, datetime
import os
import tempfile
from pathlib import Path
import subprocess
from uuid import uuid4
from sqlalchemy import func, select
from src.models.tables import ResearchTopic, CodexConversation, CodexConfiguration
from src.research import service as research
from src.research.engineering_models import EngineeringRun, RuntimeArtifact
from src.research.engineering_schemas import EngineeringSpec, EngineeringRunOut, RuntimeArtifactOut, ALLOWED_ENGINEERING_PATHS
from src.research.artifact_runtime import REPOSITORY, storage_root, runner_image, run_container, digest, docker_environment, open_regular, read_json_output
from src.services.prepared_dataset_service import PREPARED_FLOAT_FIELDS, PREPARED_INTEGER_FIELDS

ACTIVE = {"queued", "developing", "validating", "ready", "researching", "uncertain"}


def set_status(db, run, status):
    if run.status != status:
        with db.no_autoflush:
            topic = research.get(db, ResearchTopic, run.topic_id, lock=True)
        run.status = status
        topic.updated_at = datetime.now(UTC)


def git(*arguments, cwd=REPOSITORY):
    result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *arguments],
        cwd=cwd, capture_output=True, text=True, check=True, timeout=30, env=docker_environment())
    return result.stdout.strip()


def public(run):
    values = research.row(run)
    return EngineeringRunOut.model_validate({key: values[key] for key in EngineeringRunOut.model_fields}).model_dump(mode="json")


def preparation():
    return {"base_commit": git("rev-parse", "HEAD"), "allowed_paths": list(ALLOWED_ENGINEERING_PATHS),
        "supported_features": list(PREPARED_FLOAT_FIELDS), "candidate_test_path": "backend/tests/test_engineering_candidate.py"}


def list_runs(db, topic_id):
    research.get(db, ResearchTopic, topic_id)
    rows = db.scalars(select(EngineeringRun).where(EngineeringRun.topic_id == topic_id).order_by(EngineeringRun.revision.desc()).limit(20))
    return {"items": [public(row) for row in rows], "preparation": preparation()}


def save_spec(db, topic_id, spec, key):
    from src.codex.scope import check_write
    check_write(db, topic_id)
    def action():
        from src.research.projects import scope_lock
        scope_lock(db)
        research.get(db, ResearchTopic, topic_id, lock=True)
        if db.scalar(select(EngineeringRun.id).where(EngineeringRun.topic_id == topic_id, EngineeringRun.status.in_(ACTIVE)).limit(1)):
            raise research.ResearchError("engineering_active", "Finish or cancel the existing engineering run first")
        if git("rev-parse", spec.base_commit + "^{commit}") != spec.base_commit:
            raise research.ResearchError("invalid_base_commit", "The approved base commit is unavailable")
        if set(spec.required_features) - set(PREPARED_FLOAT_FIELDS):
            raise research.ResearchError("unsupported_features", "New data fields require separate platform development", 422)
        research.validate_engineering_research_plan(db, topic_id, spec.research_plan)
        revision = 1 + (db.scalar(select(func.max(EngineeringRun.revision)).where(EngineeringRun.topic_id == topic_id)) or 0)
        run = EngineeringRun(topic_id=topic_id, revision=revision, spec=spec.model_dump(mode="json"), base_commit=spec.base_commit)
        db.add(run); db.flush()
        db.get(ResearchTopic, topic_id).updated_at = datetime.now(UTC)
        return public(run)
    return research.mutation(db, f"engineering_spec:{topic_id}", key, spec.model_dump(mode="json"), action)


def approve(db, topic_id, run_id, key):
    from src.codex.scope import actor
    if not (actor.get() or {}).get("human"):
        raise research.ResearchError("human_approval_required", "Engineering approval is a local browser action", 403)
    def action():
        from src.research.projects import scope_lock
        scope_lock(db)
        research.get(db, ResearchTopic, topic_id, lock=True)
        run = research.get(db, EngineeringRun, run_id, lock=True)
        if run.topic_id != topic_id or run.status != "draft":
            raise research.ResearchError("engineering_not_draft", "Only this topic's draft can be approved")
        spec = EngineeringSpec.model_validate(run.spec)
        from src.codex.service import validate_model
        validate_model(db, spec.model, spec.effort)
        if git("rev-parse", spec.base_commit + "^{commit}") != run.base_commit:
            raise research.ResearchError("invalid_base_commit", "Base commit changed")
        frozen = research.validate_engineering_research_plan(db, topic_id, spec.research_plan)
        from src.codex import service as codex
        from src.codex.schemas import ConfigurationInput
        conversation = db.get(CodexConversation, topic_id)
        existing_config = db.get(CodexConfiguration, conversation.config_id) if conversation and conversation.config_id else None
        config = codex.configure(db, topic_id, ConfigurationInput(model=spec.model, effort=spec.effort,
            max_auto_turns=(4 if spec.research_plan.get("kind") == "signal_effectiveness"
                else int(frozen["spec"]["search_policy"]["maxRounds"]) + 2),
            max_auto_tokens=existing_config.max_auto_tokens if existing_config else None,
            timeout_seconds=spec.turn_timeout_seconds), "engineering-config:" + run.id)
        run.approval_snapshot = {"spec": spec.model_dump(mode="json"), "research_plan": frozen,
            "runner_image": runner_image(), "approved_paths": spec.allowed_paths, "analysis_config_id": config["id"]}
        from src.research import context_service
        run.approval_snapshot = {**run.approval_snapshot,
            'research_context': context_service.snapshot(db, context_service.resolve_scope(db, 'topic', topic_id))}
        run.approved_at = datetime.now(UTC); set_status(db, run, "queued")
        return public(run)
    return research.mutation(db, f"engineering_approve:{topic_id}", key, {"run_id": run_id}, action)


def control(db, topic_id, run_id, action, key):
    from src.codex.scope import actor
    if not (actor.get() or {}).get("human"):
        raise research.ResearchError("human_control_required", "Engineering control is a local browser action", 403)
    def change():
        from src.research.projects import scope_lock
        scope_lock(db)
        research.get(db, ResearchTopic, topic_id, lock=True)
        run = research.get(db, EngineeringRun, run_id, lock=True)
        if run.topic_id != topic_id:
            raise research.ResearchError("wrong_topic", "Engineering belongs to another topic", 403)
        if action == "cancel":
            if not run.cancel_requested:
                db.get(ResearchTopic, topic_id).updated_at = datetime.now(UTC)
            run.cancel_requested = True
            if run.status in {"researching", "awaiting_adoption"}:
                research.cancel(db, topic_id, "topic", topic_id, f"engineering-cancel:{run.id}:{run.generation}")
                set_status(db, run, "cancelled"); run.generation += 1
            elif run.status in {"draft", "queued", "failed", "ready"}:
                set_status(db, run, "cancelled"); run.generation += 1
        elif run.status in {"failed", "cancelled"} and run.approved_at:
            artifact = db.scalar(select(RuntimeArtifact).where(RuntimeArtifact.engineering_run_id == run.id))
            if artifact:
                from src.research.artifact_runtime import require_artifact
                require_artifact(db, artifact.id, topic_id)
                set_status(db, run, "ready"); run.cancel_requested = False; run.generation += 1
                run.error_code = None; run.error_message = None
                return public(run)
            spec = EngineeringSpec.model_validate(run.spec)
            if run.turn_count >= spec.max_turns or run.build_count >= spec.max_builds:
                raise research.ResearchError("engineering_budget_exhausted", "Create and approve a new specification to increase the budget")
            set_status(db, run, "queued"); run.cancel_requested = False; run.generation += 1
            run.error_code = None; run.error_message = None
        else:
            raise research.ResearchError("engineering_not_retryable", "Stop an uncertain operation before retrying it")
        return public(run)
    return research.mutation(db, f"engineering_control:{topic_id}", key, {"run_id": run_id, "action": action}, change)


def worktree(run):
    root = storage_root(); root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / "worktrees" / run.id
    if run.worktree_path:
        if Path(run.worktree_path) != path or path.is_symlink() or not path.is_dir():
            raise research.ResearchError("engineering_worktree_invalid", "Managed worktree is missing or changed")
        return path
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.exists():
        if git("rev-parse", "HEAD", cwd=path) != run.base_commit:
            raise research.ResearchError("engineering_worktree_uncertain", "Existing worktree needs reconciliation")
    else:
        git("worktree", "add", "-b", "codex/research-" + run.id, str(path), run.base_commit)
    run.worktree_path = str(path)
    return path


READ_ROOTS = ("backend/native", "backend/tests", "backend/src/services/strategy_registry.py", "backend/src/services/strategy_types.py",
    "backend/src/services/prepared_dataset_service.py", "AGENTS.md", "README.md", "README.zh-CN.md")


def checked_path(run, relative, *, write=False):
    path = Path(relative)
    if write and relative == "backend/native/setup.py":
        raise research.ResearchError("dependency_change_requires_approval", "Build configuration and dependencies require separate platform integration", 403)
    if path.is_absolute() or not path.parts or any(part in {"..", ".git", ".env"} or part.startswith(".env.") for part in path.parts):
        raise research.ResearchError("engineering_path_forbidden", "Use a permitted repository-relative source path", 403)
    allowed = run.approval_snapshot["approved_paths"] if write else READ_ROOTS
    if not any(relative == root or relative.startswith(root + "/") for root in allowed):
        raise research.ResearchError("engineering_path_forbidden", "Path is outside the approved file boundary", 403)
    root = worktree(run)
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink() or (os.name == "nt" and current.is_junction()):
            raise research.ResearchError("engineering_symlink_forbidden", "Symlinks are forbidden in engineering file operations", 403)
    if not current.resolve().is_relative_to(root.resolve()):
        raise research.ResearchError("engineering_path_forbidden", "Resolved path leaves the worktree", 403)
    return current


def read_file(run, relative, offset=0):
    path = checked_path(run, relative)
    if path.is_dir():
        return {"path": relative, "entries": sorted(item.name + ("/" if item.is_dir() else "") for item in path.iterdir())[:200]}
    if path.stat().st_size > 1024 * 1024:
        raise research.ResearchError("engineering_file_too_large", "Read a smaller source file")
    text = path.read_text(encoding="utf-8")
    return {"path": relative, "text": text[offset:offset + 24000], "next_offset": offset + 24000 if len(text) > offset + 24000 else None}


def search(run, query, relative="backend/native/src", max_results=30):
    if not query or len(query) > 200 or not 1 <= max_results <= 100:
        raise research.ResearchError("engineering_search_invalid", "Search requires a literal query up to 200 characters and 1–100 results")
    target = checked_path(run, relative)
    root = worktree(run)
    matches = []; scanned = 0; inspected = 0; truncated = False
    def files():
        if target.is_file():
            yield target
            return
        for folder, directories, names in os.walk(target, followlinks=False):
            directories.sort()
            for name in directories:
                checked_path(run, Path(folder, name).relative_to(root).as_posix())
            for name in sorted(names):
                yield Path(folder, name)
    for path in files():
        inspected += 1
        if inspected > 1000 or scanned >= 200:
            truncated = True; break
        path = checked_path(run, path.relative_to(root).as_posix())
        if path.suffix not in {".c", ".cpp", ".h", ".hpp", ".py", ".md", ".txt", ".json", ".toml"}:
            continue
        with open_regular(path, max_size=1024 * 1024) as stream:
            content = stream.read().decode("utf-8", errors="replace")
        scanned += 1
        for number, line in enumerate(content.splitlines(), 1):
            position = line.find(query)
            if position < 0:
                continue
            if len(matches) == max_results:
                truncated = True; break
            start = max(0, position - 100)
            matches.append({"path": path.relative_to(root).as_posix(), "line": number, "text": line[start:start + 400]})
        if truncated:
            break
    return {"path": relative, "query": query, "matches": matches, "files_scanned": scanned, "truncated": truncated}


def write_file(run, relative, content, *, max_size=128 * 1024):
    path = checked_path(run, relative, write=True)
    if len(content.encode()) > max_size:
        raise research.ResearchError("engineering_file_too_large", "Source content exceeds the allowed file size")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Replace the directory entry without opening an existing link or hard link.
    fd, staging = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
        os.replace(staging, path)
    finally:
        Path(staging).unlink(missing_ok=True)
    return {"path": relative, "sha256": digest(path)}


def patch_file(run, relative, old_text, new_text):
    path = checked_path(run, relative, write=True)
    if not old_text or max(len(old_text.encode()), len(new_text.encode())) > 32768:
        raise research.ResearchError("engineering_patch_invalid", "Patch fragments require nonempty old text and at most 32 KiB each")
    if path.stat().st_size > 1024 * 1024:
        raise research.ResearchError("engineering_file_too_large", "Patch target exceeds 1 MiB")
    content = path.read_text(encoding="utf-8")
    if content.count(old_text) != 1:
        raise research.ResearchError("engineering_patch_ambiguous", "Old text must match exactly one source fragment")
    return write_file(run, relative, content.replace(old_text, new_text, 1), max_size=1024 * 1024)


def freeze_build(db, run, *, cancel_check=None):
    spec = EngineeringSpec.model_validate(run.spec)
    if run.build_count >= spec.max_builds:
        raise research.ResearchError("engineering_budget_exhausted", "The approved build budget is exhausted")
    path = worktree(run)
    changed = sorted(set(git("diff", "--name-only", run.base_commit, cwd=path).splitlines()
        + git("ls-files", "--others", "--exclude-standard", cwd=path).splitlines()))
    if not changed:
        raise research.ResearchError("engineering_no_changes", "Implement and test the candidate before building")
    for relative in changed:
        checked_path(run, relative, write=True)
    test = checked_path(run, "backend/tests/test_engineering_candidate.py", write=True)
    if not test.is_file():
        raise research.ResearchError("engineering_test_missing", "A focused candidate regression test is required")
    for item in (path / "backend/native").rglob("*"):
        if item.is_symlink():
            raise research.ResearchError("engineering_symlink_forbidden", "Native build inputs must not contain symlinks")
    run.build_count += 1; set_status(db, run, "validating"); db.commit()
    git("add", "--", *changed, cwd=path)
    if git("diff", "--cached", "--name-only", cwd=path):
        git("-c", "user.name=Quant Research", "-c", "user.email=quant@localhost", "commit", "-m", f"Research candidate {run.id}", cwd=path)
    run.source_commit = git("rev-parse", "HEAD", cwd=path)
    source_hash = run.source_commit
    baseline = storage_root() / "baselines" / run.id
    if not baseline.exists():
        baseline.parent.mkdir(parents=True, exist_ok=True)
        git("worktree", "add", "--detach", str(baseline), run.base_commit)
    output = storage_root() / "builds" / run.id / str(run.build_count)
    try:
        run_container(image=run.approval_snapshot["runner_image"], operation="build",
            mounts=[(path / "backend/native", "/source/backend/native"),
                (test, "/source/backend/tests/test_engineering_candidate.py"), (baseline / "backend/native", "/base-native")],
            output=output, request={"strategy_type": spec.strategy_type, "source_hash": source_hash,
                "required_capability": "observe_market" if spec.research_plan.get("kind") == "signal_effectiveness" else "backtest"},
            timeout=min(1800, spec.max_duration_seconds), cancel_check=cancel_check, name="quant-engineering-build-" + run.id)
        if cancel_check and cancel_check():
            raise research.ResearchError("engineering_cancelled", "Engineering was stopped before artifact publication")
        with db.no_autoflush:
            research.get(db, ResearchTopic, run.topic_id, lock=True)
            db.refresh(run, ["status", "cancel_requested"])
        if run.cancel_requested:
            raise research.ResearchError("engineering_cancelled", "Engineering was stopped before artifact publication")
        manifest = read_json_output(output / "manifest.json")
        if spec.research_plan.get("kind") == "signal_effectiveness" and "observe_market" not in manifest.get("capabilities", []):
            raise research.ResearchError("engineering_observation_unavailable", "Signal research requires a tested observation entrypoint")
        entry = manifest["catalog_entry"]
        if (entry["strategy_type"] != spec.strategy_type or entry["parameter_schema"] != spec.parameter_contract
                or set(entry["required_features"]) != set(spec.required_features) or manifest["abi_version"] != 3
                or entry["history_length"] != spec.history_length or manifest["build_id"] != run.source_commit):
            raise research.ResearchError("engineering_contract_changed", "Candidate descriptor differs from the approved parameter/data contract")
        wheels = list(output.glob("quant_kernel-*.whl"))
        if len(wheels) != 1 or wheels[0].is_symlink():
            raise research.ResearchError("engineering_artifact_invalid", "Build must produce one regular wheel")
        manifest.update(runner_image=run.approval_snapshot["runner_image"], source_hash=source_hash,
            approved_rules=spec.rules, acceptance_criteria=spec.acceptance_criteria)
        artifact = RuntimeArtifact(engineering_run_id=run.id, topic_id=run.topic_id, strategy_type=spec.strategy_type,
            algorithm_revision=int(entry["algorithm_revision"]), source_commit=run.source_commit,
            artifact_sha256=digest(wheels[0]), storage_path=str(wheels[0]), manifest=manifest)
        db.add(artifact); db.flush()
        run.result = {"artifact_id": artifact.id, "manifest": manifest, "diff": git("diff", run.base_commit, "HEAD", "--stat", cwd=path),
            "tests_passed": True, "source_commit": run.source_commit}
        set_status(db, run, "ready"); run.error_code = None; run.error_message = None
        db.commit()
        return run.result
    except (research.ResearchError, OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
        db.rollback(); run = research.get(db, EngineeringRun, run.id)
        set_status(db, run, "cancelled" if run.cancel_requested else "developing")
        run.error_code = getattr(exc, "code", "engineering_build_failed")
        run.error_message = str(exc)[-12000:]; db.commit()
        raise


def evidence(db, topic_id, run_id, kind, offset=0, limit=20000):
    run = research.get(db, EngineeringRun, run_id)
    if run.topic_id != topic_id:
        raise research.ResearchError("wrong_topic", "Engineering belongs to another topic", 403)
    if kind == "diff":
        content = git("diff", run.base_commit, "--", *run.spec["allowed_paths"], cwd=worktree(run))
    else:
        log = storage_root() / "builds" / run.id / str(run.build_count) / "execution.log"
        if log.exists() or log.is_symlink():
            with open_regular(log, max_size=8 * 1024 * 1024) as stream:
                content = stream.read().decode("utf-8", errors="replace")
        else:
            content = ""
    return {"kind": kind, "text": content[offset:offset + limit], "offset": offset,
        "next_offset": offset + limit if len(content) > offset + limit else None, "total_chars": len(content)}
