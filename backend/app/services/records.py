"""Create, change, version, link and source structured records. All writes go through here."""

from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Invalid, NotFound
from app.database.base import now
from app.models import Approval, CodeCounter, RecordVersion, SourceRef, TraceLink
from app.security.principal import Principal
from app.services.audit import audit
from app.services.entities import ENTITIES, REQ_PREFIX, EntityType, entity

LOCKED = ("approved", "in_review")
LINK_TYPES = ("derives", "depends_on", "conflicts_with")


def validate_fields(et: EntityType, values: dict[str, Any]) -> dict[str, Any]:
    try:
        return et.fields.model_validate(values).model_dump(mode="json")
    except ValidationError as exc:
        problems = [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in exc.errors()]
        first = problems[0]
        raise Invalid(f"{et.label}: {first['field'] or 'value'}: {first['problem']}", errors=problems) from None


def next_code(db: Session, project_id: str, prefix: str) -> str:
    statement = (
        update(CodeCounter)
        .where(CodeCounter.project_id == project_id, CodeCounter.prefix == prefix)
        .values(value=CodeCounter.value + 1)
        .returning(CodeCounter.value)
        .execution_options(synchronize_session=False)
    )
    value = db.execute(statement).scalar()
    if value is None:
        try:
            with db.begin_nested():
                db.add(CodeCounter(project_id=project_id, prefix=prefix, value=1))
            value = 1
        except IntegrityError:
            value = db.execute(statement).scalar_one()
    return f"{prefix}-{value:03d}"


def field_values(et: EntityType, record) -> dict[str, Any]:
    return {name: getattr(record, name) for name in et.field_names}


def to_dict(et: EntityType, record) -> dict[str, Any]:
    out = {
        "id": record.id, "type": et.key, "code": record.code, "status": record.status, "version": record.version,
        "origin": record.origin, "created_by": record.created_by, "updated_by": record.updated_by,
        "run_id": record.run_id, "created_at": record.created_at.isoformat(),
        "updated_at": record.updated_at.isoformat(), "archived": record.archived_at is not None,
        **field_values(et, record),
    }
    if et.key == "change_request":
        out["impact"] = record.impact
    if et.key == "deliverable":
        out["readiness"] = record.readiness
    return out


def _snapshot(db: Session, et: EntityType, record, actor: Principal, reason: str) -> None:
    db.add(RecordVersion(
        project_id=record.project_id, entity_type=et.key, entity_id=record.id, version=record.version,
        snapshot={"code": record.code, "status": record.status, **field_values(et, record)},
        reason=reason, actor_kind=actor.kind, actor_name=actor.name,
    ))


def get(db: Session, project_id: str, type_key: str, record_id: str, *, include_archived: bool = True):
    """Always scoped by project: a valid id from another project is simply not found."""
    et = entity(type_key)
    record = db.scalar(select(et.model).where(et.model.id == record_id, et.model.project_id == project_id))
    if record is None or (record.archived_at and not include_archived):
        raise NotFound(f"{et.label} not found")
    return record


def live(db: Session, project_id: str, type_key: str, *where) -> list:
    model = entity(type_key).model
    return list(db.scalars(
        select(model).where(model.project_id == project_id, model.archived_at.is_(None), *where).order_by(model.code)
    ))


def search(db: Session, project_id: str, type_key: str, *, q: str = "", filters: dict[str, str] | None = None,
           sort: str = "code", archived: bool = False, limit: int = 200, offset: int = 0) -> tuple[list, int]:
    et = entity(type_key)
    model = et.model
    where = [model.project_id == project_id]
    where.append(model.archived_at.is_not(None) if archived else model.archived_at.is_(None))
    if q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        like = f"%{escaped}%"
        where.append(or_(*(getattr(model, c).ilike(like, escape="\\") for c in ("code", "title", "description"))))
    for key, value in (filters or {}).items():
        if value and (key in et.field_names or key in ("status", "origin")):
            where.append(getattr(model, key) == value)
    total = db.scalar(select(func.count()).select_from(model).where(*where)) or 0
    column = {"updated": model.updated_at.desc(), "title": model.title}.get(sort, model.code)
    rows = db.scalars(select(model).where(*where).order_by(column).limit(min(limit, 500)).offset(offset))
    return list(rows), total


