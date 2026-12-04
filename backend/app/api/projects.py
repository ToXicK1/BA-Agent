"""Projects, records, links, quality, traceability, approvals and exports."""

from typing import Any, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.deps import Approver, Db, Me, Owner, Reader, Submitter, Writer
from app.core.errors import Invalid, NotFound
from app.models import Approval, AuditEvent, Baseline, Project, TraceLink
from app.schemas.records import ProcessModel
from app.services import approvals, bpmn, exports, guidance, projects, quality, records, traceability
from app.services.audit import audit
from app.services.entities import ENTITIES, entity

router = APIRouter(tags=["projects"])
P = "/projects/{project_id}"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProjectIn(Strict):
    name: str = Field(min_length=2, max_length=200)
    client: str = Field("", max_length=200)
    industry: str = Field("", max_length=120)
    description: str = Field("", max_length=20_000)


class ProjectPatch(Strict):
    name: str | None = None
    client: str | None = None
    industry: str | None = None
    description: str | None = None
    business_problem: str | None = None
    scope_summary: str | None = None
    status: str | None = None
    token_budget: int | None = Field(None, ge=0)


class MemberIn(Strict):
    email: str = Field(max_length=320)
    role: str | None = None


class RecordIn(Strict):
    values: dict[str, Any]
    status: str | None = None
    derives_from: list[str] = Field([], max_length=50)


class RecordPatch(Strict):
    values: dict[str, Any] = {}
    status: str | None = None
    reason: str = Field("", max_length=2000)
    expected_version: int | None = None


class LinkIn(Strict):
    upstream: str
    downstream: str
    link_type: Literal["derives", "depends_on", "conflicts_with"] = "derives"
    rationale: str = Field("", max_length=2000)


class SubmitIn(Strict):
    items: list[dict[str, str]] = Field(min_length=1, max_length=200)


class NameIn(Strict):
    name: str = Field(min_length=1, max_length=200)


class DecisionIn(Strict):
    decision: Literal["approved", "rejected", "withdrawn"]
    comment: str = Field("", max_length=5000)
    on_behalf_of: str = Field("", max_length=200)
    evidence: str = Field("", max_length=5000)
    acknowledge_gaps: bool = False


class BpmnIn(Strict):
    xml: str = Field(max_length=2_000_000)
    expected_version: int | None = None


@router.get("/meta")
def meta(me: Me) -> dict:
    """Record types, statuses and link rules, so clients need no hardcoded copy."""
    return {"entities": {k: {"label": e.label, "plural": e.plural, "prefix": e.prefix, "statuses": e.statuses, "approvable": e.approvable,
                             "upstream": e.upstream, "schema": e.fields.model_json_schema()} for k, e in ENTITIES.items()}}


@router.get("/projects")
def list_projects(db: Db, me: Me) -> list[dict]:
    rows = db.scalars(select(Project).where(Project.id.in_(list(me.memberships) or [""])).order_by(Project.updated_at.desc()))
    return [{**guidance.project_dict(p), "role": me.memberships[p.id]} for p in rows]


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, db: Db, me: Me) -> dict:
    return guidance.project_dict(projects.create_project(db, me, **body.model_dump()))


@router.get(P)
def project(project_id: str, db: Db, me: Reader) -> dict:
    return {**guidance.project_dict(guidance.get_project(db, project_id)), "role": me.memberships[project_id]}


@router.patch(P)
def patch_project(project_id: str, body: ProjectPatch, db: Db, me: Writer) -> dict:
    return guidance.project_dict(projects.update_project(db, me, project_id, body.model_dump(exclude_none=True)))


@router.delete(P, status_code=204)
def delete_project(project_id: str, db: Db, me: Owner, confirm: str = Query(...)) -> None:
    projects.delete_project(db, me, project_id, confirm)


@router.get(P + "/overview")
def overview(project_id: str, db: Db, me: Reader) -> dict:
    return guidance.overview(db, project_id)


@router.get(P + "/members")
def members(project_id: str, db: Db, me: Reader) -> list[dict]:
    return projects.members(db, project_id)


