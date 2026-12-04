from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, Specialist, TaskContext
from app.agents.committer import Committer
from app.services import records
from app.services import traceability as trace


class Traceability(Specialist):
    """Gaps are computed. The model only proposes links for a person to confirm."""

    key = "traceability"

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        if ctx.project_id and not records.live(db, ctx.project_id, "requirement"):
            return ["Requirements to trace"]
        return []

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        g = trace.Graph.load(db, ctx.project_id)
        ctx.facts["codes"] = {n.code for n in g.nodes.values()}
        existing = sorted(f"{g.nodes[e.from_id].code}->{g.nodes[e.to_id].code}" for e in g.edges)
        gaps = trace.gaps(db, ctx.project_id, g)
        ctx.facts["gap_count"] = len(gaps)
        return ("Existing links: " + (", ".join(existing[:300]) or "none") + f"\n\nAll {len(gaps)} gaps:\n"
                + "\n".join(f"- {x['code']} {x['title']}: {x['message']}" for x in gaps[:120]))

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        known = ctx.facts.get("codes", set())
        return [Problem(f"Link {x.upstream} -> {x.downstream} uses a code that does not exist", hard=False)
                for x in output.links if x.upstream.upper() not in known or x.downstream.upper() not in known]

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        for x in output.links:
            committer.link(x.upstream, x.downstream, x.link_type, x.rationale)
