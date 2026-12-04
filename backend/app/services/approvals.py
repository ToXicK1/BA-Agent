"""Governance checkpoints. Nothing here can be decided by an agent or an API token."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import Conflict, Forbidden, Invalid, NotFound
from app.database.base import now
from app.models import Approval, Baseline
from app.security.principal import Principal
from app.services import records
from app.services.audit import audit
from app.services.entities import EntityType, entity


def approval_dict(a: Approval) -> dict[str, Any]:
    return {
        "id": a.id, "checkpoint": a.checkpoint, "entity_type": a.entity_type, "entity_id": a.entity_id, "title": a.title,
        "payload": a.payload, "status": a.status, "requested_by": a.requested_by, "requested_by_kind": a.requested_by_kind,
        "requested_at": a.requested_at.isoformat(), "decided_by": a.decided_by, "on_behalf_of": a.on_behalf_of,
        "evidence": a.evidence, "comment": a.comment, "decided_at": a.decided_at.isoformat() if a.decided_at else None,
    }


def _open(db: Session, project_id: str, checkpoint: str, title: str, actor: Principal, *, entity_type: str = "",
          entity_id: str = "", payload: dict | None = None) -> Approval:
    row = Approval(project_id=project_id, checkpoint=checkpoint, entity_type=entity_type, entity_id=entity_id,
                   title=title[:500], payload=payload or {}, requested_by_kind=actor.kind, requested_by=actor.name)
    db.add(row)
    db.flush()
    audit(db, actor, "approval.requested", project_id=project_id, entity_type="approval", entity_id=row.id,
          summary=f"{checkpoint}: {title}")
    return row


def submit_records(db: Session, project_id: str, items: list[tuple[str, str]], actor: Principal) -> list[Approval]:
    """Asks for approval of draft records (objectives, requirements, stories, documents, scope changes)."""
    actor.require_human("Submitting records for approval")
    out = []
    for type_key, record_id in items:
        et = entity(type_key)
        record = records.get(db, project_id, type_key, record_id, include_archived=False)
        if type_key == "change_request":
            if record.status != "submitted":
                raise Conflict(f"{record.code} is already {record.status.replace('_', ' ')}.")
            record.status = "in_review"
            out.append(_open(db, project_id, "scope_change", f"{record.code} {record.title}", actor,
                             entity_type=type_key, entity_id=record.id,
                             payload={"version": record.version, "affected_codes": record.affected_codes,
                                      "impact": record.impact}))
            continue
        if not et.approvable:
            raise Invalid(f"{et.plural} do not need approval.")
        if record.status not in ("draft", "rejected"):
            raise Conflict(f"{record.code} is {record.status.replace('_', ' ')} and cannot be submitted.")
        record.status = "in_review"
        out.append(_open(db, project_id, "record", f"{record.code} {record.title}", actor, entity_type=type_key,
                         entity_id=record.id, payload={"version": record.version}))
    return out


def request_modification(db: Session, et: EntityType, record, changes: dict[str, Any], actor: Principal,
                         reason: str) -> Approval:
    if et.key == "requirement" and changes.get("req_type", record.req_type) != record.req_type:
        raise Invalid("A requirement's type is part of its code. Retire it and create a new one instead.")
    pending = db.scalar(select(Approval).where(
        Approval.entity_id == record.id, Approval.status == "pending", Approval.checkpoint == "modification"))
    if pending:
        raise Conflict(f"{record.code} already has a modification waiting for a decision.", approval_id=pending.id)
    return _open(
        db, record.project_id, "modification", f"Change to {record.code} {record.title}", actor,
        entity_type=et.key, entity_id=record.id,
        payload={"version": record.version, "reason": reason, "changes": changes,
                 "before": {k: getattr(record, k) for k in changes}},
    )


def request_baseline(db: Session, project_id: str, name: str, actor: Principal) -> Approval:
    actor.require_human("Requesting a baseline")
    if not name.strip():
        raise Invalid("Name the baseline.")
    rows = records.live(db, project_id, "requirement")
    pending = [r.code for r in rows if r.status in ("draft", "in_review")]
    approved = [r for r in rows if r.status == "approved"]
    if not approved:
        raise Invalid("No approved requirements to baseline. Approve requirements first.")
    return _open(db, project_id, "baseline", f"Baseline: {name.strip()}", actor,
                 payload={"name": name.strip()[:200], "codes": [r.code for r in approved],
                          "excluded_unapproved": pending})


def uat_summary(db: Session, project_id: str) -> dict[str, Any]:
    scenarios = [s for s in records.live(db, project_id, "uat_scenario") if s.status != "retired"]
    defects = [d for d in records.live(db, project_id, "defect") if d.status in ("open", "in_progress")]
    counts = {r: sum(s.result == r for s in scenarios) for r in ("pass", "fail", "blocked", "not_run")}
    gaps = []
    if not scenarios:
        gaps.append("No UAT scenarios exist.")
    for result, label in (("fail", "failed"), ("blocked", "blocked"), ("not_run", "not run")):
        if counts[result]:
            codes = ", ".join(s.code for s in scenarios if s.result == result)
            gaps.append(f"{counts[result]} scenario(s) {label}: {codes}")
    serious = [d.code for d in defects if d.severity in ("critical", "high")]
    if serious:
        gaps.append("Open critical or high defects: " + ", ".join(serious))
    return {"total": len(scenarios), "counts": counts, "open_defects": len(defects), "gaps": gaps}


def request_uat_acceptance(db: Session, project_id: str, actor: Principal) -> Approval:
    actor.require_human("Requesting UAT acceptance")
    summary = uat_summary(db, project_id)
    if not summary["total"]:
        raise Invalid("There are no UAT scenarios to accept.")
    return _open(db, project_id, "uat_acceptance", "Final UAT acceptance", actor, payload=summary)


def decide(db: Session, project_id: str, approval_id: str, decision: str, actor: Principal, *, comment: str = "",
           on_behalf_of: str = "", evidence: str = "", acknowledge_gaps: bool = False) -> Approval:
    actor.require_human("Deciding an approval")
    if not actor.can(project_id, "approve"):
        raise Forbidden("You need the approver or owner role on this project.")
    row = db.scalar(select(Approval).where(
        Approval.id == approval_id, Approval.project_id == project_id).with_for_update())
    if row is None:
        raise NotFound("Approval not found")
    if row.status != "pending":
        raise Conflict(f"This request was already {row.status}.")
    if decision not in ("approved", "rejected", "withdrawn"):
        raise Invalid("Decision must be approved, rejected or withdrawn.")
    if decision == "rejected" and not comment.strip():
        raise Invalid("Say why it is rejected.")
    if decision == "approved" and row.checkpoint == "uat_acceptance":
        # The platform records a client decision; it never makes one.
        if not on_behalf_of.strip() or not evidence.strip():
            raise Invalid("UAT acceptance needs the client representative's name and where they confirmed it.")
        current = uat_summary(db, project_id)
        if current["gaps"] and not acknowledge_gaps:
            raise Conflict("UAT still has gaps. Confirm the client accepted them.", gaps=current["gaps"])
        row.payload = {**current, "gaps_acknowledged": bool(current["gaps"])}
    row.status = decision
    row.comment, row.on_behalf_of, row.evidence = comment.strip(), on_behalf_of.strip(), evidence.strip()
    row.decided_by, row.decided_by_id, row.decided_at = actor.name, actor.id, now()
    handler = {"record": _on_record, "modification": _on_modification, "baseline": _on_baseline,
               "scope_change": _on_scope}.get(row.checkpoint)
    if handler:
        handler(db, row, decision, actor)
    audit(db, actor, f"approval.{decision}", project_id=project_id, entity_type="approval", entity_id=row.id,
          summary=f"{row.checkpoint}: {row.title}", detail={"on_behalf_of": row.on_behalf_of, "evidence": row.evidence})
    return row


def _on_record(db: Session, row: Approval, decision: str, actor: Principal) -> None:
    record = records.get(db, row.project_id, row.entity_type, row.entity_id)
    status = {"approved": "approved", "rejected": "rejected", "withdrawn": "draft"}[decision]
    records.apply_changes(db, entity(row.entity_type), record, {}, actor, f"Approval {decision}", status=status)


def _on_modification(db: Session, row: Approval, decision: str, actor: Principal) -> None:
    if decision != "approved":
        return
    record = records.get(db, row.project_id, row.entity_type, row.entity_id)
    if record.version != row.payload["version"]:
        raise Conflict(f"{record.code} changed after this request was made. Reject it and raise a new one.")
    records.apply_changes(db, entity(row.entity_type), record, row.payload["changes"], actor,
                          f"Approved modification: {row.payload.get('reason') or 'no reason given'}")


def _on_baseline(db: Session, row: Approval, decision: str, actor: Principal) -> None:
    if decision != "approved":
        return
    found = records.by_code(db, row.project_id, row.payload["codes"])
    stale = [c for c in row.payload["codes"] if c not in found or found[c][1].status != "approved"]
    if stale:
        raise Conflict("Some requirements are no longer approved: " + ", ".join(stale))
    number = (db.scalar(select(func.max(Baseline.number)).where(Baseline.project_id == row.project_id)) or 0) + 1
    items = [{"code": r.code, "id": r.id, "version": r.version, **records.field_values(et, r)} for et, r in found.values()]
    db.add(Baseline(project_id=row.project_id, number=number, name=row.payload["name"],
                    items=sorted(items, key=lambda i: i["code"]), approval_id=row.id))


def _on_scope(db: Session, row: Approval, decision: str, actor: Principal) -> None:
    record = records.get(db, row.project_id, "change_request", row.entity_id)
    record.status = {"approved": "approved", "rejected": "rejected", "withdrawn": "submitted"}[decision]
    if decision != "approved":
        return
    # Approval does not rewrite requirements. It leaves visible work for each affected one.
    for code, (et, target) in records.by_code(db, row.project_id, record.affected_codes).items():
        records.create(db, row.project_id, "finding", {
            "title": f"{code} must be updated for {record.code}",
            "description": f"{record.code} was approved: {record.title}. Review {code} ({target.title}).",
            "kind": "incomplete", "severity": "high", "target_codes": [code, record.code],
            "suggestion": f"Edit this {et.label.lower()} and raise the modification for approval.",
        }, actor, reason=f"Follow-up of {record.code}")


def baseline_drift(db: Session, project_id: str) -> dict[str, Any] | None:
    """What changed since the latest baseline."""
    base = db.scalar(select(Baseline).where(Baseline.project_id == project_id).order_by(Baseline.number.desc()))
    if not base:
        return None
    then = {i["code"]: i for i in base.items}
    current = {r.code: r for r in records.live(db, project_id, "requirement")}
    return {
        "number": base.number, "name": base.name, "created_at": base.created_at.isoformat(), "size": len(then),
        "changed": sorted(c for c, i in then.items() if c in current and current[c].version != i["version"]),
        "removed": sorted(c for c in then if c not in current or current[c].status == "retired"),
        "added": sorted(c for c in current if c not in then),
    }
