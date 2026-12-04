"""Agents, providers, models, settings, templates, dashboard and the global audit log."""

from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select

from app.agents import config as agent_config
from app.agents.contracts import OUTPUTS
from app.api.deps import Admin, Db, Me
from app.api.projects import audit_dict
from app.core.config import get_settings
from app.core.errors import Conflict, Invalid, NotFound
from app.database.base import now
from app.database.session import session_scope
from app.integrations.llm.base import LlmError
from app.integrations.llm.registry import ADAPTERS, build_adapter
from app.models import AgentRun, AgentTask, AuditEvent, LlmCall, LlmModel, LlmProvider, Project
from app.security.crypto import decrypt, encrypt
from app.security.netguard import _public_address
from app.services import guidance, runs, templates
from app.services import settings as app_settings
from app.services.audit import audit

router = APIRouter(tags=["administration"])


class ProviderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    kind: str
    base_url: str = Field("", max_length=400)
    api_key: str | None = Field(None, max_length=2000)  # None keeps the saved key, "" removes it
    enabled: bool = True
    max_concurrency: int = Field(4, ge=1, le=50)


class ModelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_name: str = Field(min_length=1, max_length=200)
    label: str = Field("", max_length=200)
    purpose: str = Field("chat", pattern="^(chat|embedding)$")
    context_tokens: int = Field(32_000, ge=1000, le=10_000_000)
    max_output_tokens: int = Field(8_000, ge=256, le=200_000)
    options: dict[str, Any] = {}
    enabled: bool = True


def _check_url(url: str) -> None:
    if not url:
        return
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username:
        raise Invalid("The address must start with http:// or https:// and contain no credentials.")
    if not get_settings().allow_private_llm_hosts:
        _public_address(parts.hostname, parts.port or 443)


def _model(m: LlmModel) -> dict:
    return {"id": m.id, "provider_id": m.provider_id, "model_name": m.model_name, "label": m.label or m.model_name, "purpose": m.purpose,
            "context_tokens": m.context_tokens, "max_output_tokens": m.max_output_tokens, "options": m.options, "enabled": m.enabled}


def _provider(db, p: LlmProvider) -> dict:
    """The key itself never leaves the server, only whether one is saved."""
    return {"id": p.id, "name": p.name, "kind": p.kind, "base_url": p.base_url, "has_key": bool(p.api_key_encrypted), "enabled": p.enabled,
            "max_concurrency": p.max_concurrency, "health": p.health,
            "models": [_model(m) for m in db.scalars(select(LlmModel).where(LlmModel.provider_id == p.id).order_by(LlmModel.model_name))]}


def _get_provider(db, provider_id: str) -> LlmProvider:
    p = db.get(LlmProvider, provider_id)
    if p is None:
        raise NotFound("Provider not found")
    return p


@router.get("/providers")
def providers(db: Db, me: Admin) -> dict:
    return {"kinds": sorted(ADAPTERS), "items": [_provider(db, p) for p in db.scalars(select(LlmProvider).order_by(LlmProvider.name))]}


@router.post("/providers", status_code=201)
def add_provider(body: ProviderIn, db: Db, me: Admin) -> dict:
    _validate_provider(db, body, None)
    p = LlmProvider(name=body.name, kind=body.kind, base_url=body.base_url.strip(), api_key_encrypted=encrypt(body.api_key or ""),
                    enabled=body.enabled, max_concurrency=body.max_concurrency)
    db.add(p)
    db.flush()
    audit(db, me, "provider.created", entity_type="llm_provider", entity_id=p.id, summary=p.name)
    return _provider(db, p)


def _validate_provider(db, body: ProviderIn, current: str | None) -> None:
    if body.kind not in ADAPTERS:
        raise Invalid(f"Kind must be one of: {', '.join(sorted(ADAPTERS))}")
    if body.kind == "openai_compatible" and not body.base_url.strip():
        raise Invalid("Enter the base URL, for example http://localhost:11434/v1")
    _check_url(body.base_url.strip())
    other = db.scalar(select(LlmProvider.id).where(LlmProvider.name == body.name))
    if other and other != current:
        raise Conflict("A provider with this name exists.")


@router.put("/providers/{provider_id}")
def change_provider(provider_id: str, body: ProviderIn, db: Db, me: Admin) -> dict:
    p = _get_provider(db, provider_id)
    _validate_provider(db, body, provider_id)
    if body.base_url.strip() != p.base_url and body.api_key is None and p.api_key_encrypted:
        raise Invalid("Enter the API key again when you change the address, so it is not sent to a new server by accident.")
    p.name, p.kind, p.base_url, p.enabled, p.max_concurrency = body.name, body.kind, body.base_url.strip(), body.enabled, body.max_concurrency
    if body.api_key is not None:
        p.api_key_encrypted = encrypt(body.api_key)
    audit(db, me, "provider.updated", entity_type="llm_provider", entity_id=p.id, summary=p.name, detail={"key_changed": body.api_key is not None})
    return _provider(db, p)


