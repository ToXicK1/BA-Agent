"""Conversations and runs, from the API's point of view. Execution itself belongs to the worker."""

from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Invalid, NotFound
from app.core.text import clip
from app.models import AgentMessage, AgentRun, AgentTask, Conversation, LlmCall, Message
from app.orchestration.engine import ACTIVE
from app.orchestration.planning import MODES, PLAYBOOK_MODES
from app.security.principal import Principal
from app.services.audit import audit


def conversation_for(db: Session, actor: Principal, conversation_id: str) -> Conversation:
    c = db.get(Conversation, conversation_id)
    if c is None or c.user_id != actor.id or (c.project_id and not actor.can(c.project_id, "read")):
        raise NotFound("Conversation not found")
    return c


def start(db: Session, actor: Principal, *, content: str, project_id: str | None, conversation_id: str | None, mode: str,
          options: dict[str, Any]) -> AgentRun:
    content = content.strip()
    if not content:
        raise Invalid("Write a message.")
    if len(content) > 100_000:
        raise Invalid("The message is too long. Upload it as a document instead.")
    if mode not in MODES:
        raise Invalid(f"Mode must be one of: {', '.join(MODES)}")
    if conversation_id:
        conversation = conversation_for(db, actor, conversation_id)
        if project_id and conversation.project_id and conversation.project_id != project_id:
            raise Invalid("This conversation belongs to another project.")
        conversation.project_id = conversation.project_id or project_id
    else:
        conversation = Conversation(project_id=project_id, user_id=actor.id, title=clip(content.splitlines()[0], 80), mode=mode)
        db.add(conversation)
        db.flush()
    if mode in PLAYBOOK_MODES and mode != "guided_discovery" and not conversation.project_id:
        raise Invalid("Choose a project for this mode.")
    if db.scalar(select(AgentRun.id).where(AgentRun.conversation_id == conversation.id, AgentRun.status.in_(ACTIVE))):
        raise Conflict("The Lead BA is still working on your last message. Wait or cancel it.")
    message = Message(conversation_id=conversation.id, role="user", content=content, payload={"mode": mode, **options})
    db.add(message)
    db.flush()
    run = AgentRun(project_id=conversation.project_id, conversation_id=conversation.id, user_id=actor.id, message_id=message.id,
                   objective=content, mode=mode, options=options)
    db.add(run)
    db.flush()
    message.run_id = run.id
    audit(db, actor, "run.started", project_id=conversation.project_id, entity_type="run", entity_id=run.id, summary=clip(content, 200))
    return run


def run_for(db: Session, actor: Principal, run_id: str) -> AgentRun:
    run = db.get(AgentRun, run_id)
    allowed = run is not None and (actor.can(run.project_id, "read") if run.project_id else run.user_id == actor.id)
    if not allowed:
        raise NotFound("Run not found")
    return run


def cancel(db: Session, actor: Principal, run_id: str) -> AgentRun:
    run = run_for(db, actor, run_id)
    if run.status not in ACTIVE:
        raise Conflict("This run has already finished.")
    run.cancel_requested = True
    if run.status == "queued" and not run.worker_id:
        run.status = "cancelled"
        db.add(Message(conversation_id=run.conversation_id, role="assistant", run_id=run.id, content="Cancelled before it started.", payload={"cancelled": True}))
    audit(db, actor, "run.cancel_requested", project_id=run.project_id, entity_type="run", entity_id=run.id)
    return run


