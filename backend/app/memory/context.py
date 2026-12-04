"""Project memory for agents: picks the relevant records, passages and messages within a character budget,
so no agent needs (or receives) the whole conversation history."""

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.text import clip, normalise, tokens
from app.database.session import session_scope
from app.integrations.llm import gateway
from app.integrations.llm.base import LlmError
from app.models import DocumentChunk, Message, Project, SourceDocument
from app.security.untrusted import wrap
from app.services import records
from app.services.entities import ENTITIES
from app.services.traceability import Graph

_embed_lock = threading.Lock()


@dataclass
class Source:
    ref: str
    source_type: str  # document | conversation | research
    source_id: str
    label: str
    locator: str
    text: str

    def contains(self, quote: str) -> bool:
        """Is this quote really in the source? Short replies count only in what the BA typed."""
        q = normalise(quote).strip(" .\"'…")
        if len(q) < (2 if self.source_type == "conversation" else 8):
            return False
        return re.search(rf"(?<!\w){re.escape(q)}(?!\w)", normalise(self.text)) is not None


@dataclass
class Sources:
    """The refs an agent may cite in this task. Anything else is not a source."""

    items: dict[str, Source] = field(default_factory=dict)

    def add(self, prefix: str, source_type: str, source_id: str, label: str, locator: str, text: str) -> Source:
        ref = f"{prefix}{sum(k.startswith(prefix) for k in self.items) + 1}"
        self.items[ref] = Source(ref, source_type, source_id, label, locator, text)
        return self.items[ref]

    def render(self, source: Source) -> str:
        return wrap(source.text, source=source.label, locator=source.locator, ref=source.ref)


def project_profile(p: Project) -> str:
    rows = [("Name", p.name), ("Client", p.client), ("Industry", p.industry), ("Description", p.description),
            ("Business problem", p.business_problem), ("Scope", p.scope_summary)]
    return "\n".join(f"{k}: {v}" if v else f"{k}: (not recorded)" for k, v in rows)


def record_line(et, r, *, full: bool) -> str:
    parts = [f"{r.code} [{r.status}] {r.title}"]
    if full:
        for name in et.field_names:
            value = getattr(r, name)
            if name in ("title", "content_md") or not value:
                continue
            if name == "model":
                value = f"{len(value.get('nodes', []))} steps: " + "; ".join(n["name"] for n in value.get("nodes", []) if n.get("name"))
            if isinstance(value, list):
                value = "; ".join(str(v) if not isinstance(v, dict) else ", ".join(str(x) for x in v.values()) for v in value)
            parts.append(f"{name}={clip(str(value), 600)}")
    return " | ".join(parts)


def relevant_records(db: Session, project_id: str, types: list[str], query: str, focus: list[str], budget: int) -> str:
    """Focus codes and their neighbours first, then by word overlap with the task. What does not fit is
    listed by code and title, and what still does not fit is counted, so the agent knows it exists."""
    graph = Graph.load(db, project_id)
    by_code = {n.code: n.id for n in graph.nodes.values()}
    focus_ids = {by_code[c.upper()] for c in focus if c.upper() in by_code}
    near = {n for f in focus_ids for n in graph.down[f] | graph.up[f] | graph.depends[f] | graph.dependents[f]}
    words = Counter(tokens(query))
    ranked = []
    for key in types:
        if key not in ENTITIES:
            continue
        et = ENTITIES[key]
        for r in records.live(db, project_id, key):
            if r.status in ("retired", "rejected", "dismissed", "resolved", "superseded") and r.id not in focus_ids:
                continue
            overlap = len(set(tokens(f"{r.title} {r.description}")) & set(words))
            score = 1000 * (r.id in focus_ids) + 100 * (r.id in near) + overlap + (0.5 if r.status == "approved" else 0)
            ranked.append((score, et, r))
    ranked.sort(key=lambda x: (-x[0], x[2].code))
    full, short, used, omitted = {}, {}, 0, Counter()
    links = {n.id: graph.codes(graph.up[n.id]) for n in graph.nodes.values()}
    for _, et, r in ranked:
        line = record_line(et, r, full=True)
        if links.get(r.id):
            line += f" | derives from {', '.join(links[r.id])}"
        if used + len(line) <= budget * 0.85:
            full.setdefault(et.plural, []).append(line)
        else:
            line = record_line(et, r, full=False)
            if used + len(line) > budget:
                omitted[et.plural] += 1
                continue
            short.setdefault(et.plural, []).append(line)
        used += len(line)
    out = []
    for name in dict.fromkeys([*full, *short]):
        out.append(f"## {name}\n" + "\n".join(full.get(name, []) + short.get(name, [])))
    if omitted:
        out.append("Not shown for length: " + ", ".join(f"{n} {k.lower()}" for k, n in omitted.items()))
    return "\n\n".join(out) or "(no records yet)"


