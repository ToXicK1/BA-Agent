from typing import Any

from app.agents.base import Problem, Specialist, TaskContext
from app.agents.committer import Committer
from app.agents.contracts import AgentOutput, ResearchPlan
from app.core.text import clip, normalise
from app.database.session import session_scope
from app.integrations.llm import gateway
from app.integrations.research import toolkit
from app.memory.context import Sources
from app.models import Project
from app.services import records


class DomainResearch(Specialist):
    """Plan queries -> the platform searches -> write notes. Only a quote found in a page the platform
    retrieved makes a note 'verified'; the model cannot set that flag."""

    key = "domain_research"

    def run(self, ctx: TaskContext) -> AgentOutput:
        ctx.sources = Sources()
        system = self.system_prompt(ctx)
        prompt = self.build_prompt(ctx)
        if "research" in ctx.config.tools:
            if "web" not in ctx.facts:  # a retry reuses the pages already fetched
                plan = gateway.complete(
                    ctx.scope, ctx.config, system,
                    [{"role": "user", "content": f"{prompt}\n\nFirst list the web searches you need (at most 4). They go to an external search "
                      "service, so use generic terms only: no client name, no person, no confidential detail."}],
                    ResearchPlan, purpose="research_plan")
                ctx.facts["web"] = toolkit.research(ctx.scope, ctx.config, self._safe_queries(ctx, plan.queries))
            found, problems = ctx.facts["web"]
            ctx.facts["problems"] = problems
            for s in found:
                ctx.sources.add("W", "research", "", f"{s.title} ({s.url})", s.url, s.text)
            web = "\n".join(ctx.sources.render(s) for s in ctx.sources.items.values() if s.source_type == "research")
            prompt += ("\n\n# Retrieved web sources\n" + (web or "None.")
                       + ("\n\nSearch problems: " + "; ".join(problems) if problems else "")
                       + "\n\nNow write the research notes. Cite retrieved sources by ref with exact quotes. A statement from general knowledge is "
                       "allowed only with an empty citations list; it will be shown to the BA as unverified.")
        output = gateway.complete(ctx.scope, ctx.config, system, [{"role": "user", "content": prompt}], self.output, purpose="research_notes")
        output.warnings += [p for p in ctx.facts.get("problems", []) if p not in output.warnings]
        return output

    @staticmethod
    def _safe_queries(ctx: TaskContext, queries: list[str]) -> list[str]:
        """Client and project names never leave the platform, even if the model puts them in a query."""
        private: list[str] = []
        if ctx.project_id:
            with session_scope() as db:
                p = db.get(Project, ctx.project_id)
                private = [normalise(p.client), normalise(p.name)]
                private += [normalise(s.title) for s in records.live(db, ctx.project_id, "stakeholder")]
        private = [x for x in private if len(x) >= 4]
        return [clip(q, 200) for q in queries if q.strip() and not any(x in normalise(q) for x in private)]

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        out = []
        for n in output.research_notes:
            for c in n.citations:
                s = ctx.sources.items.get(c.ref.strip())
                if not s:
                    out.append(Problem(f"'{n.title[:50]}' cites {c.ref}, which was not retrieved"))
                elif not s.contains(c.quote):
                    out.append(Problem(f"'{n.title[:50]}': the quote is not in {c.ref}. Copy exact words or remove the citation.", hard=False))
        return out

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        if not committer.allowed("research_note"):
            return
        for n in output.research_notes:
            valid = [(ctx.sources.items[c.ref.strip()], c.quote) for c in n.citations
                     if c.ref.strip() in ctx.sources.items and ctx.sources.items[c.ref.strip()].contains(c.quote)]
            record = records.create(committer.db, committer.project_id, "research_note", {
                "title": n.title[:500], "description": n.description, "category": n.category, "evidence": "verified" if valid else "unverified",
                "citations": [{"url": s.locator, "title": s.label, "quote": q} for s, q in valid],
            }, committer.actor, run_id=committer.run_id, reason=f"Written by {committer.config.name}")
            for s, q in valid:
                records.add_source(committer.db, committer.project_id, "research_note", record.id, source_type="research",
                                   label=s.label[:400], locator=s.locator[:300], quote=q[:2000], quote_verified=True)
            committer.note("created", "research_note", record)