@router.put(P + "/members")
def set_member(project_id: str, body: MemberIn, db: Db, me: Owner) -> list[dict]:
    me.require_human("Changing members")
    projects.set_member(db, me, project_id, body.email, body.role)
    db.flush()
    return projects.members(db, project_id)


# ---------------------------------------------------------------- records


@router.get(P + "/records/{type_key}")
def list_records(project_id: str, type_key: str, request: Request, db: Db, me: Reader, q: str = "", sort: str = "code", archived: bool = False,
                 limit: int = Query(200, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict:
    et = entity(type_key)
    known = {"q", "sort", "archived", "limit", "offset"}
    filters = {k: v for k, v in request.query_params.items() if k not in known}
    rows, total = records.search(db, project_id, type_key, q=q, filters=filters, sort=sort, archived=archived, limit=limit, offset=offset)
    items = [records.to_dict(et, r) for r in rows]
    links = list(db.scalars(select(TraceLink).where(TraceLink.project_id == project_id)))
    index = records.code_index(db, project_id)
    for item in items:
        item["upstream"] = [index[x.from_id][1] for x in links if x.to_id == item["id"] and x.link_type == "derives" and x.from_id in index]
        item["downstream"] = [{"type": index[x.to_id][0], "code": index[x.to_id][1]} for x in links
                              if x.from_id == item["id"] and x.link_type == "derives" and x.to_id in index]
        item["depends_on"] = [index[x.from_id][1] for x in links if x.to_id == item["id"] and x.link_type == "depends_on" and x.from_id in index]
    if type_key == "requirement":
        graph = traceability.Graph.load(db, project_id)
        for item in items:
            item["criteria"] = graph.codes(graph.downstream(item["id"], {"acceptance_criterion"})) if item["id"] in graph.nodes else []
    return {"items": items, "total": total}


@router.post(P + "/records/{type_key}", status_code=201)
def create_record(project_id: str, type_key: str, body: RecordIn, db: Db, me: Writer) -> dict:
    record = records.create(db, project_id, type_key, body.values, me, status=body.status)
    records.add_source(db, project_id, type_key, record.id, source_type="user", source_id=me.id, label=f"Entered by {me.name}")
    parents = records.by_code(db, project_id, body.derives_from)
    missing = [c for c in body.derives_from if c.strip().upper() not in parents]
    if missing:
        raise Invalid(f"Unknown codes: {', '.join(missing)}")
    for et, parent in parents.values():
        records.link(db, project_id, parent, et.key, record, type_key, me)
    return records.detail(db, project_id, type_key, record.id)


@router.get(P + "/records/{type_key}/{record_id}")
def get_record(project_id: str, type_key: str, record_id: str, db: Db, me: Reader) -> dict:
    return records.detail(db, project_id, type_key, record_id)


@router.patch(P + "/records/{type_key}/{record_id}")
def patch_record(project_id: str, type_key: str, record_id: str, body: RecordPatch, db: Db, me: Writer) -> dict:
    unknown = set(body.values) - set(entity(type_key).field_names)
    if unknown:
        raise Invalid(f"Unknown fields: {', '.join(sorted(unknown))}")
    _, approval = records.update_record(db, project_id, type_key, record_id, body.values, me, reason=body.reason,
                                        expected_version=body.expected_version, status=body.status)
    return {**records.detail(db, project_id, type_key, record_id), "pending_approval_id": approval.id if approval else None}


@router.delete(P + "/records/{type_key}/{record_id}", status_code=204)
def archive_record(project_id: str, type_key: str, record_id: str, db: Db, me: Writer) -> None:
    records.archive(db, project_id, type_key, record_id, me)


@router.post(P + "/records/{type_key}/{record_id}/restore")
def restore_record(project_id: str, type_key: str, record_id: str, db: Db, me: Writer) -> dict:
    return records.to_dict(entity(type_key), records.restore(db, project_id, type_key, record_id, me))


@router.get(P + "/lookup")
def lookup(project_id: str, code: str, db: Db, me: Reader) -> dict:
    found = records.by_code(db, project_id, [code]).get(code.strip().upper())
    if not found:
        raise NotFound(f"{code} not found")
    return {"type": found[0].key, "id": found[1].id, "code": found[1].code, "title": found[1].title}


# ---------------------------------------------------------------- processes


@router.get(P + "/processes/{record_id}/bpmn")
def get_bpmn(project_id: str, record_id: str, db: Db, me: Reader) -> dict:
    record = records.get(db, project_id, "business_process", record_id)
    model = ProcessModel.model_validate(record.model or {})
    xml = record.bpmn_xml or bpmn.to_xml(model, record.title)
    return {"xml": xml, "problems": bpmn.check(model), "version": record.version}


@router.put(P + "/processes/{record_id}/bpmn")
def put_bpmn(project_id: str, record_id: str, body: BpmnIn, db: Db, me: Writer) -> dict:
    """Saves the drawing and the structured model together, so both always describe the same process."""
    model = bpmn.from_xml(body.xml)
    record, approval = records.update_record(db, project_id, "business_process", record_id, {"model": model.model_dump(mode="json")}, me,
                                             reason="Diagram edited", expected_version=body.expected_version)
    if not approval and record.status not in records.LOCKED:
        record.bpmn_xml = body.xml
    return {"problems": bpmn.check(model), "version": record.version, "pending_approval_id": approval.id if approval else None}


# ---------------------------------------------------------------- links and analysis


@router.post(P + "/links", status_code=201)
def add_link(project_id: str, body: LinkIn, db: Db, me: Writer) -> dict:
    found = records.by_code(db, project_id, [body.upstream, body.downstream])
    up, down = found.get(body.upstream.strip().upper()), found.get(body.downstream.strip().upper())
    if not up or not down:
        raise NotFound("One of the codes does not exist in this project")
    row = records.link(db, project_id, up[1], up[0].key, down[1], down[0].key, me, link_type=body.link_type, rationale=body.rationale)
    return {"id": row.id}


def _link(db, project_id: str, link_id: str) -> TraceLink:
    row = db.scalar(select(TraceLink).where(TraceLink.id == link_id, TraceLink.project_id == project_id))
    if row is None:
        raise NotFound("Link not found")
    return row


@router.post(P + "/links/{link_id}/confirm")
def confirm_link(project_id: str, link_id: str, db: Db, me: Writer) -> dict:
    me.require_human("Confirming a link")
    _link(db, project_id, link_id).confirmed = True
    audit(db, me, "link.confirmed", project_id=project_id, entity_type="trace_link", entity_id=link_id)
    return {"id": link_id, "confirmed": True}


@router.delete(P + "/links/{link_id}", status_code=204)
def remove_link(project_id: str, link_id: str, db: Db, me: Writer) -> None:
    row = _link(db, project_id, link_id)
    index = records.code_index(db, project_id)
    names = [index.get(i, ("", "?"))[1] for i in (row.from_id, row.to_id)]
    db.delete(row)
    audit(db, me, "link.removed", project_id=project_id, entity_type="trace_link", entity_id=link_id, summary=" -> ".join(names))


@router.get(P + "/quality")
def quality_scan(project_id: str, db: Db, me: Reader) -> dict:
    return quality.scan(db, project_id)


@router.get(P + "/traceability")
def trace(project_id: str, db: Db, me: Reader) -> dict:
    g = traceability.Graph.load(db, project_id)
    return {"matrix": traceability.matrix(db, project_id, g), "gaps": traceability.gaps(db, project_id, g),
            "coverage": traceability.coverage(db, project_id, g), "graph": traceability.graph_view(db, project_id, g)}


@router.get(P + "/impact")
def impact(project_id: str, db: Db, me: Reader, codes: str = Query(..., max_length=2000), description: str = Query("", max_length=4000)) -> dict:
    return traceability.impact(db, project_id, [c.strip() for c in codes.split(",") if c.strip()], description)


# ---------------------------------------------------------------- governance


@router.get(P + "/approvals")
def list_approvals(project_id: str, db: Db, me: Reader, status: str = "") -> list[dict]:
    where = [Approval.project_id == project_id] + ([Approval.status == status] if status else [])
    return [approvals.approval_dict(a) for a in db.scalars(select(Approval).where(*where).order_by(Approval.requested_at.desc()).limit(500))]


@router.post(P + "/approvals/submit", status_code=201)
def submit(project_id: str, body: SubmitIn, db: Db, me: Submitter) -> list[dict]:
    rows = approvals.submit_records(db, project_id, [(i.get("type", ""), i.get("id", "")) for i in body.items], me)
    return [approvals.approval_dict(a) for a in rows]


@router.post(P + "/approvals/baseline", status_code=201)
def baseline(project_id: str, body: NameIn, db: Db, me: Submitter) -> dict:
    return approvals.approval_dict(approvals.request_baseline(db, project_id, body.name, me))


@router.post(P + "/approvals/uat", status_code=201)
def uat_acceptance(project_id: str, db: Db, me: Submitter) -> dict:
    return approvals.approval_dict(approvals.request_uat_acceptance(db, project_id, me))


@router.post(P + "/approvals/{approval_id}/decide")
def decide(project_id: str, approval_id: str, body: DecisionIn, db: Db, me: Approver) -> dict:
    return approvals.approval_dict(approvals.decide(db, project_id, approval_id, body.decision, me, comment=body.comment,
                                                    on_behalf_of=body.on_behalf_of, evidence=body.evidence, acknowledge_gaps=body.acknowledge_gaps))


@router.get(P + "/baselines")
def baselines(project_id: str, db: Db, me: Reader) -> dict:
    rows = db.scalars(select(Baseline).where(Baseline.project_id == project_id).order_by(Baseline.number.desc()))
    return {"items": [{"id": b.id, "number": b.number, "name": b.name, "created_at": b.created_at.isoformat(), "items": b.items} for b in rows],
            "drift": approvals.baseline_drift(db, project_id)}


@router.get(P + "/audit")
def project_audit(project_id: str, db: Db, me: Reader, limit: int = Query(200, ge=1, le=1000), offset: int = Query(0, ge=0)) -> list[dict]:
    rows = db.scalars(select(AuditEvent).where(AuditEvent.project_id == project_id).order_by(AuditEvent.at.desc()).limit(limit).offset(offset))
    return [audit_dict(e) for e in rows]


def audit_dict(e: AuditEvent) -> dict[str, Any]:
    return {"id": e.id, "at": e.at.isoformat(), "actor_kind": e.actor_kind, "actor_name": e.actor_name, "action": e.action,
            "entity_type": e.entity_type, "entity_id": e.entity_id, "summary": e.summary, "detail": e.detail, "project_id": e.project_id}


# ---------------------------------------------------------------- exports


def _file(content: bytes, media: str, name: str) -> Response:
    return Response(content, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"})


@router.get(P + "/export/records")
def export_records(project_id: str, db: Db, me: Reader, types: str = "requirement") -> Response:
    name = exports.safe_filename(guidance.get_project(db, project_id).name)
    data = exports.export_records(db, project_id, [entity(t.strip()).key for t in types.split(",") if t.strip()] or ["requirement"])
    return _file(data, exports.MEDIA["xlsx"], f"{name}-records.xlsx")


@router.get(P + "/export/traceability")
def export_trace(project_id: str, db: Db, me: Reader) -> Response:
    name = exports.safe_filename(guidance.get_project(db, project_id).name)
    return _file(exports.export_traceability(db, project_id), exports.MEDIA["xlsx"], f"{name}-traceability.xlsx")


@router.get(P + "/deliverables/{record_id}/export")
def export_deliverable(project_id: str, record_id: str, db: Db, me: Reader, format: str = "docx") -> Response:  # noqa: A002
    record = records.get(db, project_id, "deliverable", record_id)
    content, media, name = exports.export_deliverable(guidance.get_project(db, project_id), record, format)
    audit(db, me, "document.exported", project_id=project_id, entity_type="deliverable", entity_id=record.id, summary=name)
    return _file(content, media, name)


@router.get(P + "/readiness/{doc_type}")
def document_readiness(project_id: str, doc_type: str, db: Db, me: Reader) -> dict:
    return guidance.readiness(db, project_id, doc_type)
