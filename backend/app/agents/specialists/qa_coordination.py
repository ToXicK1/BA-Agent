from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, Specialist, TaskContext, unknown_refs
from app.agents.committer import Committer
from app.services import quality, records
from app.services.traceability import Graph


class QaCoordination(Specialist):
    key = "qa_coordination"

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        if ctx.project_id and not any(records.live(db, ctx.project_id, k) for k in ("requirement", "user_story")):
            return ["Requirements or stories to test"]
        return []

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        g = Graph.load(db, ctx.project_id)
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        lines = []
        for n in g.by_stage("acceptance_criterion"):
            if not g.downstream(n.id, {"test_case"}):
                lines.append(f"- {n.code} {n.title}: no test case")
        for n in g.by_stage("functional_requirement"):
            tests = [g.nodes[t] for t in g.downstream(n.id, {"test_case"})]
            if not tests:
                lines.append(f"- {n.code} {n.title}: no test case")
            elif not any(t.extra.get("kind") in ("negative", "boundary", "edge") for t in tests):
                lines.append(f"- {n.code} {n.title}: only positive tests ({', '.join(t.code for t in tests)})")
        failing = [f"- {t.code} {t.title}: {t.extra.get('result')}" for t in g.by_stage("test_case") if t.extra.get("result") in ("fail", "blocked")]
        return "Coverage gaps:\n" + ("\n".join(lines) or "none") + "\nFailing or blocked tests:\n" + ("\n".join(failing) or "none")

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        problems = unknown_refs(ctx, output, ctx.facts.get("codes", set()))
        for t in output.test_cases:
            label = t.ref or t.title[:50]
            if t.update_code:
                continue
            if not t.derives_from:
                problems.append(Problem(f"{label}: derives_from must name the criterion, story or requirement it tests"))
            if not t.steps or not t.expected.strip():
                problems.append(Problem(f"{label}: needs steps and an expected result"))
            elif any(i.kind == "untestable" for i in quality.lint_criterion(label, "x", "x", t.expected)):
                problems.append(Problem(f"{label}: the expected result must be observable, without vague words", hard=False))
        return problems

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        committer.result_updates(output.result_updates, "test_case")
