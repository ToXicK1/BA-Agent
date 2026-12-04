from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, TaskContext, unknown_refs
from app.agents.committer import Committer
from app.agents.specialists.documents import DocumentWriter
from app.services import quality, records


class RequirementsEngineering(DocumentWriter):
    key = "requirements_engineering"

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        scan = quality.scan(db, ctx.project_id)
        issues = "\n".join(f"- {', '.join(i['codes'])}: {i['message']}" for i in scan["issues"][:25])
        return self.document_facts(db, ctx) + ("\n\nRule-based quality issues in current records:\n" + issues if issues else "")

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        problems = unknown_refs(ctx, output, ctx.facts.get("codes", set())) + self.document_problems(ctx, output)
        # The same lint the repository uses, applied before a requirement is stored.
        for d in output.requirements:
            for issue in quality.lint_requirement(d.ref or d.title[:40], d.title, d.description, d.req_type, d.rationale):
                if issue.severity in ("critical", "high"):
                    problems.append(Problem(f"{issue.codes[0]}: {issue.message} {issue.suggestion}", hard=False))
        return problems

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        self.commit_document(committer, ctx, output)
