from typing import Any

from sqlalchemy.orm import Session

from app.agents.base import Problem, TaskContext, unknown_refs
from app.agents.committer import Committer
from app.agents.specialists.documents import DocumentWriter
from app.services import records


class Documentation(DocumentWriter):
    key = "documentation"

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        if ctx.inputs.get("document_type") == "meeting_summary" and (ctx.inputs.get("use_documents") or ctx.upstream):
            return []  # the meeting itself comes from the transcript or an earlier task
        return super().preflight(db, ctx)

    def gather(self, db: Session, ctx: TaskContext) -> str:
        if not ctx.project_id:
            return ""
        ctx.facts["codes"] = {code for _, code, _, _ in records.code_index(db, ctx.project_id).values()}
        return self.document_facts(db, ctx)

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        return unknown_refs(ctx, output, ctx.facts.get("codes", set())) + self.document_problems(ctx, output)

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        self.commit_document(committer, ctx, output)
