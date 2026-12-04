import json
from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import PLATFORM_RULES, Problem, Specialist, TaskContext
from app.agents.contracts import AgentOutput, ReviewOutput
from app.core.text import clip
from app.integrations.llm import gateway
from app.services import quality, records, traceability


class RequirementValidation(Specialist):
    key = "requirement_validation"

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        if ctx.project_id and not records.live(db, ctx.project_id, "requirement") and not records.live(db, ctx.project_id, "user_story") \
                and not ctx.inputs.get("use_documents"):
            return ["Requirements, stories or a document to validate"]
        return []

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        scan = quality.scan(db, ctx.project_id)
        gaps = traceability.gaps(db, ctx.project_id)
        return "\n".join([
            f"Average rule-based quality: {scan['average']}",
            "Issues already found by rules (do not repeat them; look for what rules cannot see, such as contradictions, "
            "hidden assumptions and missing requirements):",
            *(f"- {', '.join(i['codes'])}: {i['message']}" for i in scan["issues"][:40]),
            "Traceability gaps:", *(f"- {g['code']}: {g['message']}" for g in gaps[:30]),
        ])

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        known = ctx.facts.get("codes", set())
        problems = []
        for f in output.findings:
            bad = [c for c in f.target_codes if c.upper() not in known]
            if bad:
                problems.append(Problem(f"Finding '{f.title[:60]}' points to unknown codes: {', '.join(bad)}"))
            if f.kind in ("contradiction", "duplicate") and len(set(f.target_codes)) < 2:
                problems.append(Problem(f"Finding '{f.title[:60]}' is a {f.kind}, so name both records in target_codes", hard=False))
        problems += [Problem(f"Score for unknown code {s.code}") for s in output.scores if s.code.upper() not in known]
        return problems

    def review(self, ctx: TaskContext, author: str, author_objective: str, output: AgentOutput, soft: list[str], evidence: str,
               previous: list[str]) -> ReviewOutput:
        """Independent challenge of another agent's work. Sees the evidence, not the author's reasoning."""
        system = (f"{PLATFORM_RULES}\n\nYou are the {ctx.config.name}, reviewing work by the {author}. You did not write it and you gain nothing by approving it.\n"
                  "Judge only: does it meet the objective, is every statement supported by the evidence, is it testable, complete and consistent "
                  "with existing records? Use verdict 'revise' only for blocking problems that the author can fix from the material. "
                  "Missing client information is not a blocking problem if it is raised as an open question. Style preferences are minor.")
        body = "\n\n".join(filter(None, [
            f"# Objective given to the author\n{author_objective}", f"# Evidence and records the author had\n{clip(evidence, ctx.limits['context_characters'] * 2)}",
            "# Problems found by automatic checks\n" + "\n".join(f"- {s}" for s in soft) if soft else "",
            "# Issues you raised last time (check that they are fixed)\n" + "\n".join(f"- {p}" for p in previous) if previous else "",
            f"# Work to review\n{json.dumps(output.model_dump(mode='json'), ensure_ascii=False)}"]))
        return gateway.complete(ctx.scope, ctx.config, system, [{"role": "user", "content": body}], ReviewOutput, purpose="peer_review")