def create(db: Session, project_id: str, type_key: str, values: dict[str, Any], actor: Principal, *,
           run_id: str | None = None, status: str | None = None, reason: str = "Created"):
    et = entity(type_key)
    data = validate_fields(et, values)
    status = status or et.initial_status
    if status not in et.statuses or (et.approvable and status != "draft"):
        raise Invalid(f"A new {et.label.lower()} cannot start as '{status}'")
    record = et.model(
        project_id=project_id, code=next_code(db, project_id, et.code_prefix(data)), status=status, version=1,
        origin="agent" if actor.kind == "agent" else "user", created_by=actor.name, updated_by=actor.name,
        run_id=run_id, **data,
    )
    db.add(record)
    db.flush()
    _snapshot(db, et, record, actor, reason)
    audit(db, actor, "record.created", project_id=project_id, entity_type=et.key, entity_id=record.id,
          summary=f"{record.code} {record.title}")
    return record


def apply_changes(db: Session, et: EntityType, record, changes: dict[str, Any], actor: Principal, reason: str,
                  *, status: str | None = None) -> bool:
    """Writes validated changes and a new version. Callers have already checked governance."""
    merged = validate_fields(et, {**field_values(et, record), **changes})
    if et.key == "requirement" and merged["req_type"] != record.req_type:
        raise Invalid("A requirement's type is part of its code. Archive it and create a new one instead.")
    diff = {k: v for k, v in merged.items() if v != getattr(record, k)}
    if not diff and (status is None or status == record.status):
        return False
    for key, value in diff.items():
        setattr(record, key, value)
    if et.key == "business_process" and "model" in diff:
        record.bpmn_xml = ""  # regenerated from the model on next read
    if status:
        record.status = status
    record.version += 1
    record.updated_by = actor.name
    db.flush()
    _snapshot(db, et, record, actor, reason)
    audit(db, actor, "record.updated", project_id=record.project_id, entity_type=et.key, entity_id=record.id,
          summary=f"{record.code} v{record.version}: {reason}", detail={"fields": sorted(diff)})
    return True


def update_record(db: Session, project_id: str, type_key: str, record_id: str, changes: dict[str, Any],
                  actor: Principal, *, reason: str = "", expected_version: int | None = None,
                  status: str | None = None) -> tuple[Any, Approval | None]:
    """Changes a record, or raises a modification request when the record is approved.

    Returns (record, approval). `approval` is set when the change now waits for a person.
    """
    et = entity(type_key)
    record = get(db, project_id, type_key, record_id, include_archived=False)
    if expected_version is not None and expected_version != record.version:
        raise Conflict(f"{record.code} changed since you opened it. Reload and try again.", current=record.version)
    if status is not None and status != record.status:
        _check_status_change(et, record, status, actor)
    if record.status in LOCKED and et.approvable and changes:
        merged = validate_fields(et, {**field_values(et, record), **changes})
        diff = {k: v for k, v in merged.items() if v != getattr(record, k)}
        if not diff:
            return record, None
        if record.status == "in_review":
            raise Conflict(f"{record.code} is waiting for approval. Decide or withdraw that request first.")
        from app.services.approvals import request_modification

        return record, request_modification(db, et, record, diff, actor, reason)
    apply_changes(db, et, record, changes, actor, reason or "Edited", status=status)
    return record, None


