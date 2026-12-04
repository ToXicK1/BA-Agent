from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, Specialist, TaskContext, unknown_refs
from app.agents.committer import Committer
from app.services import records
from app.services.approvals import uat_summary
from app.services.traceability import Graph


class Uat(Specialist):
    key = "uat"

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        if ctx.project_id and not records.live(db, ctx.project_id, "requirement"):
            return ["Requirements that describe what the client will accept"]
        return []

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        g = Graph.load(db, ctx.project_id)
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        missing = [f"{n.code} {n.title}" for n in g.by_stage("functional_requirement") + g.by_stage("business_requirement")
                   if not g.downstream(n.id, {"uat_scenario"})]
        s = uat_summary(db, ctx.project_id)
        return (f"Requirements without a UAT scenario: {'; '.join(missing) or 'none'}\nUAT status: {s['counts']}, open defects {s['open_defects']}\n"
                f"Open points: {'; '.join(s['gaps']) or 'none'}\nOnly a client representative can accept UAT.")

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        problems = unknown_refs(ctx, output, ctx.facts.get("codes", set()))
        for s in output.uat_scenarios:
            label = s.ref or s.title[:50]
            if s.update_code:
                continue
            if not s.derives_from:
                problems.append(Problem(f"{label}: derives_from must name the requirement or story it accepts"))
            if not s.steps or not s.expected.strip() or not s.business_role.strip():
                problems.append(Problem(f"{label}: needs business_role, steps and an expected outcome in business terms"))
        return problems

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        committer.result_updates(output.result_updates, "uat_scenario")
