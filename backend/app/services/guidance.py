"""Readiness gates and next actions: what is missing, and what the BA should do about it."""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.models import AgentRun, Approval, Project, SourceDocument
from app.services import quality, records, traceability
from app.services.approvals import baseline_drift, uat_summary


def get_project(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise NotFound("Project not found")
    return project


def readiness(db: Session, project_id: str, doc_type: str) -> dict[str, Any]:
    """Is there enough real information to write this document? `blocking` stops generation;
    `warnings` are printed in the document so nobody mistakes a draft for a final."""
    project = get_project(db, project_id)

    def active(type_key: str) -> list:
        return [r for r in records.live(db, project_id, type_key) if r.status not in ("retired", "rejected")]

    reqs = active("requirement")
    business = [r for r in reqs if r.req_type == "business"]
    system = [r for r in reqs if r.req_type != "business"]
    blocking: list[str] = []
    warnings: list[str] = []

    def need(ok: Any, message: str) -> None:
        if not ok:
            blocking.append(message)

    if doc_type == "brd":
        need(project.business_problem.strip() or active("objective"), "The business problem or at least one business objective")
        need(active("stakeholder"), "At least one stakeholder")
        need(len(reqs) >= 3, f"At least 3 requirements (there are {len(reqs)})")
    elif doc_type in ("frd", "srs"):
        need(len(system) >= 3, f"At least 3 functional or other system requirements (there are {len(system)})")
        if doc_type == "srs":
            need([r for r in reqs if r.req_type in ("non_functional", "security", "compliance")],
                 "At least one non-functional, security or compliance requirement")
    elif doc_type == "requirements_report":
        need(reqs, "At least one requirement")
    elif doc_type in ("uat_plan", "uat_report"):
        need(active("uat_scenario"), "At least one UAT scenario")
    elif doc_type == "change_impact_report":
        need(records.live(db, project_id, "change_request"), "A change request")
    elif doc_type == "meeting_summary":
        need(records.live(db, project_id, "meeting"), "A recorded meeting")

    critical = [q.code for q in records.live(db, project_id, "open_question") if q.status == "open" and q.priority == "high"]
    if doc_type in ("brd", "frd", "srs"):
        unapproved = [r.code for r in reqs if r.status != "approved"]
        if unapproved:
            warnings.append(f"{len(unapproved)} of {len(reqs)} requirements are not approved")
        if critical:
            warnings.append(f"{len(critical)} high-priority questions are unanswered: {', '.join(critical[:8])}")
        if doc_type == "brd" and not business:
            warnings.append("No business-level requirements are recorded")
    return {"doc_type": doc_type, "ready": not blocking, "blocking": blocking, "warnings": warnings,
            "final": not blocking and not warnings}


def next_actions(db: Session, project_id: str, graph: traceability.Graph | None = None,
                 gap_list: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Ordered by what blocks the most work. Each action names the screen that resolves it."""
    out: list[dict[str, Any]] = []

    def add(priority: int, title: str, why: str, page: str, prompt: str = "", codes: list[str] | None = None) -> None:
        out.append({"priority": priority, "title": title, "why": why, "page": page, "prompt": prompt, "codes": codes or []})

    project = get_project(db, project_id)
    objectives = records.live(db, project_id, "objective")
    reqs = [r for r in records.live(db, project_id, "requirement") if r.status not in ("retired", "rejected")]
    stories = records.live(db, project_id, "user_story")
    questions = [q for q in records.live(db, project_id, "open_question") if q.status == "open"]
    failed_docs = db.scalar(select(func.count()).select_from(SourceDocument).where(
        SourceDocument.project_id == project_id, SourceDocument.status == "failed"))
    pending = list(db.scalars(select(Approval).where(Approval.project_id == project_id, Approval.status == "pending")))

    if pending:
        add(1, f"Decide {len(pending)} pending approval(s)", "Work that depends on them waits.", "approvals")
    if failed_docs:
        add(1, f"Fix {failed_docs} document(s) that could not be read", "Their content is not in the project yet.", "documents")
    high = [q for q in questions if q.priority == "high"]
    if high:
        add(2, f"Get answers to {len(high)} high-priority question(s)", high[0].title, "knowledge",
            "Prepare an agenda for my next client meeting covering the open high-priority questions.", [q.code for q in high[:6]])
    if not project.business_problem.strip() and not objectives:
        add(2, "Establish the business problem and objectives", "Requirements cannot be prioritised without them.", "assistant",
            "Start guided discovery for this project.")
    if not records.live(db, project_id, "stakeholder"):
        add(3, "Identify stakeholders", "Missing a stakeholder is a common cause of late requirements.", "assistant",
            "Who are the likely stakeholders for this project, and what should I ask each of them?")
    findings = [f for f in records.live(db, project_id, "finding") if f.status == "open" and f.severity in ("critical", "high")]
    if findings:
        add(3, f"Resolve {len(findings)} serious finding(s)", findings[0].title, "quality", "", [f.code for f in findings[:6]])
    drafts = [r for r in reqs if r.status == "draft"]
    if drafts:
        add(4, f"Review {len(drafts)} draft requirement(s) and submit them for approval",
            "Only approved requirements can be baselined.", "requirements", "", [r.code for r in drafts[:6]])
    elif reqs and not baseline_drift(db, project_id):
        add(4, "Baseline the approved requirements", "A baseline makes later scope changes visible.", "approvals")
    if reqs:
        if gap_list is None:
            gap_list = traceability.gaps(db, project_id, graph)

        def codes(kind: str, type_key: str = "") -> list[str]:
            return [g["code"] for g in gap_list if g["gap"] == kind and (not type_key or g["type"] == type_key)]

        if no_story := codes("no_story"):
            add(5, f"Write user stories for {len(no_story)} requirement(s)", "Nothing delivers them yet.", "stories",
                "Convert the requirements that have no user story into stories with acceptance criteria.", no_story[:6])
        if orphan := codes("orphan_story"):
            add(4, f"Link {len(orphan)} story or stories to a requirement", "Unlinked stories may be scope creep.", "traceability", "", orphan[:6])
        if no_ac := codes("no_criteria", "user_story"):
            add(5, f"Add acceptance criteria to {len(no_ac)} story or stories", "Developers and testers need them.", "stories",
                "Write acceptance criteria for the stories that have none.", no_ac[:6])
        if stories and (untested := codes("untested")):
            add(6, f"Plan tests for {len(untested)} untested requirement(s)", "Untested requirements cannot be accepted.", "qa",
                "Map requirements to test cases and identify missing scenarios.", untested[:6])
        uat = uat_summary(db, project_id)
        if stories and not uat["total"]:
            add(7, "Prepare UAT scenarios", "The client needs business-level scenarios to accept the product.", "qa",
                "Prepare UAT scenarios for this project.")
        elif uat["counts"]["fail"]:
            add(2, f"Follow up {uat['counts']['fail']} failed UAT scenario(s)", "Failures block acceptance.", "qa")
    for cr in records.live(db, project_id, "change_request"):
        if cr.status == "submitted" and (cr.impact or {}).get("analysis"):
            add(3, f"Submit {cr.code} for a scope decision", "Its impact analysis is ready.", "changes", "", [cr.code])
        elif cr.status == "submitted":
            add(3, f"Analyse {cr.code} {cr.title}", "The impact must be known before a scope decision.", "changes",
                f"Analyse the impact of {cr.code}.", [cr.code])
    if not out:
        add(9, "Nothing is blocked", "Upload new material or ask the Lead BA for a review.", "assistant",
            "Review this project and tell me what could be improved.")
    return sorted(out, key=lambda a: a["priority"])[:12]


def overview(db: Session, project_id: str) -> dict[str, Any]:
    from app.services.entities import ENTITIES

    project = get_project(db, project_id)
    graph = traceability.Graph.load(db, project_id)
    counts = {}
    for key in ENTITIES:
        rows = records.live(db, project_id, key)
        by_status: dict[str, int] = {}
        for r in rows:
            by_status[r.status] = by_status.get(r.status, 0) + 1
        counts[key] = {"total": len(rows), "by_status": by_status}
    q = quality.scan(db, project_id, graph)
    gap_list = traceability.gaps(db, project_id, graph)
    return {
        "project": project_dict(project), "counts": counts,
        "quality": {"average": q["average"], "counts": q["counts"], "issues": len(q["issues"])},
        "coverage": traceability.coverage(db, project_id, graph), "gaps": len(gap_list),
        "uat": uat_summary(db, project_id), "baseline": baseline_drift(db, project_id),
        "next_actions": next_actions(db, project_id, graph, gap_list),
        "pending_approvals": db.scalar(select(func.count()).select_from(Approval).where(
            Approval.project_id == project_id, Approval.status == "pending")),
        "active_runs": db.scalar(select(func.count()).select_from(AgentRun).where(
            AgentRun.project_id == project_id, AgentRun.status.in_(("queued", "planning", "running", "consolidating")))),
    }


def project_dict(p: Project) -> dict[str, Any]:
    return {"id": p.id, "name": p.name, "client": p.client, "industry": p.industry, "description": p.description,
            "business_problem": p.business_problem, "scope_summary": p.scope_summary, "status": p.status,
            "token_budget": p.token_budget, "created_at": p.created_at.isoformat(), "updated_at": p.updated_at.isoformat()}
