"""Turns agent drafts into project records. The single place where agent output touches the database.

Enforced here, whatever the model says: write permissions, draft status, protection of approved records,
link rules, verified quotes, and no invented test results or decisions."""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.agents.config import AgentConfig
from app.agents.contracts import DRAFT_FIELDS, AgentOutput, DraftMeta
from app.core.errors import Conflict, DomainError, Invalid
from app.core.text import normalise, similarity
from app.memory.context import Sources
from app.models import Project
from app.security.principal import agent_principal
from app.services import records
from app.services.audit import audit
from app.services.entities import ENTITIES, EntityType

META = set(DraftMeta.model_fields)
MERGE_THRESHOLD = 0.9
# Facts an agent may never assert through a draft. They have their own evidence-checked paths.
FORCED = {
    "test_case": {"result": "not_run"},
    "uat_scenario": {"result": "not_run", "feedback": ""},
    "open_question": {"answer": ""},
}


@dataclass
class CommitResult:
    created: list[dict[str, str]] = field(default_factory=list)
    updated: list[dict[str, str]] = field(default_factory=list)
    merged: list[dict[str, str]] = field(default_factory=list)
    modification_requests: list[dict[str, str]] = field(default_factory=list)
    links: int = 0
    unverified_quotes: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    refs: dict[str, str] = field(default_factory=dict)

    def dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


