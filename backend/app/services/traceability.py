"""Traceability graph: matrix, gaps and change impact. Facts here are computed, never generated."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.text import similarity
from app.models import Approval, TraceLink
from app.services import records
from app.services.entities import ENTITIES

# The lifecycle, left to right. Business and system requirements share one table.
STAGES = [
    ("objective", "Business objective"), ("business_requirement", "Business requirement"),
    ("functional_requirement", "Functional requirement"), ("epic", "Epic"), ("feature", "Feature"),
    ("user_story", "User story"), ("acceptance_criterion", "Acceptance criteria"), ("dev_task", "Development task"),
    ("test_case", "QA test case"), ("defect", "Defect"), ("uat_scenario", "UAT scenario"),
]
STAGE_KEYS = [s for s, _ in STAGES]
INACTIVE = ("retired", "rejected")
CONTAINERS = ("epic", "feature")


@dataclass(frozen=True)
class Node:
    id: str
    type: str
    code: str
    title: str
    status: str
    stage: str
    text: str
    extra: dict


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.down: dict[str, set[str]] = defaultdict(set)
        self.up: dict[str, set[str]] = defaultdict(set)
        self.depends: dict[str, set[str]] = defaultdict(set)  # id -> what it depends on
        self.dependents: dict[str, set[str]] = defaultdict(set)
        self.edges: list[TraceLink] = []

    @classmethod
    def load(cls, db: Session, project_id: str) -> "Graph":
        g = cls()
        for et in ENTITIES.values():
            if et.key in ("finding", "deliverable", "research_note", "meeting", "stakeholder"):
                continue
            for r in records.live(db, project_id, et.key):
                if r.status in INACTIVE:
                    continue
                stage = et.key
                if et.key == "requirement":
                    stage = "business_requirement" if r.req_type == "business" else "functional_requirement"
                extra = {k: getattr(r, k) for k in ("req_type", "priority", "result", "severity", "kind") if hasattr(r, k)}
                g.nodes[r.id] = Node(r.id, et.key, r.code, r.title, r.status, stage, f"{r.title} {r.description}", extra)
        for e in db.scalars(select(TraceLink).where(TraceLink.project_id == project_id)):
            if e.from_id in g.nodes and e.to_id in g.nodes:
                g.edges.append(e)
                if e.link_type == "derives":
                    g.down[e.from_id].add(e.to_id)
                    g.up[e.to_id].add(e.from_id)
                elif e.link_type == "depends_on":
                    g.depends[e.to_id].add(e.from_id)
                    g.dependents[e.from_id].add(e.to_id)
        return g

    @cached_property
    def _direct_stories(self) -> set[str]:
        """Stories that name their own requirement. An epic they share with other requirements must not
        make them count for those too, or coverage and impact would be overstated."""
        return {n.id for n in self.nodes.values() if n.type == "user_story" and any(self.nodes[u].type == "requirement" for u in self.up[n.id])}

    def _select(self, ids: set[str], types: set[str] | None) -> set[str]:
        return {n for n in ids if types is None or self.nodes[n].type in types or self.nodes[n].stage in types}

    def downstream(self, node_id: str, types: set[str] | None = None, depth: int = 20) -> set[str]:
        direct = set() if self.nodes[node_id].type in CONTAINERS else self._direct_stories
        seen, frontier = {node_id}, {node_id}
        for _ in range(depth):
            frontier = {c for f in frontier for c in self.down.get(f, ())
                        if not (self.nodes[f].type in CONTAINERS and c in direct)} - seen
            if not frontier:
                break
            seen |= frontier
        return self._select(seen - {node_id}, types)

    def upstream(self, node_id: str, types: set[str] | None = None, depth: int = 20) -> set[str]:
        direct = self._direct_stories
        seen, frontier = {node_id}, {node_id}
        for _ in range(depth):
            following: set[str] = set()
            for f in frontier:
                for parent in self.up.get(f, ()):
                    if f in direct and self.nodes[parent].type in CONTAINERS:
                        seen.add(parent)  # its epic is related, the epic's other requirements are not
                    else:
                        following.add(parent)
            frontier = following - seen
            if not frontier:
                break
            seen |= frontier
        return self._select(seen - {node_id}, types)

    def by_stage(self, stage: str) -> list[Node]:
        return sorted((n for n in self.nodes.values() if n.stage == stage), key=lambda n: n.code)

    def codes(self, ids) -> list[str]:
        return sorted(self.nodes[i].code for i in ids)


def _accepted(db: Session, project_id: str) -> Approval | None:
    return db.scalar(select(Approval).where(
        Approval.project_id == project_id, Approval.checkpoint == "uat_acceptance", Approval.status == "approved"
    ).order_by(Approval.decided_at.desc()))


def matrix(db: Session, project_id: str, graph: Graph | None = None) -> dict[str, Any]:
    g = graph or Graph.load(db, project_id)
    acceptance = _accepted(db, project_id)
    rows = []
    for n in g.by_stage("business_requirement") + g.by_stage("functional_requirement"):
        related = g.downstream(n.id) | g.upstream(n.id)
        cells = {stage: [{"id": i, "code": g.nodes[i].code, "type": g.nodes[i].type, "title": g.nodes[i].title,
                          "status": g.nodes[i].extra.get("result") or g.nodes[i].status}
                         for i in sorted(related, key=lambda x: g.nodes[x].code) if g.nodes[i].stage == stage]
                 for stage in STAGE_KEYS}
        uat = cells["uat_scenario"]
        passed = bool(uat) and all(u["status"] == "pass" for u in uat)
        rows.append({"id": n.id, "type": n.type, "code": n.code, "title": n.title, "status": n.status, "stage": n.stage,
                     "priority": n.extra.get("priority"), "cells": cells,
                     "acceptance": "accepted" if acceptance and passed else "uat passed" if passed else ""})
    return {"stages": [{"key": k, "label": v} for k, v in STAGES], "rows": rows,
            "accepted_at": acceptance.decided_at.isoformat() if acceptance else None}


def gaps(db: Session, project_id: str, graph: Graph | None = None) -> list[dict[str, Any]]:
    g = graph or Graph.load(db, project_id)
    out: list[dict[str, Any]] = []
    present = {n.stage for n in g.nodes.values()}

    def add(node: Node, gap: str, message: str, severity: str) -> None:
        out.append({"id": node.id, "type": node.type, "code": node.code, "title": node.title, "gap": gap,
                    "message": message, "severity": severity})

    for n in sorted(g.nodes.values(), key=lambda x: x.code):
        if n.stage == "objective" and not g.downstream(n.id, {"requirement"}):
            add(n, "objective_unaddressed", "No requirement supports this objective", "high")
        elif n.stage == "business_requirement":
            if "objective" in present and not g.upstream(n.id, {"objective"}):
                add(n, "no_objective", "Not linked to a business objective", "medium")
            if "functional_requirement" in present and not g.downstream(n.id, {"functional_requirement"}):
                add(n, "no_functional", "No functional requirement implements it", "medium")
        elif n.stage == "functional_requirement":
            if not g.upstream(n.id, {"objective", "business_requirement"}):
                add(n, "no_business_need", "Not linked to a business requirement or objective", "medium")
            functional = n.extra.get("req_type") in ("functional", "interface", "data")
            if functional and not g.downstream(n.id, {"user_story"}):
                add(n, "no_story", "No user story delivers it", "medium")
            if not g.downstream(n.id, {"acceptance_criterion"}):
                add(n, "no_criteria", "No acceptance criteria", "high" if n.extra.get("priority") == "must" else "medium")
            if not g.downstream(n.id, {"test_case"}):
                add(n, "untested", "No QA test case covers it", "high" if n.extra.get("priority") == "must" else "medium")
            if not g.downstream(n.id, {"uat_scenario"}):
                add(n, "no_uat", "No UAT scenario covers it", "low")
        elif n.stage == "user_story":
            if not g.upstream(n.id, {"requirement"}):
                add(n, "orphan_story", "Not linked to any requirement (possible scope creep)", "high")
            if not g.downstream(n.id, {"acceptance_criterion"}):
                add(n, "no_criteria", "No acceptance criteria", "high")
        elif n.stage == "acceptance_criterion":
            if not g.up[n.id]:
                add(n, "orphan_criterion", "Not linked to a story or requirement", "medium")
            if not g.downstream(n.id, {"test_case"}) and "test_case" in present:
                add(n, "criterion_untested", "No test case checks it", "medium")
        elif n.stage in ("test_case", "uat_scenario") and not g.up[n.id]:
            add(n, "orphan_test", "Not linked to a requirement, story or criterion", "medium")
        elif n.stage == "defect" and not g.up[n.id]:
            add(n, "orphan_defect", "Not linked to a test, scenario or requirement", "low")
    rank = {"high": 0, "medium": 1, "low": 2}
    return sorted(out, key=lambda x: (rank[x["severity"]], x["code"]))


def coverage(db: Session, project_id: str, graph: Graph | None = None) -> dict[str, Any]:
    g = graph or Graph.load(db, project_id)
    reqs = g.by_stage("functional_requirement")
    stories = g.by_stage("user_story")
    tests = g.by_stage("test_case")

    def share(items: list[Node], types: set[str]) -> dict[str, int]:
        return {"covered": sum(bool(g.downstream(n.id, types)) for n in items), "total": len(items)}

    return {
        "requirements_with_stories": share([r for r in reqs if r.extra.get("req_type") == "functional"], {"user_story"}),
        "requirements_with_tests": share(reqs, {"test_case"}),
        "requirements_with_uat": share(reqs, {"uat_scenario"}),
        "stories_with_criteria": share(stories, {"acceptance_criterion"}),
        "test_results": {k: sum(t.extra.get("result") == k for t in tests) for k in ("pass", "fail", "blocked", "not_run")},
    }


def impact(db: Session, project_id: str, codes: list[str], description: str = "") -> dict[str, Any]:
    """What a change touches. Follows links down, direct parents up, dependents across, and suggests
    unlinked records with similar wording (marked as suggestions, not facts)."""
    g = Graph.load(db, project_id)
    by_code = {n.code: n for n in g.nodes.values()}
    seeds = [by_code[c.upper()] for c in codes if c.upper() in by_code]
    unknown = [c for c in codes if c.upper() not in by_code]
    affected: dict[str, dict[str, Any]] = {}

    def add(node_id: str, via: str, how: str) -> None:
        n = g.nodes[node_id]
        if node_id not in {s.id for s in seeds} and node_id not in affected:
            affected[node_id] = {"id": n.id, "type": n.type, "stage": n.stage, "code": n.code, "title": n.title,
                                 "status": n.status, "relation": how, "via": via}

    for seed in seeds:
        for i in sorted(g.downstream(seed.id)):
            add(i, seed.code, "downstream")
        for i in g.dependents[seed.id]:
            add(i, seed.code, "depends on it")
            for j in g.downstream(i):
                add(j, g.nodes[i].code, "downstream of a dependent")
        for i in g.up[seed.id]:
            add(i, seed.code, "parent to re-check")
    reference = " ".join([description, *(s.text for s in seeds)]).strip()
    suggestions = []
    if reference:
        for n in g.nodes.values():
            if n.id in affected or n in seeds or n.type not in ("requirement", "user_story", "business_rule", "business_process"):
                continue
            score = similarity(reference, n.text)
            if score >= 0.25:
                suggestions.append({"id": n.id, "type": n.type, "code": n.code, "title": n.title, "similarity": round(score, 2)})
    items = sorted(affected.values(), key=lambda a: (STAGE_KEYS.index(a["stage"]) if a["stage"] in STAGE_KEYS else 99, a["code"]))
    counts = defaultdict(int)
    for a in items:
        counts[a["type"]] += 1
    # Transparent heuristic: an order-of-magnitude size, not an estimate of hours.
    points = (3 * counts["requirement"] + 3 * counts["user_story"] + counts["acceptance_criterion"]
              + 2 * counts["dev_task"] + 2 * counts["test_case"] + counts["uat_scenario"] + 2 * len(seeds))
    approved = [a["code"] for a in items if a["status"] == "approved"] + [s.code for s in seeds if s.status == "approved"]
    return {
        "seeds": [{"code": s.code, "title": s.title, "type": s.type, "status": s.status} for s in seeds],
        "unknown_codes": unknown, "affected": items, "counts": dict(counts),
        "suggestions": sorted(suggestions, key=lambda s: -s["similarity"])[:10],
        "approved_affected": sorted(set(approved)),
        "retest": sorted(a["code"] for a in items if a["type"] in ("test_case", "uat_scenario")),
        "rework": {"size": "small" if points <= 8 else "medium" if points <= 25 else "large", "points": points,
                   "basis": "3 per requirement or story, 2 per task or test, 1 per criterion or UAT scenario"},
    }


def graph_view(db: Session, project_id: str, graph: Graph | None = None) -> dict[str, Any]:
    g = graph or Graph.load(db, project_id)
    return {
        "stages": [{"key": k, "label": v} for k, v in STAGES],
        "nodes": [{"id": n.id, "code": n.code, "title": n.title, "type": n.type, "stage": n.stage, "status": n.status}
                  for n in sorted(g.nodes.values(), key=lambda n: n.code) if n.stage in STAGE_KEYS],
        "edges": [{"id": e.id, "from": e.from_id, "to": e.to_id, "type": e.link_type, "confirmed": e.confirmed}
                  for e in g.edges],
    }
