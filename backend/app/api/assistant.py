"""Conversations, runs and source documents."""

from typing import Any

from fastapi import APIRouter, File, Form, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from app.api.deps import Db, Me, Reader, Writer
from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, NotFound, TooLarge
from app.memory.context import search_passages
from app.models import AgentRun, Conversation, DocumentChunk, Message, SourceDocument, User
from app.orchestration.planning import MODES
from app.security.ratelimit import limiter
from app.services import ingestion, runs

router = APIRouter(tags=["assistant"])


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=100_000)
    project_id: str | None = None
    conversation_id: str | None = None
    mode: str = "auto"
    document_ids: list[str] = Field([], max_length=20)
    focus_codes: list[str] = Field([], max_length=50)


@router.get("/modes")
def modes(me: Me) -> dict:
    return MODES


@router.post("/messages", status_code=202)
def send(body: MessageIn, db: Db, me: Me) -> dict:
    limiter.check(f"message:{me.id}", 30, 60)
    project_id = body.project_id
    if body.conversation_id:
        project_id = project_id or runs.conversation_for(db, me, body.conversation_id).project_id
    if project_id and not me.can(project_id, "read"):
        raise NotFound("Project not found")
    if project_id and not me.can(project_id, "run_agents"):
        raise Forbidden("Your role on this project does not allow running agents.")
    for document_id in body.document_ids:
        if not project_id:
            raise NotFound("Document not found")
        doc = ingestion.get_document(db, project_id, document_id)
        if doc.status != "ready":
            raise Conflict(f"'{doc.filename}' is {doc.status}. Wait until it is ready.")
    coach = bool((db.get(User, me.id).preferences or {}).get("coach"))
    run = runs.start(db, me, content=body.content, project_id=project_id, conversation_id=body.conversation_id, mode=body.mode,
                     options={"document_ids": body.document_ids, "focus_codes": body.focus_codes, "coach": coach})
    return {"run_id": run.id, "conversation_id": run.conversation_id}


@router.get("/conversations")
def conversations(db: Db, me: Me, project_id: str | None = None) -> list[dict]:
    where = [Conversation.user_id == me.id]
    if project_id:
        where.append(Conversation.project_id == project_id)
    rows = db.scalars(select(Conversation).where(*where).order_by(Conversation.updated_at.desc()).limit(100))
    return [{"id": c.id, "title": c.title, "project_id": c.project_id, "mode": c.mode, "updated_at": c.updated_at.isoformat()}
            for c in rows if not c.project_id or me.can(c.project_id, "read")]


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, db: Db, me: Me) -> dict:
    c = runs.conversation_for(db, me, conversation_id)
    messages = db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.created_at))
    active = db.scalar(select(AgentRun).where(AgentRun.conversation_id == c.id, AgentRun.status.in_(runs.ACTIVE)))
    return {"id": c.id, "title": c.title, "project_id": c.project_id, "mode": c.mode, "active_run": runs.run_dict(db, active) if active else None,
            "messages": [{"id": m.id, "role": m.role, "content": m.content, "run_id": m.run_id, "payload": m.payload,
                          "created_at": m.created_at.isoformat()} for m in messages]}


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(conversation_id: str, db: Db, me: Me) -> None:
    c = runs.conversation_for(db, me, conversation_id)
    if db.scalar(select(AgentRun.id).where(AgentRun.conversation_id == c.id, AgentRun.status.in_(runs.ACTIVE))):
        raise Conflict("Cancel the active run first.")
    db.execute(delete(Conversation).where(Conversation.id == c.id))


@router.get("/runs")
def list_runs(db: Db, me: Me, project_id: str | None = None, limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    where = [runs.visible_runs(me)] + ([AgentRun.project_id == project_id] if project_id else [])
    return [runs.run_dict(db, r) for r in db.scalars(select(AgentRun).where(*where).order_by(AgentRun.created_at.desc()).limit(limit))]


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: Db, me: Me) -> dict:
    return runs.run_dict(db, runs.run_for(db, me, run_id), full=True)


def _may_run(me, run: AgentRun) -> None:
    if run.project_id and not me.can(run.project_id, "run_agents"):
        raise Forbidden("Your role on this project does not allow running agents.")


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, db: Db, me: Me) -> dict:
    _may_run(me, runs.run_for(db, me, run_id))
    return runs.run_dict(db, runs.cancel(db, me, run_id))


@router.post("/runs/{run_id}/retry")
def retry(run_id: str, db: Db, me: Me) -> dict:
    _may_run(me, runs.run_for(db, me, run_id))
    return runs.run_dict(db, runs.retry(db, me, run_id))


# ---------------------------------------------------------------- source documents

P = "/projects/{project_id}"


def _doc(d: SourceDocument) -> dict[str, Any]:
    return {"id": d.id, "filename": d.filename, "kind": d.kind, "extension": d.extension, "size": d.size, "status": d.status, "error": d.error,
            "metadata": d.doc_metadata, "warnings": d.warnings, "created_at": d.created_at.isoformat()}


@router.get(P + "/source-documents")
def documents(project_id: str, db: Db, me: Reader) -> list[dict]:
    return [_doc(d) for d in db.scalars(select(SourceDocument).where(SourceDocument.project_id == project_id).order_by(SourceDocument.created_at.desc()))]


@router.post(P + "/source-documents", status_code=201)
def upload(project_id: str, db: Db, me: Writer, file: UploadFile = File(...), kind: str = Form("document")) -> dict:
    limiter.check(f"upload:{me.id}", 60, 60)
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise TooLarge(f"The file is larger than {get_settings().max_upload_mb} MB.")
    return _doc(ingestion.store_upload(db, project_id, file.filename or "", data, kind, me))


@router.get(P + "/source-documents/{document_id}")
def document(project_id: str, document_id: str, db: Db, me: Reader) -> dict:
    d = ingestion.get_document(db, project_id, document_id)
    chunks = db.scalars(select(DocumentChunk).where(DocumentChunk.document_id == d.id).order_by(DocumentChunk.ordinal))
    return {**_doc(d), "passages": [{"id": c.id, "locator": c.locator, "text": c.text, "suspicious": c.suspicious} for c in chunks]}


@router.post(P + "/source-documents/{document_id}/reprocess")
def reprocess(project_id: str, document_id: str, db: Db, me: Writer) -> dict:
    d = ingestion.get_document(db, project_id, document_id)
    if d.status == "processing":
        raise Conflict("This document is being read.")
    d.status, d.error, d.attempts = "queued", "", 0
    return _doc(d)


@router.delete(P + "/source-documents/{document_id}", status_code=204)
def delete_document(project_id: str, document_id: str, db: Db, me: Writer) -> None:
    ingestion.delete_document(db, project_id, document_id, me)


@router.get(P + "/search")
def search(project_id: str, me: Reader, q: str = Query(min_length=2, max_length=500)) -> list[dict]:
    return search_passages(project_id, q, limit=15)