def bm25(query: str, texts: list[str]) -> np.ndarray:
    docs = [Counter(tokens(t)) for t in texts]
    lengths = np.array([sum(d.values()) or 1 for d in docs], dtype=float)
    average = lengths.mean() if len(lengths) else 1.0
    scores = np.zeros(len(docs))
    for term in set(tokens(query)):
        tf = np.array([d[term] for d in docs], dtype=float)
        df = int((tf > 0).sum())
        if df:
            idf = math.log(1 + (len(docs) - df + 0.5) / (df + 0.5))
            scores += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * lengths / average))
    return scores


def search_passages(project_id: str, query: str, *, limit: int = 8, document_ids: list[str] | None = None) -> list[dict]:
    """BM25, plus cosine similarity when an embedding model is configured. Always scoped to one project."""
    with session_scope() as db:
        where = [DocumentChunk.project_id == project_id, SourceDocument.status == "ready"]
        if document_ids:
            where.append(DocumentChunk.document_id.in_(document_ids))
        rows = db.execute(select(DocumentChunk, SourceDocument.filename).join(
            SourceDocument, SourceDocument.id == DocumentChunk.document_id).where(*where)).all()
    if not rows:
        return []
    chunks = [c for c, _ in rows]
    scores = bm25(query, [c.text for c in chunks])
    if scores.max() > 0:
        scores = scores / scores.max()
    semantic = _semantic(project_id, query, chunks)
    if semantic is not None:
        scores = 0.5 * scores + 0.5 * semantic
    order = [int(i) for i in np.argsort(-scores)[:limit] if scores[i] > 0]
    return [{"chunk_id": chunks[i].id, "document_id": chunks[i].document_id, "filename": rows[i][1], "locator": chunks[i].locator,
             "text": chunks[i].text, "score": round(float(scores[i]), 3)} for i in order]


def _semantic(project_id: str, query: str, chunks: list[DocumentChunk]) -> np.ndarray | None:
    try:
        result = gateway.embed([query], project_id=project_id)
        if result is None:
            return None
        model, (vector,) = result
        with _embed_lock:
            missing = [c for c in chunks if c.embedding_model != model]
            if missing:
                _, vectors = gateway.embed([c.text for c in missing], project_id=project_id)
                with session_scope() as db:
                    for c, v in zip(missing, vectors, strict=True):
                        c.embedding, c.embedding_model = v, model
                        db.merge(c)
        matrix = np.array([c.embedding for c in chunks], dtype=float)
    except (LlmError, ValueError):
        return None  # logged by the gateway; lexical ranking still works
    q = np.array(vector, dtype=float)
    norms = np.linalg.norm(matrix, axis=1) * np.linalg.norm(q)
    return np.clip(matrix @ q / np.where(norms == 0, 1, norms), 0, 1)


def document_batches(db: Session, project_id: str, document_ids: list[str], batch_chars: int) -> list[dict]:
    """Whole documents split into ordered chunk ranges for parallel extraction."""
    out = []
    for document_id in document_ids:
        doc = db.scalar(select(SourceDocument).where(SourceDocument.id == document_id, SourceDocument.project_id == project_id))
        if not doc or doc.status != "ready":
            continue
        start, size, last = 0, 0, -1
        rows = db.execute(select(DocumentChunk.ordinal, DocumentChunk.text).where(
            DocumentChunk.document_id == document_id).order_by(DocumentChunk.ordinal))
        for ordinal, text in rows:
            if size and size + len(text) > batch_chars:
                out.append({"document_id": document_id, "filename": doc.filename, "from": start, "to": ordinal - 1})
                start, size = ordinal, 0
            size += len(text)
            last = ordinal
        if last >= 0:
            out.append({"document_id": document_id, "filename": doc.filename, "from": start, "to": last})
    return out


def add_chunk_range(db: Session, project_id: str, sources: Sources, batch: dict) -> None:
    rows = db.execute(select(DocumentChunk, SourceDocument.filename).join(
        SourceDocument, SourceDocument.id == DocumentChunk.document_id).where(
        DocumentChunk.project_id == project_id, DocumentChunk.document_id == batch["document_id"],
        DocumentChunk.ordinal.between(batch["from"], batch["to"])).order_by(DocumentChunk.ordinal))
    for c, filename in rows:
        sources.add("S", "document", c.document_id, filename, c.locator, c.text)


def conversation_tail(db: Session, conversation_id: str, before_message_id: str, *, limit: int = 8, chars: int = 6000) -> str:
    current = db.get(Message, before_message_id)
    rows = list(db.scalars(select(Message).where(
        Message.conversation_id == conversation_id, Message.created_at < current.created_at
    ).order_by(Message.created_at.desc()).limit(limit))) if current else []
    out, used = [], 0
    for m in rows:
        line = f"{'BA' if m.role == 'user' else 'Lead BA'}: {clip(m.content, 1500)}"
        if used + len(line) > chars:
            break
        out.append(line)
        used += len(line)
    return "\n\n".join(reversed(out))
