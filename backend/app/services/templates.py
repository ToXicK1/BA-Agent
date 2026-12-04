"""Document templates and assembly. Data sections are rendered from records, so tables in a BRD are
always the repository's content, not a model's recollection of it."""

from functools import lru_cache
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Invalid, NotFound
from app.models import Baseline, DocumentTemplate, Project
from app.services import approvals, records, traceability
from app.services.markdown import table


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    title: str
    kind: str = "narrative"  # narrative | data
    guidance: str = ""
    data: str = ""


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_type: str
    name: str
    description: str = ""
    sections: list[Section]


@lru_cache
def defaults() -> dict[str, Template]:
    out = {}
    for path in sorted((get_settings().config_root / "document_templates").glob("*.yaml")):
        t = Template.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        out[t.doc_type] = t
    return out


def all_templates(db: Session) -> dict[str, Template]:
    out = dict(defaults())
    for row in db.scalars(select(DocumentTemplate)):
        if row.doc_type in out:
            out[row.doc_type] = Template.model_validate(row.body)
    return out


def get_template(db: Session, doc_type: str) -> Template:
    found = all_templates(db).get(doc_type)
    if not found:
        raise NotFound(f"Unknown document type '{doc_type}'")
    return found


def save_template(db: Session, doc_type: str, body: dict[str, Any], user_id: str) -> Template:
    if doc_type not in defaults():
        raise NotFound(f"Unknown document type '{doc_type}'")
    try:
        template = Template.model_validate({**body, "doc_type": doc_type})
    except ValidationError as exc:
        e = exc.errors()[0]
        raise Invalid(f"{'.'.join(map(str, e['loc']))}: {e['msg']}") from None
    keys = [s.key for s in template.sections]
    if not keys or len(set(keys)) != len(keys):
        raise Invalid("A template needs sections with unique keys.")
    for s in template.sections:
        if s.kind not in ("narrative", "data") or (s.kind == "data" and s.data not in DATA):
            raise Invalid(f"Section '{s.key}' uses unknown data. Available: {', '.join(sorted(DATA))}")
    row = db.scalar(select(DocumentTemplate).where(DocumentTemplate.doc_type == doc_type))
    if row:
        row.body, row.updated_by = template.model_dump(), user_id
    else:
        db.add(DocumentTemplate(doc_type=doc_type, body=template.model_dump(), updated_by=user_id))
    db.flush()
    return template


def _active(db: Session, pid: str, key: str) -> list:
    return [r for r in records.live(db, pid, key) if r.status not in ("retired", "rejected", "dismissed")]


def _reqs(*types: str):
    def render(db: Session, pid: str) -> str:
        rows = [r for r in _active(db, pid, "requirement") if not types or r.req_type in types]
        return table(["ID", "Requirement", "Priority", "Status", "Rationale"],
                     [[r.code, r.description or r.title, r.priority, r.status, r.rationale] for r in rows])
    return render


def _simple(key: str, *columns: tuple[str, str]):
    def render(db: Session, pid: str) -> str:
        return table(["ID", *(h for h, _ in columns)], [[r.code, *(_text(getattr(r, c)) for _, c in columns)] for r in _active(db, pid, key)])
    return render


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(", ".join(str(x) for x in v.values() if x) if isinstance(v, dict) else str(v) for v in value)
    return str(value).replace("_", " ") if value in ("not_run", "in_review", "in_progress") else str(value or "")


def _traceability(db: Session, pid: str) -> str:
    keys = ["objective", "user_story", "acceptance_criterion", "test_case", "uat_scenario"]
    return table(["Requirement", "Objective", "Stories", "Criteria", "Tests", "UAT"],
                 [[r["code"], *(", ".join(c["code"] for c in r["cells"][k]) for k in keys)] for r in traceability.matrix(db, pid)["rows"]])


def _gaps(db: Session, pid: str) -> str:
    return table(["ID", "Severity", "Gap"], [[g["code"], g["severity"], g["message"]] for g in traceability.gaps(db, pid)])


def _approvals(db: Session, pid: str) -> str:
    from app.models import Approval

    rows = db.scalars(select(Approval).where(Approval.project_id == pid).order_by(Approval.requested_at.desc()).limit(60))
    return table(["Item", "Status", "Decided by", "On behalf of", "Date"], [
        [a.title, a.status, a.decided_by, a.on_behalf_of, a.decided_at.strftime("%d %b %Y") if a.decided_at else ""] for a in rows])


def _baseline(db: Session, pid: str) -> str:
    rows = db.scalars(select(Baseline).where(Baseline.project_id == pid).order_by(Baseline.number))
    return table(["Baseline", "Name", "Requirements", "Date"], [[b.number, b.name, len(b.items), b.created_at.strftime("%d %b %Y")] for b in rows])


def _uat_status(db: Session, pid: str) -> str:
    s = approvals.uat_summary(db, pid)
    out = table(["Passed", "Failed", "Blocked", "Not run", "Open defects"],
                [[str(s["counts"][k]) for k in ("pass", "fail", "blocked", "not_run")] + [str(s["open_defects"])]])
    return out + ("\n\n**Open points**\n\n" + "\n".join(f"- {g}" for g in s["gaps"]) if s["gaps"] else "")


