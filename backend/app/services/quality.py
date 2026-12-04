"""Rule-based requirement quality checks. Deterministic, explainable, and run without any LLM."""

import re
from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Any

from sqlalchemy.orm import Session

from app.core.text import tokens
from app.services import records
from app.services.traceability import Graph

VAGUE = [
    "user friendly", "user-friendly", "easy to use", "easily", "fast", "quick", "quickly", "efficient", "efficiently",
    "robust", "flexible", "seamless", "seamlessly", "intuitive", "modern", "adequate", "appropriate", "reasonable",
    "sufficient", "as needed", "as required", "as appropriate", "if possible", "where possible", "if necessary",
    "state of the art", "high quality", "good performance", "scalable", "several", "some", "many", "various", "etc",
    "and so on", "minimal", "maximise", "maximize", "optimal", "timely", "regularly", "normally", "generally",
    "in real time", "real-time", "secure", "simple", "better", "improved", "support",
]
_VAGUE = re.compile(r"(?<![\w-])(" + "|".join(re.escape(v) for v in sorted(VAGUE, key=len, reverse=True)) + r")(?![\w-])", re.I)
_PLACEHOLDER = re.compile(r"\b(TBD|TBC|TODO|to be (?:decided|determined|confirmed|defined))\b|\?\?+", re.I)
_MODAL = re.compile(r"\b(shall|must|should|will|may not|cannot|is required to|needs? to)\b", re.I)
_MEASURE = re.compile(
    r"\d|\b(WCAG|ISO|HIPAA|GDPR|PCI|SOC ?2|AES|TLS|OAuth|SAML|RBAC|one|two|three|four|five|ten|all|every|each|never|always|only)\b", re.I)
_ESCAPE = re.compile(r"\b(and/or|or similar|such as but not limited to|including but not limited to)\b", re.I)

WEIGHT = {"critical": 45, "high": 30, "medium": 15, "low": 5}


@dataclass
class Issue:
    kind: str
    severity: str
    codes: list[str]
    message: str
    suggestion: str
    rule: str

    def dict(self) -> dict[str, Any]:
        return asdict(self)


def lint_requirement(code: str, title: str, description: str, req_type: str, rationale: str = "") -> list[Issue]:
    text = description or title
    out: list[Issue] = []

    def add(kind, severity, message, suggestion, rule):
        out.append(Issue(kind, severity, [code], message, suggestion, rule))

    if not description.strip():
        add("incomplete", "high", "Has a title but no requirement statement.",
            "Write one sentence: 'The system shall ...' with a testable outcome.", "no-statement")
        return out
    if len(text.split()) < 5:
        add("incomplete", "medium", "The statement is too short to be testable.",
            "Say who does what, under which condition, with which outcome.", "too-short")
    vague = sorted({m.group(1).lower() for m in _VAGUE.finditer(text)})
    if vague:
        add("ambiguity", "medium", f"Uses words people read differently: {', '.join(vague)}.",
            "Replace each with a measurable value or a concrete behaviour.", "vague-term")
    if _PLACEHOLDER.search(text):
        add("incomplete", "high", "Contains a placeholder such as TBD.", "Raise an open question and fill the gap.", "placeholder")
    if _ESCAPE.search(text):
        add("ambiguity", "medium", "Leaves the scope open ('and/or', 'including but not limited to').",
            "List exactly what is included.", "open-ended")
    if not _MODAL.search(text):
        add("ambiguity", "low", "Does not state an obligation (shall, must).", "Use 'shall' for what is mandatory.", "no-modal")
    if len(re.findall(r"\b(?:shall|must)\b", text, re.I)) > 1 or len(text.split()) > 60:
        add("untestable", "medium", "Combines several requirements in one statement.",
            "Split it so each part can be prioritised, tested and traced alone.", "compound")
    if req_type == "non_functional" and not _MEASURE.search(text):
        add("untestable", "high", "A non-functional requirement without a measure.",
            "Add a target, such as 95% of searches return within 2 seconds at 200 concurrent users.", "nfr-no-measure")
    if not rationale.strip() and req_type == "business":
        add("incomplete", "low", "No rationale.", "Record why the business needs it.", "no-rationale")
    return out