class Committer:
    def __init__(self, db: Session, project_id: str, config: AgentConfig, run_id: str, sources: Sources):
        self.db, self.project_id, self.config, self.run_id, self.sources = db, project_id, config, run_id, sources
        self.actor = agent_principal(config.key)
        self.result = CommitResult()
        self._objects: dict[str, tuple[str, Any]] = {}  # ref or code -> (type, record)

    def allowed(self, type_key: str) -> bool:
        if type_key in self.config.write:
            return True
        self.result.skipped.append(f"{self.config.name} may not write {type_key.replace('_', ' ')} records")
        return False

    def note(self, bucket: str, type_key: str, record) -> None:
        getattr(self.result, bucket).append({"type": type_key, "id": record.id, "code": record.code, "title": record.title})

    def commit(self, output: AgentOutput) -> CommitResult:
        pending: list[tuple[DraftMeta, str, Any]] = []
        for name, type_key in DRAFT_FIELDS.items():
            drafts = getattr(output, name, [])
            if drafts and not self.allowed(type_key):
                continue
            for draft in drafts:
                record = self._one(type_key, draft)
                if record is not None:
                    pending.append((draft, type_key, record))
        for draft, type_key, record in pending:
            self._links(draft, type_key, record)
            self._sources(draft, type_key, record)
        return self.result

    def _one(self, type_key: str, draft: DraftMeta):
        et = ENTITIES[type_key]
        values = {**draft.model_dump(mode="json", exclude=META), **FORCED.get(type_key, {})}
        if type_key == "finding":
            values["target_codes"] = [self.result.refs.get(c, c) for c in values["target_codes"]]
        try:
            record = self._update(et, draft, values) if draft.update_code.strip() else self._create(et, values)
        except (Invalid, Conflict) as exc:
            self.result.skipped.append(f"{draft.update_code or draft.ref or values.get('title', '')[:60]}: {exc.message}")
            return None
        if record is not None:
            for key in (draft.ref.strip(), record.code):
                if key:
                    self._objects[key] = (type_key, record)
            if draft.ref.strip():
                self.result.refs[draft.ref.strip()] = record.code
        return record

    def _create(self, et: EntityType, values: dict[str, Any]):
        text = _identity(et.key, values)
        for existing in records.live(self.db, self.project_id, et.key):
            same_kind = all(getattr(existing, k) == values.get(k) for k in ("req_type", "kind") if hasattr(existing, k))
            other = _identity(et.key, records.field_values(et, existing))
            if same_kind and (normalise(text) == normalise(other) or similarity(text, other) >= MERGE_THRESHOLD):
                self.note("merged", et.key, existing)
                return existing
        record = records.create(self.db, self.project_id, et.key, values, self.actor, run_id=self.run_id,
                                reason=f"Drafted by {self.config.name}")
        self.note("created", et.key, record)
        return record

    def _update(self, et: EntityType, draft: DraftMeta, values: dict[str, Any]):
        found = records.by_code(self.db, self.project_id, [draft.update_code])
        hit = found.get(draft.update_code.strip().upper())
        if not hit or hit[0].key != et.key:
            raise Invalid(f"{draft.update_code} is not an existing {et.label.lower()}")
        record = hit[1]
        # Only fields the model actually filled in change; an omitted field is not an instruction to blank it.
        defaults = {n: f.get_default(call_default_factory=True) for n, f in et.fields.model_fields.items()}
        changes = {k: v for k, v in values.items() if k in draft.model_fields_set and v not in ("", [], {}) and v != defaults.get(k)}
        for k in (*FORCED.get(et.key, {}), "req_type"):
            changes.pop(k, None)
        before = record.version
        record, approval = records.update_record(self.db, self.project_id, et.key, record.id, changes, self.actor,
                                                 reason=f"Proposed by {self.config.name}")
        if approval:
            self.result.modification_requests.append({"code": record.code, "title": record.title, "approval_id": approval.id})
        elif record.version != before:
            self.note("updated", et.key, record)
        return record

    def resolve(self, key: str) -> tuple[str, Any] | None:
        key = key.strip()
        if key in self._objects:
            return self._objects[key]
        found = records.by_code(self.db, self.project_id, [key]).get(key.upper())
        if found:
            self._objects[key] = (found[0].key, found[1])
            return self._objects[key]
        return None

    def link(self, upstream: str, downstream: str, link_type: str, rationale: str = "") -> bool:
        up, down = self.resolve(upstream), self.resolve(downstream)
        if not up or not down:
            self.result.skipped.append(f"Link {upstream} -> {downstream}: unknown record")
            return False
        try:
            records.link(self.db, self.project_id, up[1], up[0], down[1], down[0], self.actor, link_type=link_type, rationale=rationale)
        except DomainError as exc:
            self.result.skipped.append(f"Link {up[1].code} -> {down[1].code}: {exc.message}")
            return False
        self.result.links += 1
        return True

    def _links(self, draft: DraftMeta, type_key: str, record) -> None:
        for upstream in draft.derives_from:
            if upstream.strip():
                self.link(upstream, record.code, "derives")
        for target in draft.depends_on:
            if target.strip():
                self.link(target, record.code, "depends_on")

    def _sources(self, draft: DraftMeta, type_key: str, record) -> None:
        kept = 0
        for citation in draft.sources:
            source = self.sources.items.get(citation.ref.strip())
            if not source:
                self.result.skipped.append(f"{record.code} cites '{citation.ref}', which is not a supplied source")
                continue
            verified = source.contains(citation.quote)
            if not verified:
                self.result.unverified_quotes.append(record.code)
            records.add_source(self.db, self.project_id, type_key, record.id, source_type=source.source_type,
                               source_id=source.source_id, label=source.label, locator=source.locator,
                               quote=citation.quote[:2000], quote_verified=verified)
            kept += 1
        if not kept:
            records.add_source(self.db, self.project_id, type_key, record.id, source_type="agent", source_id=self.run_id,
                               label=f"Inferred by {self.config.name}; no source cited")

    def answer_questions(self, answers) -> None:
        """An answer is stored only with a quote found in what a person or source actually said."""
        for a in answers:
            found = records.by_code(self.db, self.project_id, [a.code]).get(a.code.strip().upper())
            if not found or found[0].key != "open_question":
                self.result.skipped.append(f"{a.code} is not an open question")
                continue
            source = next((s for s in self.sources.items.values() if s.contains(a.quote)), None)
            if not source:
                self.result.skipped.append(f"{a.code}: the answer was not found in the supplied material, so it was not recorded")
                continue
            record = found[1]
            records.apply_changes(self.db, found[0], record, {"answer": a.answer}, self.actor, "Answer recorded from the source", status="answered")
            records.add_source(self.db, self.project_id, "open_question", record.id, source_type=source.source_type, source_id=source.source_id,
                               label=source.label, locator=source.locator, quote=a.quote[:2000], quote_verified=True)
            self.note("updated", "open_question", record)

    def result_updates(self, updates, type_key: str) -> None:
        for u in updates:
            found = records.by_code(self.db, self.project_id, [u.code]).get(u.code.strip().upper())
            source = self.sources.items.get(u.source.ref.strip())
            if not found or found[0].key != type_key or type_key not in self.config.write:
                self.result.skipped.append(f"{u.code} is not a {type_key.replace('_', ' ')} this agent can update")
            elif not source or source.source_type != "document" or not source.contains(u.source.quote):
                self.result.skipped.append(f"{u.code}: no report in this project states the result '{u.result}', so it was not recorded")
            else:
                record = found[1]
                changes = {"result": u.result} | ({"feedback": u.feedback} if type_key == "uat_scenario" and u.feedback else {})
                records.apply_changes(self.db, found[0], record, changes, self.actor, f"Result from {source.label}")
                records.add_source(self.db, self.project_id, type_key, record.id, source_type="document", source_id=source.source_id,
                                   label=source.label, locator=source.locator, quote=u.source.quote[:2000], quote_verified=True)
                self.note("updated", type_key, record)

    def update_profile(self, profile) -> None:
        """Agents fill gaps in the project profile. They never overwrite what a person wrote."""
        values = {k: v.strip() for k, v in profile.model_dump().items() if v.strip()}
        if not values or not self.allowed("project_profile"):
            return
        project = self.db.get(Project, self.project_id)
        filled = {k: v for k, v in values.items() if not getattr(project, k).strip()}
        for k, v in filled.items():
            setattr(project, k, v[:120] if k == "industry" else v[:200] if k == "client" else v[:20_000])
        if filled:
            audit(self.db, self.actor, "project.profile_filled", project_id=self.project_id, entity_type="project", entity_id=self.project_id,
                  summary=", ".join(filled), detail=filled)


def _identity(type_key: str, values: dict[str, Any]) -> str:
    if type_key == "acceptance_criterion":
        return " ".join(values.get(k, "") for k in ("given", "when", "then")) or values["title"]
    if type_key == "requirement":
        return values.get("description") or values["title"]
    if type_key == "user_story":
        return " ".join(values.get(k, "") for k in ("as_a", "i_want")) .strip() or values["title"]
    if type_key == "finding":
        return f"{values['title']} {' '.join(values.get('target_codes') or [])}"
    if type_key == "business_process":
        return f"{values.get('kind')} {values['title']}"
    return values["title"]