def _status_counts(db: Session, pid: str) -> str:
    rows = []
    for key in ("objective", "requirement", "user_story", "acceptance_criterion", "open_question", "change_request", "test_case", "defect", "uat_scenario"):
        items = _active(db, pid, key)
        done = sum(r.status in ("approved", "answered", "closed", "resolved", "implemented", "ready") for r in items)
        rows.append([records.entity(key).plural, str(len(items)), str(done), str(len(items) - done)])
    return table(["Item", "Total", "Approved or closed", "Open"], rows)


def _change_impact(db: Session, pid: str) -> str:
    out = []
    for cr in _active(db, pid, "change_request"):
        impact = cr.impact or traceability.impact(db, pid, cr.affected_codes, f"{cr.title} {cr.description}")
        out.append(f"**{cr.code} {cr.title}** ({cr.status.replace('_', ' ')})\n\n{cr.description}\n\n"
                   + table(["ID", "Item", "Relation", "Status"], [[a["code"], a["title"], a["relation"], a["status"]] for a in impact.get("affected", [])])
                   + f"\n\nRework size: **{impact.get('rework', {}).get('size', 'unknown')}**. Tests to repeat: {', '.join(impact.get('retest', [])) or 'none linked'}.")
    return "\n\n".join(out) or "_None recorded._"


DATA = {
    "objectives": _simple("objective", ("Objective", "title"), ("Success measure", "success_metric"), ("Status", "status")),
    "stakeholders": _simple("stakeholder", ("Name", "title"), ("Role", "role"), ("Organisation", "organisation"), ("Influence", "influence"), ("Interest", "interest")),
    "requirements_all": _reqs(), "requirements_business": _reqs("business"), "requirements_functional": _reqs("functional", "interface", "data"),
    "requirements_quality": _reqs("non_functional"), "requirements_security": _reqs("security", "compliance"),
    "business_rules": _simple("business_rule", ("Rule", "description"), ("Type", "rule_type"), ("Status", "status")),
    "assumptions": _simple("assumption", ("Assumption", "title"), ("If false", "impact_if_false"), ("Status", "status")),
    "constraints": _simple("constraint", ("Constraint", "title"), ("Detail", "description"), ("Type", "kind")),
    "decisions": _simple("decision", ("Decision", "title"), ("By", "decided_by"), ("Status", "status")),
    "open_questions": _simple("open_question", ("Question", "title"), ("Priority", "priority"), ("For", "directed_to"), ("Status", "status"), ("Answer", "answer")),
    "user_stories": _simple("user_story", ("Story", "title"), ("As a", "as_a"), ("I want", "i_want"), ("So that", "so_that"), ("Priority", "priority"), ("Status", "status")),
    "processes": _simple("business_process", ("Process", "title"), ("Kind", "kind"), ("Pain points", "pain_points"), ("Improvements", "improvements")),
    "change_requests": _simple("change_request", ("Change", "title"), ("Requested by", "requested_by"), ("Status", "status")),
    "meetings": _simple("meeting", ("Meeting", "title"), ("Date", "held_on"), ("Attendees", "attendees"), ("Actions", "action_items")),
    "defects": _simple("defect", ("Defect", "title"), ("Severity", "severity"), ("Class", "classification"), ("Status", "status")),
    "uat_scenarios": _simple("uat_scenario", ("Scenario", "title"), ("Role", "business_role"), ("Steps", "steps"), ("Expected", "expected"), ("Result", "result")),
    "test_cases": _simple("test_case", ("Test", "title"), ("Kind", "kind"), ("Expected", "expected"), ("Result", "result")),
    "findings": _simple("finding", ("Finding", "title"), ("Severity", "severity"), ("Suggestion", "suggestion"), ("Status", "status")),
    "research": _simple("research_note", ("Note", "title"), ("Detail", "description"), ("Evidence", "evidence")),
    "traceability": _traceability, "traceability_gaps": _gaps, "approvals": _approvals, "baselines": _baseline,
    "uat_status": _uat_status, "status_counts": _status_counts, "change_impact": _change_impact,
}


def render(db: Session, project_id: str, template: Template, narrative: dict[str, str], warnings: list[str]) -> str:
    project = db.get(Project, project_id)
    out = []
    if warnings:
        out.append("> **Draft. Not for sign-off.** " + "; ".join(warnings) + ".")
    for i, section in enumerate(template.sections, 1):
        body = DATA[section.data](db, project_id) if section.kind == "data" else narrative.get(section.key, "").strip()
        out.append(f"## {i}. {section.title}\n\n{body or '_To be completed._'}")
    return "\n\n".join(out).replace("{project}", project.name)


def reset_template(db: Session, doc_type: str) -> None:
    row = db.scalar(select(DocumentTemplate).where(DocumentTemplate.doc_type == doc_type))
    if row:
        db.delete(row)
