"""Each specialist: its facts reach the prompt, bad output is rejected, and only valid work is stored."""

import pytest
from app.agents.config import defaults
from app.agents.registry import SPECIALISTS
from app.integrations.llm.base import WebSource
from app.integrations.llm.schema import strict_schema
from conftest import DONE, add, approve, plan, task, work

APPROVE = {"verdict": "approve", "summary": "Good.", "issues": []}


@pytest.fixture
def run_one(ask, llm, project):
    def go(agent, schema, *answers, expect="succeeded", objective="Do the work", **kw):
        llm.on("ExecutionPlan", plan({**task("t", agent, **kw), "objective": objective})).on("Consolidation", DONE).on("ReviewOutput", APPROVE)
        llm.on(schema, *answers)
        run, reply, _ = ask(objective, project["id"])
        t = run["tasks"][0]
        assert t["status"] == expect, t
        return t, reply["payload"]

    return go


def last_prompt(llm, schema):
    return llm.calls(schema)[-1].messages[0]["content"]


def codes(t, kind="created"):
    return [c["code"] for c in t["committed"][kind]]


def test_every_agent_has_behaviour_config_and_strict_schema():
    for key, config in defaults().items():
        assert config.instructions and config.responsibilities
        if key != "supervisor":
            schema = strict_schema(SPECIALISTS[key].output)
            assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
    assert defaults()["supervisor"].write == []


# ---- discovery

def test_discovery_decision_without_quote_is_rejected(run_one, llm):
    good = {"summary": "ok", "profile": {"business_problem": "Too many no-shows"}, "decisions": []}
    t, _ = run_one("requirement_discovery", "DiscoveryOutput", {**good, "decisions": [{"title": "Use vendor X"}]}, good,
                   objective="The clinics lose money through no-shows")
    assert "has no quote from a source" in last_prompt(llm, "DiscoveryOutput") and t["attempt"] == 2


def test_discovery_records_only_answers_really_given(run_one, client, project):
    for q in ("How many clinics are there?", "Which countries?"):
        add(client, project["id"], "open_question", title=q)
    t, payload = run_one("requirement_discovery", "DiscoveryOutput", {"summary": "ok", "answered_questions": [
        {"code": "Q-001", "answer": "14 clinics", "quote": "14 clinics"}, {"code": "Q-002", "answer": "Germany", "quote": "only in Germany"}]},
        objective="They run 14 clinics in total.")
    items = {i["code"]: i for i in client.get_(f"/projects/{project['id']}/records/open_question")["items"]}
    assert items["Q-001"]["status"] == "answered" and items["Q-002"]["status"] == "open"
    assert any("Q-002" in w for w in payload["warnings"])