def lint_story(code: str, story, has_criteria: bool) -> list[Issue]:
    out = []
    missing = [label for label, v in (("role", story.as_a), ("capability", story.i_want), ("benefit", story.so_that)) if not v.strip()]
    if missing:
        out.append(Issue("incomplete", "medium", [code], f"The story has no {', '.join(missing)}.",
                         "Complete 'As a ..., I want ..., so that ...'.", "story-parts"))
    if story.as_a.strip().lower() in ("user", "a user", "the user"):
        out.append(Issue("ambiguity", "low", [code], "The role is just 'user'.", "Name the stakeholder role.", "generic-role"))
    if not has_criteria:
        out.append(Issue("missing", "high", [code], "No acceptance criteria.",
                         "Add Given/When/Then criteria, including at least one negative case.", "no-criteria"))
    return out


def lint_criterion(code: str, given: str, when: str, then: str) -> list[Issue]:
    out = []
    missing = [n for n, v in (("Given", given), ("When", when), ("Then", then)) if not v.strip()]
    if missing:
        out.append(Issue("incomplete", "medium", [code], f"Missing {', '.join(missing)}.", "Complete the scenario.", "gwt-parts"))
    vague = sorted({m.group(1).lower() for m in _VAGUE.finditer(then)})
    if vague:
        out.append(Issue("untestable", "medium", [code], f"The outcome uses vague words: {', '.join(vague)}.",
                         "State what a tester can observe.", "vague-outcome"))
    return out


def duplicates(items: list[tuple[str, str]], threshold: float = 0.8) -> list[Issue]:
    out = []
    words = [(code, set(tokens(text))) for code, text in items]
    for (code_a, a), (code_b, b) in combinations(words, 2):
        total = len(a) + len(b)
        # The size check is an upper bound of the score, so most pairs need no set intersection.
        if not a or not b or 2 * min(len(a), len(b)) < threshold * total:
            continue
        score = 2 * len(a & b) / total
        if score >= threshold:
            out.append(Issue("duplicate", "medium", [code_a, code_b], f"Wording is {score:.0%} similar.",
                             "Merge them or make the difference explicit.", "similar-text"))
    return out


def scan(db: Session, project_id: str, graph: Graph | None = None) -> dict[str, Any]:
    """Every rule over the whole project, with a score per requirement."""
    graph = graph or Graph.load(db, project_id)
    requirements = [r for r in records.live(db, project_id, "requirement") if r.status not in ("retired", "rejected")]
    stories = [s for s in records.live(db, project_id, "user_story") if s.status not in ("retired", "rejected")]
    issues: list[Issue] = []
    scores: dict[str, int] = {}
    for r in requirements:
        own = lint_requirement(r.code, r.title, r.description, r.req_type, r.rationale)
        issues += own
        scores[r.code] = max(0, 100 - sum(WEIGHT[i.severity] for i in own))
    for s in stories:
        issues += lint_story(s.code, s, bool(graph.downstream(s.id, {"acceptance_criterion"}, depth=1)))
    for c in records.live(db, project_id, "acceptance_criterion"):
        if c.status not in ("retired", "rejected"):
            issues += lint_criterion(c.code, c.given, c.when, c.then)
    issues += duplicates([(r.code, r.description or r.title) for r in requirements])
    order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    issues.sort(key=lambda i: (order[i.severity], i.codes))
    return {
        "average": round(sum(scores.values()) / len(scores)) if scores else None,
        "scores": scores,
        "issues": [i.dict() for i in issues],
        "counts": {k: sum(i.kind == k for i in issues) for k in sorted({i.kind for i in issues})},
        "checked": {"requirements": len(requirements), "stories": len(stories)},
    }
