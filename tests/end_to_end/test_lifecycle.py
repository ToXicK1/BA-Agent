"""One client engagement from first message to UAT acceptance, through the public API only."""

from app.services.docx_io import read_docx
from app.services.templates import defaults
from conftest import DONE, approve, plan, task, work

TRANSCRIPT = b"""WEBVTT

00:00:10.000 --> 00:00:20.000
<v Dana Reyes>Our no-show rate is 18 percent and we want it below 10 percent within six months.

00:00:30.000 --> 00:00:40.000
<v Dana Reyes>Patients must get a text message 24 hours before the visit.

00:01:00.000 --> 00:01:10.000
<v Omar Haddad>We agreed that only receptionists may cancel a visit on the same day.

00:01:20.000 --> 00:01:30.000
<v Omar Haddad>I am not sure whether patients should pay online.
"""
APPROVE = {"verdict": "approve", "summary": "Good.", "issues": []}


def test_discovery_to_uat_acceptance(ask, llm, client):
    llm.on("ReviewOutput", APPROVE).on("Consolidation", DONE).on("ValidationOutput", {"summary": "Checked.", "findings": []})

    # 1. A new client described in plain language becomes a project with questions, not requirements.
    llm.on("ExecutionPlan", plan(task("discover", "requirement_discovery"), new_project={"name": "Visit reminders", "client": "Northside", "industry": "Healthcare"}))
    llm.on("DiscoveryOutput", {"summary": "Started.", "open_questions": [{"title": "Should patients pay online?", "priority": "high", "directed_to": "Dana Reyes"}]})
    run, reply, conversation = ask("New client Northside wants a healthcare appointment platform")
    pid = run["project_id"]
    P = f"/projects/{pid}"
    assert reply["payload"]["next_questions"][0]["title"] == "Should patients pay online?"

    # 2. A BRD is refused: there is not enough information.
    llm.on("ExecutionPlan", plan(task("brd", "requirements_engineering", document_type="brd")))
    run, reply, _ = ask("Write the BRD", conversation_id=conversation)
    assert run["tasks"][0]["status"] == "needs_information" and client.get_(f"{P}/records/deliverable")["total"] == 0

    # 3. The meeting transcript is analysed with sources down to the timestamp.
    doc = client.ok("POST", f"{P}/source-documents", files={"file": ("kickoff.vtt", TRANSCRIPT)})
    work()
    llm.on("DiscoveryOutput", lambda r: {
        "summary": "Extracted.", "profile": {"business_problem": "18 percent of visits are missed"},
        "objectives": [{"ref": "O1", "title": "No-show rate below 10 percent", "success_metric": "below 10 percent within six months",
                        "sources": [{"ref": "S1", "quote": "we want it below 10 percent within six months"}]}],
        "stakeholders": [{"title": "Dana Reyes", "role": "Sponsor"}, {"title": "Omar Haddad", "role": "Operations"}],
        "requirements": [
            {"ref": "R1", "title": "Text reminder", "description": "The system shall send the patient a text message 24 hours before the visit.", "priority": "must",
             "derives_from": ["O1"], "sources": [{"ref": "S1", "quote": "Patients must get a text message 24 hours before the visit"}]},
            {"ref": "R2", "title": "Same-day cancellation", "description": "The system shall let only receptionists cancel a visit on the same day.", "derives_from": ["O1"],
             "sources": [{"ref": "S1", "quote": "only receptionists may cancel a visit on the same day"}]},
            {"ref": "R3", "title": "Phone capture", "description": "The system shall store one mobile number for each patient.", "derives_from": ["O1"],
             "sources": [{"ref": "S1", "quote": "this sentence is not in the transcript"}]}],
        "decisions": [{"title": "Only receptionists cancel on the same day", "decided_by": "Omar Haddad", "sources": [{"ref": "S1", "quote": "We agreed that only receptionists may cancel"}]}],
        "meetings": [{"title": "Kickoff", "attendees": ["Dana Reyes", "Omar Haddad"], "minutes": "No-shows discussed."}]})
    llm.on("DocumentationOutput", {"summary": "Written.", "document": {"doc_type": "meeting_summary", "title": "Kickoff summary", "sections": [
        {"key": s.key, "markdown": "Text."} for s in defaults()["meeting_summary"].sections]}})
    run, reply, _ = ask("Analyse the kickoff", conversation_id=conversation, mode="meeting_analysis", document_ids=[doc["id"]])
    assert {t["key"] for t in run["tasks"]} == {"extract_1", "summary", "validate"}
    reqs = {r["code"]: r for r in client.get_(f"{P}/records/requirement")["items"]}
    source = client.get_(f"{P}/records/requirement/{reqs['FR-001']['id']}")["sources"][0]
    assert source["quote_verified"] and source["label"] == "kickoff.vtt" and "00:00:10" in source["locator"]
    assert client.get_(f"{P}/records/requirement/{reqs['FR-003']['id']}")["sources"][0]["quote_verified"] is False
    assert any("not found word for word" in w for w in reply["payload"]["warnings"])
    assert all(r["status"] == "draft" for r in reqs.values())

    # 4. The analyst answers a question in chat; the answer keeps its source.
    llm.on("DiscoveryOutput", {"summary": "Recorded.", "answered_questions": [{"code": "Q-001", "answer": "No online payment", "quote": "no online payment in release 1"}]})
    llm.on("ResearchPlan", {"queries": []}).on("ResearchOutput", {"summary": "x", "research_notes": []})
    ask("Dana confirmed: no online payment in release 1", conversation_id=conversation, mode="guided_discovery")
    q = client.get_(f"{P}/records/open_question")["items"][0]
    assert q["status"] == "answered" and client.get_(f"{P}/records/open_question/{q['id']}")["sources"][-1]["source_type"] == "conversation"

    # 5. People approve and baseline.
    approve(client, pid, client.get_(f"{P}/records/objective")["items"][0], *reqs.values())
    b = client.post_(f"{P}/approvals/baseline", {"name": "Release 1"})
    client.post_(f"{P}/approvals/{b['id']}/decide", {"decision": "approved", "on_behalf_of": "Dana Reyes"})

    # 6. The BRD is now possible and contains the approved records.
    llm.on("ExecutionPlan", plan(task("brd", "requirements_engineering", document_type="brd")))
    llm.on("RequirementsOutput", {"summary": "Written.", "document": {"doc_type": "brd", "title": "BRD Visit reminders", "sections": [
        {"key": s.key, "markdown": "Narrative."} for s in defaults()["brd"].sections if s.kind == "narrative"]}})
    run, _, _ = ask("Write the BRD", conversation_id=conversation)
    brd = next(c for c in run["tasks"][0]["committed"]["created"])
    content = client.get_(f"{P}/deliverables/{brd['id']}/export", params={"format": "docx"}).content
    words = "\n".join(t for _, t in read_docx(content))
    assert "The system shall send the patient a text message" in words and "approved" in words

    # 7. Stories, tests, UAT.
    story = {"ref": "US1", "title": "Get a reminder", "as_a": "patient", "i_want": "a text message", "so_that": "I attend", "derives_from": ["FR-001"]}
    ac = {"title": "Sent", "given": "a visit tomorrow", "when": "24 hours remain", "then": "one text message is sent", "derives_from": ["US1"]}
    llm.on("ExecutionPlan", plan(task("stories", "user_story"), task("qa", "qa_coordination", ["stories"]), task("uat", "uat", ["stories"])))
    llm.on("UserStoryOutput", {"summary": "x", "user_stories": [story], "acceptance_criteria": [ac, {**ac, "title": "No number", "kind": "negative", "given": "no phone number", "then": "staff see a warning"}]})
    llm.on("QaOutput", {"summary": "x", "test_cases": [{"title": "Reminder is sent", "steps": ["Book", "Wait"], "expected": "One text message", "derives_from": ["AC-001"]}]})
    llm.on("UatOutput", {"summary": "x", "uat_scenarios": [{"title": "Reminder day", "business_role": "Receptionist", "steps": ["Book a visit"], "expected": "Patient is reminded",
                                                           "derives_from": ["FR-001"]}]})
    run, _, _ = ask("Create stories, tests and UAT", conversation_id=conversation)
    assert run["status"] == "completed"
    row = next(r for r in client.get_(f"{P}/traceability")["matrix"]["rows"] if r["code"] == "FR-001")
    assert all(row["cells"][k] for k in ("objective", "user_story", "acceptance_criterion", "test_case", "uat_scenario"))

    # 8. A change is analysed, not silently applied.
    llm.on("ExecutionPlan", plan(task("impact", "change_impact", focus_codes=["FR-001"])))
    llm.on("ChangeImpactOutput", {"summary": "x", "change_requests": [{"title": "Send 48 hours before", "description": "48 instead of 24 hours", "affected_codes": ["FR-001"]}]})
    ask("The client wants reminders 48 hours before", conversation_id=conversation)
    cr = client.get_(f"{P}/records/change_request")["items"][0]
    assert {"US-001", "AC-001", "TC-001", "UAT-001", "OBJ-001"} <= {a["code"] for a in cr["impact"]["affected"]}

    # 9. Acceptance is recorded for a named client person, with evidence.
    s = client.get_(f"{P}/records/uat_scenario")["items"][0]
    client.ok("PATCH", f"{P}/records/uat_scenario/{s['id']}", json={"values": {"result": "pass"}})
    a = client.post_(f"{P}/approvals/uat")
    client.post_(f"{P}/approvals/{a['id']}/decide", {"decision": "approved", "on_behalf_of": "Dana Reyes", "evidence": "Signed form"})
    row = next(r for r in client.get_(f"{P}/traceability")["matrix"]["rows"] if r["code"] == "FR-001")
    assert row["acceptance"] == "accepted"
    actions = [e["action"] for e in client.get_(f"{P}/audit")]
    assert {"project.created", "document.uploaded", "record.created", "approval.approved", "run.completed"} <= set(actions)
