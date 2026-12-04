from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, Specialist, TaskContext, unknown_refs
from app.services import records
from app.services.traceability import Graph


class UserStory(Specialist):
    key = "user_story"

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        if ctx.project_id and not records.live(db, ctx.project_id, "requirement"):
            return ["At least one requirement. Stories must come from a recorded need."]
        return []

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        g = Graph.load(db, ctx.project_id)
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        ctx.facts["stories"] = {n.code for n in g.by_stage("user_story")}
        uncovered = [n.code for n in g.by_stage("functional_requirement")
                     if n.extra.get("req_type") == "functional" and not g.downstream(n.id, {"user_story"})]
        bare = [n.code for n in g.by_stage("user_story") if not g.downstream(n.id, {"acceptance_criterion"})]
        return (f"Functional requirements without a story: {', '.join(uncovered) or 'none'}\n"
                f"Stories without acceptance criteria: {', '.join(bare) or 'none'}")

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        problems = unknown_refs(ctx, output, ctx.facts.get("codes", set()))
        story_refs = {s.ref.strip() for s in output.user_stories if s.ref.strip()}
        criteria = output.acceptance_criteria
        for s in output.user_stories:
            label = s.ref or s.title[:50]
            if s.update_code:
                continue
            if not s.ref.strip():
                problems.append(Problem(f"Story '{label}' needs a ref so its criteria can point to it"))
            if not s.derives_from:
                problems.append(Problem(f"{label}: set derives_from to the requirement, feature or epic it delivers"))
            if not (s.as_a and s.i_want and s.so_that):
                problems.append(Problem(f"{label}: fill as_a, i_want and so_that"))
            mine = [c for c in criteria if s.ref.strip() and s.ref.strip() in [x.strip() for x in c.derives_from]]
            if not mine:
                problems.append(Problem(f"{label}: add acceptance criteria whose derives_from contains '{s.ref}'"))
            elif all(c.kind == "positive" for c in mine):
                problems.append(Problem(f"{label}: add at least one negative, boundary or edge criterion", hard=False))
        for c in criteria:
            label = c.ref or c.title[:50]
            if not c.update_code and not (c.given and c.when and c.then):
                problems.append(Problem(f"{label}: fill given, when and then"))
            if not c.update_code and not any(x.strip() in story_refs or x.strip().upper() in ctx.facts.get("codes", set()) for x in c.derives_from):
                problems.append(Problem(f"{label}: derives_from must name its story or requirement"))
        return problems