def retry(db: Session, actor: Principal, run_id: str) -> AgentRun:
    """Runs only what did not succeed. Finished tasks and their records are kept."""
    run = run_for(db, actor, run_id)
    if run.status in ACTIVE:
        raise Conflict("This run is still active.")
    if db.scalar(select(AgentRun.id).where(AgentRun.conversation_id == run.conversation_id, AgentRun.status.in_(ACTIVE))):
        raise Conflict("Another request in this conversation is active.")
    again = [t for t in db.scalars(select(AgentTask).where(AgentTask.run_id == run.id, AgentTask.kind == "work"))
             if t.status in ("failed", "cancelled", "needs_information") or (t.error or {}).get("code") == "dependency_failed"]
    has_tasks = db.scalar(select(func.count()).select_from(AgentTask).where(AgentTask.run_id == run.id))
    if has_tasks and not again and run.status != "failed":
        raise Conflict("Nothing in this run needs to be repeated.")
    for t in again:
        t.status, t.validation_status, t.error, t.attempt, t.revision = "pending", "pending", None, 0, 0
    run.status, run.error, run.cancel_requested = "queued", None, False
    run.worker_id, run.lease_until, run.finished_at, run.recoveries = "", None, None, 0
    audit(db, actor, "run.retried", project_id=run.project_id, entity_type="run", entity_id=run.id)
    return run


def run_dict(db: Session, run: AgentRun, *, full: bool = False) -> dict[str, Any]:
    usage = db.execute(select(func.coalesce(func.sum(LlmCall.input_tokens), 0), func.coalesce(func.sum(LlmCall.output_tokens), 0), func.count())
                       .where(LlmCall.run_id == run.id)).one()
    out = {
        "id": run.id, "project_id": run.project_id, "conversation_id": run.conversation_id, "objective": run.objective, "mode": run.mode,
        "status": run.status, "understanding": (run.plan or {}).get("understanding", ""), "error": run.error, "round": run.round,
        "cancel_requested": run.cancel_requested, "recoveries": run.recoveries, "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None, "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "usage": {"input_tokens": int(usage[0]), "output_tokens": int(usage[1]), "calls": int(usage[2])},
    }
    tasks = db.scalars(select(AgentTask).where(AgentTask.run_id == run.id).order_by(AgentTask.created_at))
    out["tasks"] = [{
        "id": t.id, "key": t.key, "kind": t.kind, "parent_id": t.parent_id, "agent": t.agent_key, "objective": t.objective, "depends_on": t.depends_on,
        "condition": t.condition, "inputs": t.inputs, "output_schema": t.output_schema, "status": t.status, "validation_status": t.validation_status,
        "attempt": t.attempt, "revision": t.revision, "error": t.error, "committed": t.committed, "review": t.review,
        "summary": (t.output or {}).get("summary", ""), "started_at": t.started_at.isoformat() if t.started_at else None,
        "finished_at": t.finished_at.isoformat() if t.finished_at else None, **({"output": t.output} if full else {}),
    } for t in tasks]
    if full:
        out["limits"] = run.limits
        out["messages"] = [{"id": m.id, "at": m.created_at.isoformat(), "sender": m.sender, "recipient": m.recipient, "type": m.type, "task_id": m.task_id,
                            "payload": m.payload} for m in db.scalars(select(AgentMessage).where(AgentMessage.run_id == run.id).order_by(AgentMessage.created_at))]
        out["calls"] = [call_dict(c) for c in db.scalars(select(LlmCall).where(LlmCall.run_id == run.id).order_by(LlmCall.at))]
    return out


def call_dict(c: LlmCall) -> dict[str, Any]:
    return {"id": c.id, "at": c.at.isoformat(), "agent": c.agent_key, "provider": c.provider, "model": c.model, "purpose": c.purpose, "task_id": c.task_id,
            "input_tokens": c.input_tokens, "output_tokens": c.output_tokens, "latency_ms": c.latency_ms, "status": c.status, "error": c.error,
            "is_fallback": c.is_fallback}


def visible_runs(actor: Principal):
    """SQL filter: runs in the caller's projects, plus their own runs outside any project."""
    return or_(AgentRun.project_id.in_(list(actor.memberships) or [""]), (AgentRun.project_id.is_(None)) & (AgentRun.user_id == actor.id))


def release_worker(db: Session, worker_id: str) -> None:
    """Called at a clean shutdown so another worker resumes immediately."""
    db.execute(update(AgentRun).where(AgentRun.worker_id == worker_id, AgentRun.status.in_(ACTIVE)).values(worker_id="", lease_until=None))