@router.delete("/providers/{provider_id}", status_code=204)
def delete_provider(provider_id: str, db: Db, me: Admin) -> None:
    p = _get_provider(db, provider_id)
    audit(db, me, "provider.deleted", entity_type="llm_provider", entity_id=p.id, summary=p.name)
    db.delete(p)


@router.post("/providers/{provider_id}/check")
def check_provider(provider_id: str, me: Admin) -> dict:
    """Health check and model discovery with the real provider. No transaction is open during the call."""
    with session_scope() as db:
        p = _get_provider(db, provider_id)
        kind, url, key = p.kind, p.base_url, decrypt(p.api_key_encrypted)
    try:
        models = build_adapter(kind, url, key).list_models()
        health: dict[str, Any] = {"ok": True, "message": f"Connected. {len(models)} models available.", "at": now().isoformat()}
    except LlmError as exc:
        models, health = [], {"ok": False, "message": exc.message, "at": now().isoformat()}
    with session_scope() as db:
        _get_provider(db, provider_id).health = health
    return {"health": health, "models": models}


@router.post("/providers/{provider_id}/models", status_code=201)
def add_model(provider_id: str, body: ModelIn, db: Db, me: Admin) -> dict:
    _get_provider(db, provider_id)
    if db.scalar(select(LlmModel.id).where(LlmModel.provider_id == provider_id, LlmModel.model_name == body.model_name)):
        raise Conflict("This model is already added.")
    m = LlmModel(provider_id=provider_id, **body.model_dump())
    db.add(m)
    db.flush()
    audit(db, me, "model.created", entity_type="llm_model", entity_id=m.id, summary=m.model_name)
    return _model(m)


@router.put("/models/{model_id}")
def change_model(model_id: str, body: ModelIn, db: Db, me: Admin) -> dict:
    m = db.get(LlmModel, model_id)
    if m is None:
        raise NotFound("Model not found")
    for k, v in body.model_dump().items():
        setattr(m, k, v)
    audit(db, me, "model.updated", entity_type="llm_model", entity_id=m.id, summary=m.model_name)
    return _model(m)


@router.delete("/models/{model_id}", status_code=204)
def delete_model(model_id: str, db: Db, me: Admin) -> None:
    m = db.get(LlmModel, model_id)
    if m is None:
        raise NotFound("Model not found")
    audit(db, me, "model.deleted", entity_type="llm_model", entity_id=m.id, summary=m.model_name)
    db.delete(m)


# ---------------------------------------------------------------- settings


@router.get("/settings")
def get_all(db: Db, me: Admin) -> dict:
    research = app_settings.get_setting(db, "research")
    research["has_key"] = bool(research.pop("api_key_encrypted"))
    return {"models": app_settings.get_setting(db, "models"), "limits": app_settings.get_setting(db, "limits"), "research": research}


@router.put("/settings/{key}")
def put(key: str, body: dict[str, Any], db: Db, me: Admin) -> dict:
    if key not in app_settings.SCHEMAS:
        raise NotFound("Unknown setting")
    if key == "research":
        body.pop("has_key", None)
        body.pop("api_key_encrypted", None)
        if (api_key := body.pop("api_key", None)) is not None:
            body["api_key_encrypted"] = encrypt(str(api_key))
        _check_url(str(body.get("url") or ""))
    if key == "models":
        ids = [v for k, v in body.items() if k != "profiles" and v] + [v for v in (body.get("profiles") or {}).values() if v]
        known = set(db.scalars(select(LlmModel.id).where(LlmModel.id.in_(ids or [""]))))
        if set(ids) - known:
            raise Invalid("A chosen model no longer exists.")
    app_settings.put_setting(db, key, body)
    audit(db, me, "settings.updated", entity_type="setting", entity_id=key, summary=key)
    return get_all(db, me)


@router.get("/setup-state")
def setup_state(db: Db, me: Me) -> dict:
    """Lets every user see why the assistant cannot answer yet."""
    models = app_settings.get_setting(db, "models")
    ready = db.scalar(select(func.count()).select_from(LlmModel).join(LlmProvider, LlmProvider.id == LlmModel.provider_id).where(
        LlmModel.id == models["default"], LlmModel.enabled, LlmProvider.enabled)) if models["default"] else 0
    return {"llm_ready": bool(ready), "research_ready": app_settings.get_setting(db, "research")["provider"] != "none"}


# ---------------------------------------------------------------- agents


