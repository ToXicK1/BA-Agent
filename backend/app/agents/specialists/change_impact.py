from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, Specialist, TaskContext
from app.agents.committer import Committer
from app.services import records
from app.services import traceability as trace


class ChangeImpact(Specialist):
    key = "change_impact"

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        requests = [c for c in records.live(db, ctx.project_id, "change_request") if c.code in {f.upper() for f in ctx.focus}]
        seeds = sorted({code for cr in requests for code in cr.affected_codes} | {c for c in ctx.focus if not c.upper().startswith("CR-")})
        description = " ".join([ctx.objective, *(f"{cr.title} {cr.description}" for cr in requests)])
        result = trace.impact(db, ctx.project_id, seeds, description)
        lines = [f"Change requests in focus: {', '.join(c.code for c in requests) or 'none yet; create one in change_requests'}",
                 f"Starting records: {', '.join(s['code'] for s in result['seeds']) or 'none named'}",
                 "Affected through links:", *(f"- {a['code']} {a['title']} ({a['relation']} via {a['via']}, {a['status']})" for a in result["affected"]),
                 "Similar wording, not linked (judge each):", *(f"- {s['code']} {s['title']}" for s in result["suggestions"]),
                 f"Approved records affected: {', '.join(result['approved_affected']) or 'none'}", f"Tests to repeat: {', '.join(result['retest']) or 'none linked'}",
                 f"Rework size from links: {result['rework']['size']}"]
        return "\n".join(lines)

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        known = ctx.facts.get("codes", set())
        bad = [c for c in (*output.additional_affected, *(a.code for a in output.affected)) if c.upper() not in known]
        problems = [Problem(f"Unknown codes: {', '.join(sorted(set(bad)))}")] if bad else []
        if not output.change_requests and not any(c.upper().startswith("CR-") for c in ctx.focus):
            problems.append(Problem("Describe the change as one item in change_requests, listing the records it directly changes in affected_codes"))
        return problems

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        """Stores the analysis on the change request. Impact is recomputed here from the links; the model adds judgement only."""
        db, pid = committer.db, committer.project_id
        codes = [x["code"] for x in committer.result.created + committer.result.updated + committer.result.merged if x["type"] == "change_request"]
        codes += [c.upper() for c in ctx.focus if c.upper().startswith("CR-")]
        for code in dict.fromkeys(codes):
            found = records.by_code(db, pid, [code]).get(code)
            if not found:
                continue
            et, cr = found
            if cr.status not in ("submitted", "in_review"):
                committer.result.skipped.append(f"{code} is already {cr.status}; its analysis was not changed")
                continue
            computed = trace.impact(db, pid, cr.affected_codes, f"{cr.title} {cr.description}")
            cr.impact = {**computed, "analysis": {
                "affected": [a.model_dump() for a in output.affected], "additional_affected": output.additional_affected,
                "testing_implications": output.testing_implications, "risks": output.risks, "rework_note": output.rework_note,
                "recommendation": output.recommendation, "confidence": output.confidence}}
            if all(x["id"] != cr.id for x in committer.result.created + committer.result.updated):
                committer.note("updated", "change_request", cr)
