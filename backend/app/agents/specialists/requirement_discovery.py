from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, Specialist, TaskContext, citation_problems, unknown_refs
from app.agents.committer import Committer
from app.services import records

COVERAGE = {
    "business_problem": "business problem", "objective": "objectives and success measures", "stakeholder": "stakeholders",
    "requirement": "functional requirements", "nfr": "non-functional, security and compliance needs", "constraint": "constraints",
    "assumption": "assumptions", "process": "current process",
}


class RequirementDiscovery(Specialist):
    key = "requirement_discovery"

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        from app.models import Project

        def has(key: str, *types: str) -> bool:
            return any(not types or r.req_type in types for r in records.live(db, ctx.project_id, key))

        project = db.get(Project, ctx.project_id)
        covered = {
            "business_problem": bool(project.business_problem), "objective": has("objective"), "stakeholder": has("stakeholder"),
            "requirement": has("requirement", "functional"), "nfr": has("requirement", "non_functional", "security", "compliance"),
            "constraint": has("constraint"), "assumption": has("assumption"), "process": has("business_process"),
        }
        open_q = [q for q in records.live(db, ctx.project_id, "open_question") if q.status == "open"]
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        ctx.facts["open_titles"] = [q.title for q in open_q]
        return "\n".join([
            "Discovery coverage so far: " + "; ".join(f"{COVERAGE[k]} = {'some' if v else 'NOTHING'}" for k, v in covered.items()),
            f"Open questions: {len(open_q)}. Do not ask these again: " + ("; ".join(f"{q.code} {q.title}" for q in open_q[:30]) or "none"),
        ])

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        drafts = [*output.objectives, *output.requirements, *output.business_rules, *output.decisions]
        problems = unknown_refs(ctx, output, ctx.facts.get("codes", set())) + citation_problems(ctx, drafts)
        for d in output.decisions:
            if not any((s := ctx.sources.items.get(c.ref.strip())) and s.contains(c.quote) for c in d.sources):
                problems.append(Problem(f"Decision '{d.title[:60]}' has no quote from a source. Remove it or turn it into an open question."))
        if len(output.open_questions) > 12:
            problems.append(Problem("Ask at most 12 questions. Keep those that change the solution.", hard=False))
        return problems

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        committer.update_profile(output.profile)
        committer.answer_questions(output.answered_questions)