@router.get("/agents")
def agents(db: Db, me: Me) -> list[dict]:
    """Configuration plus real activity. Nothing here is estimated."""
    since = now() - timedelta(days=30)
    usage = {r[0]: r[1:] for r in db.execute(select(
        LlmCall.agent_key, func.count(), func.sum(LlmCall.input_tokens), func.sum(LlmCall.output_tokens),
        func.sum(case((LlmCall.status != "ok", 1), else_=0))).where(LlmCall.at > since).group_by(LlmCall.agent_key))}
    tasks: dict[str, dict[str, int]] = {}
    for key, status, n in db.execute(select(AgentTask.agent_key, AgentTask.status, func.count()).where(AgentTask.created_at > since).group_by(
            AgentTask.agent_key, AgentTask.status)):
        tasks.setdefault(key, {})[status] = n
    defaults = agent_config.defaults()
    out = []
    for key, c in agent_config.load_all(db).items():
        u = usage.get(key, (0, 0, 0, 0))
        out.append({**c.model_dump(), "customised": c != defaults[key], "output_schema": OUTPUTS[key].__name__ if key in OUTPUTS else "ExecutionPlan",
                    "default_write": defaults[key].write, "tasks": tasks.get(key, {}),
                    "usage": {"calls": u[0], "input_tokens": int(u[1] or 0), "output_tokens": int(u[2] or 0), "errors": int(u[3] or 0)}})
    return sorted(out, key=lambda a: (a["key"] != "supervisor", a["name"]))


@router.patch("/agents/{key}")
def change_agent(key: str, body: dict[str, Any], db: Db, me: Admin) -> dict:
    updated = agent_config.save(db, key, body, me.id)
    audit(db, me, "agent.updated", entity_type="agent", entity_id=key, summary=", ".join(body))
    return updated.model_dump()


@router.post("/agents/{key}/reset")
def reset_agent(key: str, db: Db, me: Admin) -> dict:
    agent_config.load(db, key)
    audit(db, me, "agent.reset", entity_type="agent", entity_id=key)
    return agent_config.reset(db, key).model_dump()


# ---------------------------------------------------------------- templates


@router.get("/templates")
def list_templates(db: Db, me: Me) -> dict:
    base = templates.defaults()
    return {"items": [{**t.model_dump(), "customised": t != base[k]} for k, t in templates.all_templates(db).items()],
            "data_sources": sorted(templates.DATA)}


@router.put("/templates/{doc_type}")
def put_template(doc_type: str, body: dict[str, Any], db: Db, me: Admin) -> dict:
    body.pop("customised", None)
    t = templates.save_template(db, doc_type, body, me.id)
    audit(db, me, "template.updated", entity_type="template", entity_id=doc_type, summary=t.name)
    return t.model_dump()


@router.delete("/templates/{doc_type}", status_code=204)
def reset_template(doc_type: str, db: Db, me: Admin) -> None:
    templates.reset_template(db, doc_type)
    audit(db, me, "template.reset", entity_type="template", entity_id=doc_type)


# ---------------------------------------------------------------- dashboard and audit


@router.get("/dashboard")
def dashboard(db: Db, me: Me) -> dict:
    rows = db.scalars(select(Project).where(Project.id.in_(list(me.memberships) or [""]), Project.status == "active").order_by(Project.updated_at.desc()))
    items = []
    for p in rows:
        o = guidance.overview(db, p.id)
        c = o["counts"]

        def status(key: str, *names: str, counts: dict = c) -> int:
            return sum(counts[key]["by_status"].get(n, 0) for n in names)

        items.append({
            "project": o["project"], "open_questions": status("open_question", "open"), "requirements": c["requirement"]["total"],
            "requirements_draft": status("requirement", "draft"), "requirements_awaiting": status("requirement", "in_review"),
            "requirements_approved": status("requirement", "approved"), "pending_approvals": o["pending_approvals"],
            "open_changes": status("change_request", "submitted", "in_review"), "stories": c["user_story"]["by_status"], "stories_total": c["user_story"]["total"],
            "quality": o["quality"]["average"], "quality_issues": o["quality"]["issues"], "coverage": o["coverage"], "gaps": o["gaps"], "uat": o["uat"],
            "next_action": o["next_actions"][0], "active_runs": o["active_runs"]})
    recent = db.scalars(select(AgentTask).join(AgentRun, AgentRun.id == AgentTask.run_id).where(runs.visible_runs(me)).order_by(
        AgentTask.updated_at.desc()).limit(12))
    names = {k: a.name for k, a in agent_config.defaults().items()}
    return {"projects": items, "activity": [
        {"id": t.id, "run_id": t.run_id, "project_id": t.project_id, "agent": names.get(t.agent_key, t.agent_key), "kind": t.kind, "objective": t.objective[:200],
         "status": t.status, "validation_status": t.validation_status, "at": t.updated_at.isoformat()} for t in recent]}


@router.get("/audit")
def global_audit(db: Db, me: Admin, limit: int = Query(200, ge=1, le=1000)) -> list[dict]:
    """Platform events only. Project events stay visible to that project's members."""
    return [audit_dict(e) for e in db.scalars(select(AuditEvent).where(AuditEvent.project_id.is_(None)).order_by(AuditEvent.at.desc()).limit(limit))]


@router.get("/llm-calls")
def llm_calls(db: Db, me: Me, limit: int = Query(100, ge=1, le=500)) -> list[dict]:
    visible = select(AgentRun.id).where(runs.visible_runs(me))
    return [runs.call_dict(c) for c in db.scalars(select(LlmCall).where(LlmCall.run_id.in_(visible)).order_by(LlmCall.at.desc()).limit(limit))]