def test_discovery_does_not_duplicate_existing_records(run_one, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send SMS reminders to patients.")
    t, _ = run_one("requirement_discovery", "DiscoveryOutput", {"summary": "ok", "requirements": [
        {"ref": "R1", "title": "Reminders", "description": "System shall send patients SMS reminders"}]})
    assert codes(t, "merged") == ["FR-001"] and codes(t) == []


# ---- process

def test_process_with_broken_flow_is_rejected(run_one, llm, client, project):
    nodes = [{"id": "start", "type": "start", "lane": "Desk"}, {"id": "t1", "type": "task", "name": "Call patient", "lane": "Desk"}, {"id": "end", "type": "end", "lane": "Desk"}]
    flows = [{"source": "start", "target": "t1"}, {"source": "t1", "target": "end"}]
    p = {"title": "Booking today", "kind": "as_is", "pain_points": ["Phone queue"], "model": {"lanes": ["Desk"], "nodes": nodes, "flows": flows}}
    t, _ = run_one("business_process", "ProcessOutput", {"summary": "x", "processes": [{**p, "model": {**p["model"], "flows": flows[:1]}}]}, {"summary": "x", "processes": [p]})
    assert "leads nowhere" in last_prompt(llm, "ProcessOutput")
    pid = t["committed"]["created"][0]["id"]
    assert "bpmn:userTask" not in (x := client.get_(f"/projects/{project['id']}/processes/{pid}/bpmn"))["xml"] and x["problems"] == []


# ---- requirements engineering and documents

def test_brd_is_refused_without_enough_information(run_one, llm):
    t, payload = run_one("requirements_engineering", "RequirementsOutput", expect="needs_information", document_type="brd")
    assert any("stakeholder" in m for m in t["error"]["missing"]) and llm.calls("RequirementsOutput") == []
    assert payload["failures"][0]["status"] == "needs_information"


def test_brd_tables_come_from_records(run_one, client, project):
    pid = project["id"]
    add(client, pid, "objective", title="Reduce no-shows", success_metric="30% fewer in 6 months")
    add(client, pid, "stakeholder", title="Dana Reyes", role="Sponsor")
    for i, text in enumerate(("send an SMS reminder", "let staff reschedule a visit", "list all visits of a day")):
        add(client, pid, "requirement", title=f"Need {i}", description=f"The system shall {text}.")
    narrative = [s.key for s in __import__("app.services.templates", fromlist=["x"]).defaults()["brd"].sections if s.kind == "narrative"]
    sections = [{"key": k, "markdown": f"Text {k}"} for k in narrative]
    t, _ = run_one("requirements_engineering", "RequirementsOutput", {"summary": "x", "document": {"doc_type": "brd", "title": "BRD", "sections": sections[:1]}},
                   {"summary": "x", "document": {"doc_type": "brd", "title": "BRD", "sections": sections}}, document_type="brd")
    assert t["attempt"] == 2  # the first answer missed sections
    doc = client.get_(f"/projects/{pid}/records/deliverable/{t['committed']['created'][0]['id']}")
    assert "FR-003" in doc["content_md"] and "Dana Reyes" in doc["content_md"] and "Not for sign-off" in doc["content_md"]
    assert doc["status"] == "draft" and doc["readiness"]["final"] is False


def test_weak_requirement_gets_one_repair_then_a_visible_warning(run_one, llm):
    bad = {"summary": "x", "requirements": [{"ref": "R1", "title": "Fast search", "description": "The system shall be fast", "req_type": "non_functional"}]}
    t, _ = run_one("requirements_engineering", "RequirementsOutput", bad)
    assert len(llm.calls("RequirementsOutput")) == 2 and t["validation_status"] == "passed_with_issues" and t["committed"]["check_warnings"]


# ---- stories

def test_story_without_criteria_is_rejected(run_one, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send SMS reminders.")
    story = {"ref": "US1", "title": "Reminder", "as_a": "patient", "i_want": "an SMS", "so_that": "I attend", "derives_from": ["FR-001"]}
    run_one("user_story", "UserStoryOutput", {"summary": "x", "user_stories": [story]}, expect="failed")
    assert len(llm.calls("UserStoryOutput")) == 3


def test_stories_need_requirements(run_one, llm):
    run_one("user_story", "UserStoryOutput", expect="needs_information")


# ---- validation

def test_validation_rejects_invented_codes(run_one, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall be user friendly.")
    t, _ = run_one("requirement_validation", "ValidationOutput", {"summary": "x", "findings": [{"title": "Conflict", "kind": "contradiction", "target_codes": ["FR-001", "FR-099"]}]},
                   {"summary": "x", "findings": [{"title": "No audit trail requirement", "kind": "missing", "severity": "high"}]})
    prompt = last_prompt(llm, "ValidationOutput")
    assert "FR-099" in prompt and "user friendly" in prompt and codes(t) == ["FND-001"]


# ---- research

def test_research_verified_only_with_real_quote_and_no_client_names_leave(run_one, llm, client, project, monkeypatch):
    sent = []

    def search(kind, url, key, query):
        sent.append(query)
        return [WebSource("https://example.org/law", "Health data law", "Health data must be encrypted at rest in all member states.")]

    monkeypatch.setattr("app.integrations.research.toolkit._search", search)
    monkeypatch.setattr("app.integrations.research.toolkit.fetch_page", lambda url: "")
    client.ok("PUT", "/settings/research", json={"provider": "tavily", "api_key": "tvly-key"})
    llm.on("ResearchPlan", {"queries": ["Northside Clinics data protection", "health data encryption law"]})
    note = {"title": "Encryption", "description": "Encrypt at rest", "category": "regulation"}
    t, _ = run_one("domain_research", "ResearchOutput", {"summary": "x", "research_notes": [
        {**note, "citations": [{"ref": "W1", "quote": "must be encrypted at rest"}]}, {**note, "title": "Fines", "citations": [{"ref": "W1", "quote": "fines up to 4 percent"}]},
        {**note, "title": "General", "citations": []}]})
    assert sent == ["health data encryption law"]
    got = {r["title"]: r["evidence"] for r in client.get_(f"/projects/{project['id']}/records/research_note")["items"]}
    assert got == {"Encryption": "verified", "Fines": "unverified", "General": "unverified"}


def test_research_without_search_provider_says_so(run_one, llm):
    llm.on("ResearchPlan", {"queries": ["x"]})
    _, payload = run_one("domain_research", "ResearchOutput", {"summary": "x", "research_notes": [{"title": "Term", "description": "d", "category": "terminology"}]})
    assert any("No search provider" in w for w in payload["warnings"])


# ---- traceability

def test_traceability_links_are_proposals_and_rules_apply(run_one, client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    add(client, pid, "user_story", title="Get reminded")
    t, _ = run_one("traceability", "TraceabilityOutput", {"summary": "x", "links": [{"upstream": "FR-001", "downstream": "US-001", "rationale": "same topic"},
                                                                                   {"upstream": "US-001", "downstream": "FR-001"}]})
    assert t["committed"]["links"] == 1 and "cannot derive" in t["committed"]["skipped"][0]
    edge = client.get_(f"/projects/{pid}/traceability")["graph"]["edges"][0]
    assert edge["confirmed"] is False
    client.post_(f"/projects/{pid}/links/{edge['id']}/confirm")


# ---- change impact

def test_change_impact_uses_links_and_changes_nothing(run_one, llm, client, project):
    pid = project["id"]
    fr = add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    add(client, pid, "user_story", ["FR-001"], title="Get reminded")
    add(client, pid, "test_case", ["US-001"], title="Reminder sent", steps=["book"], expected="SMS")
    approve(client, pid, fr)
    t, _ = run_one("change_impact", "ChangeImpactOutput", {"summary": "x", "change_requests": [{"title": "Use WhatsApp", "description": "WhatsApp instead of SMS", "affected_codes": ["FR-001"]}],
                                                          "affected": [{"code": "US-001", "effect": "channel", "action": "rewrite"}], "recommendation": "Discuss cost"}, focus_codes=["FR-001"])
    prompt = last_prompt(llm, "ChangeImpactOutput")
    assert "US-001 Get reminded (downstream via FR-001" in prompt and "Tests to repeat: TC-001" in prompt
    cr = client.get_(f"/projects/{pid}/records/change_request")["items"][0]
    assert cr["impact"]["approved_affected"] == ["FR-001"] and cr["impact"]["retest"] == ["TC-001"] and cr["status"] == "submitted"
    assert client.get_(f"/projects/{pid}/records/requirement/{fr['id']}")["version"] == 2  # created, approved; not edited
    assert [c["code"] for c in t["committed"]["created"]] == ["CR-001"] and t["committed"]["updated"] == []
    assert any(a["title"].startswith("Submit CR-001") for a in client.get_(f"/projects/{pid}/overview")["next_actions"])


# ---- QA and UAT

def test_qa_results_need_a_report(run_one, llm, client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    for i in (1, 2):
        add(client, pid, "test_case", ["FR-001"], title=f"Case number {i}", steps=["a"], expected="b")
    client.ok("POST", f"/projects/{pid}/source-documents", files={"file": ("qa.txt", b"TC-001 Case number 1 result: FAILED on build 7\n")})
    work()
    t, _ = run_one("qa_coordination", "QaOutput", {"summary": "x", "result_updates": [
        {"code": "TC-001", "result": "fail", "source": {"ref": "S1", "quote": "TC-001 Case number 1 result: FAILED"}},
        {"code": "TC-002", "result": "pass", "source": {"ref": "S1", "quote": "TC-002 passed"}}],
        "test_cases": [{"ref": "T1", "title": "No phone number", "steps": ["book"], "expected": "Warning shown", "kind": "negative", "result": "pass", "derives_from": ["FR-001"]}]},
        use_documents=True, objective="Review QA report case number results")
    got = {r["code"]: r["result"] for r in client.get_(f"/projects/{pid}/records/test_case")["items"]}
    assert got == {"TC-001": "fail", "TC-002": "not_run", "TC-003": "not_run"}


def test_uat_scenarios_need_business_content(run_one, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send SMS reminders.")
    s = {"ref": "U1", "title": "Book and remind", "steps": ["Book a visit"], "expected": "Patient is reminded", "derives_from": ["FR-001"]}
    t, _ = run_one("uat", "UatOutput", {"summary": "x", "uat_scenarios": [s]}, {"summary": "x", "uat_scenarios": [{**s, "business_role": "Receptionist"}]})
    assert "business_role" in last_prompt(llm, "UatOutput") and codes(t) == ["UAT-001"]


# ---- permissions and protection

def test_agent_cannot_write_outside_its_permissions(run_one, client):
    client.ok("PATCH", "/agents/requirement_discovery", json={"write": ["open_question"]})
    t, _ = run_one("requirement_discovery", "DiscoveryOutput", {"summary": "x", "requirements": [{"title": "Sneaky", "description": "The system shall x y z."}],
                                                               "open_questions": [{"title": "Who pays?"}]})
    assert codes(t) == ["Q-001"] and "may not write requirement" in t["committed"]["skipped"][0]


def test_agent_edit_of_approved_record_becomes_a_request(run_one, client, project):
    pid = project["id"]
    fr = add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    approve(client, pid, fr)
    t, _ = run_one("requirements_engineering", "RequirementsOutput", {"summary": "x", "requirements": [
        {"update_code": "FR-001", "title": "Reminder", "description": "The system shall send SMS and e-mail reminders 24 hours before a visit."}]})
    assert t["committed"]["modification_requests"][0]["code"] == "FR-001"
    assert client.get_(f"/projects/{pid}/records/requirement/{fr['id']}")["description"] == "The system shall send SMS reminders."
    a = client.get_(f"/projects/{pid}/approvals?status=pending")[0]
    assert a["requested_by_kind"] == "agent"
    client.post_(f"/projects/{pid}/approvals/{a['id']}/decide", {"decision": "approved"})
    assert "e-mail" in client.get_(f"/projects/{pid}/records/requirement/{fr['id']}")["description"]


def test_disabled_agent_is_not_used(ask, llm, client, project):
    client.ok("PATCH", "/agents/traceability", json={"enabled": False})
    llm.on("ExecutionPlan", plan(task("a", "traceability")), plan(direct_answer="The Traceability Agent is disabled."))
    assert ask("trace", project["id"])[0]["status"] == "completed"
    assert "- traceability:" not in llm.calls("ExecutionPlan")[0].messages[0]["content"]