def _check_status_change(et: EntityType, record, status: str, actor: Principal) -> None:
    if status not in et.statuses:
        raise Invalid(f"{et.label} status must be one of: {', '.join(et.statuses)}")
    if et.approvable:
        # Approval states are only reachable through services/approvals.py.
        if status in ("approved", "in_review", "rejected"):
            raise Invalid("Use the approval request for this. Status cannot be set to approved directly.")
        if record.status == "in_review":
            raise Conflict(f"{record.code} is waiting for approval.")
        if record.status == "approved" and status == "draft":
            raise Conflict(f"{record.code} is approved. Edit it to raise a modification request.")
        if record.status == "approved":
            actor.require_human("Retiring an approved record")
    if et.key == "change_request" and status in ("in_review", "approved", "rejected"):
        raise Invalid("Scope changes are decided through the approval request.")
    if et.key == "change_request" and record.status == "in_review":
        raise Conflict(f"{record.code} is waiting for approval.")
    if et.key == "change_request" and status == "implemented" and record.status != "approved":
        raise Conflict("Only an approved change request can be marked implemented.")
    if et.key == "decision" and status == "confirmed":
        actor.require_human("Confirming a decision")


def archive(db: Session, project_id: str, type_key: str, record_id: str, actor: Principal) -> None:
    """Records are never hard-deleted: traceability and history must survive."""
    actor.require_human("Archiving a record")
    et = entity(type_key)
    record = get(db, project_id, type_key, record_id, include_archived=False)
    if record.status in LOCKED and (et.approvable or type_key == "change_request"):
        raise Conflict(f"{record.code} is {record.status.replace('_', ' ')}. Retire it instead.")
    record.archived_at = now()
    record.updated_by = actor.name
    audit(db, actor, "record.archived", project_id=project_id, entity_type=et.key, entity_id=record.id, summary=record.code)


def restore(db: Session, project_id: str, type_key: str, record_id: str, actor: Principal):
    record = get(db, project_id, type_key, record_id)
    record.archived_at = None
    audit(db, actor, "record.restored", project_id=project_id, entity_type=type_key, entity_id=record.id, summary=record.code)
    return record


def by_code(db: Session, project_id: str, codes: Iterable[str]) -> dict[str, tuple[EntityType, Any]]:
    wanted = {c.strip().upper() for c in codes if c and c.strip()}
    found: dict[str, tuple[EntityType, Any]] = {}
    if not wanted:
        return found
    prefixes = {c.rsplit("-", 1)[0] for c in wanted}
    for et in ENTITIES.values():
        own = set(REQ_PREFIX.values()) if et.key == "requirement" else {et.prefix}
        if own & prefixes:
            rows = db.scalars(select(et.model).where(
                et.model.project_id == project_id, et.model.code.in_(wanted), et.model.archived_at.is_(None)))
            found.update({r.code: (et, r) for r in rows})
    return found


def code_index(db: Session, project_id: str) -> dict[str, tuple[str, str, str, str]]:
    """id -> (type, code, title, status) for all live records."""
    out = {}
    for et in ENTITIES.values():
        rows = db.execute(select(et.model.id, et.model.code, et.model.title, et.model.status).where(
            et.model.project_id == project_id, et.model.archived_at.is_(None)))
        out.update({r.id: (et.key, r.code, r.title, r.status) for r in rows})
    return out


