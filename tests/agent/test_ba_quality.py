"""Measured quality of the deterministic BA checks on labelled examples. Model quality is measured in tests/live."""

from app.services.quality import lint_requirement
from conftest import add

GOOD = [
    "The system shall lock an account after 5 failed sign-in attempts within 15 minutes.",
    "The system shall let a receptionist move a visit to another free slot on the same day.",
    "The system shall keep audit entries for 7 years.",
    "The system shall export the visit list of a selected day as a CSV file.",
    "The system shall show a validation message when the date of birth is in the future.",
    "The system shall send one e-mail to the patient when a visit is cancelled.",
    "The system shall record who changed a visit and when.",
    "The system shall reject uploads larger than 10 MB.",
]
BAD = [
    "The system should be user friendly.", "Reports must load quickly.", "The app shall support various payment methods etc.",
    "The system shall handle errors appropriately.", "Search shall be efficient and robust.", "The limit shall be TBD.",
    "The system shall notify users in a timely manner.", "The system shall store data and the system shall delete it and must archive it.",
    "Users can export to PDF and/or Excel.", "The interface shall be modern and intuitive.",
]


def test_ambiguity_detection_precision_and_recall():
    flagged = lambda t: any(i.severity in ("critical", "high", "medium") for i in lint_requirement("FR", "Title", t, "functional"))  # noqa: E731
    recall = sum(map(flagged, BAD)) / len(BAD)
    false_alarms = sum(map(flagged, GOOD)) / len(GOOD)
    assert recall >= 0.9, [t for t in BAD if not flagged(t)]
    assert false_alarms <= 0.1, [t for t in GOOD if flagged(t)]


def test_change_impact_is_exact_on_a_known_graph(client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Reminder by text", description="The system shall send a text message.")
    add(client, pid, "requirement", title="Invoice export", description="The system shall export invoices.")
    add(client, pid, "user_story", ["FR-001"], title="Receive a text")
    add(client, pid, "user_story", ["FR-002"], title="Export the ledger")
    add(client, pid, "acceptance_criterion", ["US-001"], title="Text arrives")
    add(client, pid, "test_case", ["AC-001"], title="Check the text")
    add(client, pid, "test_case", ["US-002"], title="Check the ledger")
    client.post_(f"/projects/{pid}/links", {"upstream": "FR-001", "downstream": "US-002", "link_type": "depends_on"})
    r = client.get_(f"/projects/{pid}/impact", params={"codes": "FR-001,FR-404"})
    assert {a["code"] for a in r["affected"]} == {"US-001", "AC-001", "TC-001", "US-002", "TC-002"}
    assert r["unknown_codes"] == ["FR-404"] and r["retest"] == ["TC-001", "TC-002"]


def test_next_actions_guide_an_unfamiliar_analyst(client, project):
    pid = project["id"]
    first = client.get_(f"/projects/{pid}/overview")["next_actions"]
    assert "business problem" in first[0]["title"] and first[0]["prompt"]
    add(client, pid, "requirement", title="Reminder by text", description="The system shall send a text message.")
    titles = " ".join(a["title"] for a in client.get_(f"/projects/{pid}/overview")["next_actions"])
    assert "Write user stories" in titles and "Review 1 draft" in titles


def test_shared_epic_does_not_inflate_coverage_or_impact(client, project):
    pid = project["id"]
    for t in ("Send reminder", "Book online", "Print lists"):
        add(client, pid, "requirement", title=t, description=f"The system shall {t.lower()}.")
    add(client, pid, "epic", ["FR-001", "FR-002", "FR-003"], title="Visits")
    add(client, pid, "user_story", ["EPIC-001", "FR-001"], title="Get a reminder")
    add(client, pid, "user_story", ["EPIC-001"], title="General story")
    t = client.get_(f"/projects/{pid}/traceability")
    cells = {r["code"]: [c["code"] for c in r["cells"]["user_story"]] for r in t["matrix"]["rows"]}
    assert cells == {"FR-001": ["US-001", "US-002"], "FR-002": ["US-002"], "FR-003": ["US-002"]}
    hit = lambda code: {a["code"] for a in client.get_(f"/projects/{pid}/impact", params={"codes": code})["affected"]}  # noqa: E731
    assert "US-001" not in hit("FR-002") and {"US-001", "US-002"} <= hit("EPIC-001")