def link(db: Session, project_id: str, upstream, up_type: str, downstream, down_type: str, actor: Principal, *,
         link_type: str = "derives", rationale: str = "") -> TraceLink:
    if link_type not in LINK_TYPES:
        raise Invalid(f"Unknown link type '{link_type}'")
    if upstream.project_id != project_id or downstream.project_id != project_id:
        raise NotFound("Both records must belong to this project")
    if upstream.id == downstream.id:
        raise Invalid("A record cannot link to itself")
    if link_type == "derives" and up_type not in entity(down_type).upstream:
        allowed = ", ".join(entity(t).label.lower() for t in entity(down_type).upstream) or "nothing"
        raise Invalid(f"{downstream.code} cannot derive from {upstream.code}. "
                      f"A {entity(down_type).label.lower()} derives from: {allowed}.")
    if link_type == "derives" and up_type == down_type and _reaches(db, downstream.id, upstream.id):
        raise Invalid(f"Linking {upstream.code} to {downstream.code} would create a loop")
    existing = db.scalar(select(TraceLink).where(
        TraceLink.from_id == upstream.id, TraceLink.to_id == downstream.id, TraceLink.link_type == link_type))
    if existing:
        return existing
    row = TraceLink(project_id=project_id, from_type=up_type, from_id=upstream.id, to_type=down_type,
                    to_id=downstream.id, link_type=link_type, origin="agent" if actor.kind == "agent" else "user",
                    confirmed=actor.kind != "agent", rationale=rationale)
    db.add(row)
    db.flush()
    audit(db, actor, "link.created", project_id=project_id, entity_type="trace_link", entity_id=row.id,
          summary=f"{upstream.code} -> {downstream.code} ({link_type})")
    return row


def _reaches(db: Session, start: str, target: str) -> bool:
    seen: set[str] = set()
    frontier = {start}
    while frontier:
        if target in frontier:
            return True
        seen |= frontier
        frontier = set(db.scalars(select(TraceLink.to_id).where(
            TraceLink.from_id.in_(frontier), TraceLink.link_type == "derives"))) - seen
    return False


def add_source(db: Session, project_id: str, type_key: str, record_id: str, *, source_type: str, source_id: str = "",
               label: str = "", locator: str = "", quote: str = "", quote_verified: bool = False) -> None:
    exists = db.scalar(select(SourceRef.id).where(
        SourceRef.entity_id == record_id, SourceRef.source_type == source_type, SourceRef.source_id == source_id,
        SourceRef.locator == locator, SourceRef.quote == quote))
    if not exists:
        db.add(SourceRef(project_id=project_id, entity_type=type_key, entity_id=record_id, source_type=source_type,
                         source_id=source_id, label=label, locator=locator, quote=quote, quote_verified=quote_verified))
        db.flush()


def detail(db: Session, project_id: str, type_key: str, record_id: str) -> dict[str, Any]:
    from app.services.approvals import approval_dict

    et = entity(type_key)
    record = get(db, project_id, type_key, record_id)
    index = code_index(db, project_id)
    links = db.scalars(select(TraceLink).where(
        TraceLink.project_id == project_id, or_(TraceLink.from_id == record_id, TraceLink.to_id == record_id)))
    related = []
    for row in links:
        outgoing = row.from_id == record_id
        other_id = row.to_id if outgoing else row.from_id
        other = index.get(other_id)
        if other:
            related.append({
                "id": row.id, "direction": "downstream" if outgoing else "upstream", "link_type": row.link_type,
                "confirmed": row.confirmed, "origin": row.origin, "rationale": row.rationale,
                "record": {"id": other_id, "type": other[0], "code": other[1], "title": other[2], "status": other[3]},
            })
    sources = db.scalars(select(SourceRef).where(SourceRef.entity_id == record_id).order_by(SourceRef.created_at))
    versions = db.scalars(select(RecordVersion).where(
        RecordVersion.entity_id == record_id).order_by(RecordVersion.version.desc()))
    approvals = db.scalars(select(Approval).where(
        Approval.entity_id == record_id).order_by(Approval.requested_at.desc()))
    return {
        **to_dict(et, record),
        "links": sorted(related, key=lambda r: r["record"]["code"]),
        "sources": [{"id": s.id, "source_type": s.source_type, "source_id": s.source_id, "label": s.label,
                     "locator": s.locator, "quote": s.quote, "quote_verified": s.quote_verified} for s in sources],
        "versions": [{"version": v.version, "snapshot": v.snapshot, "reason": v.reason, "actor_kind": v.actor_kind,
                      "actor_name": v.actor_name, "created_at": v.created_at.isoformat()} for v in versions],
        "approvals": [approval_dict(a) for a in approvals],
    }
