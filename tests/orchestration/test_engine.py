"""Real engine, real database, scripted model."""

import threading
import time

from app.database.session import session_scope
from app.integrations.llm.base import LlmAuthError, LlmRateLimited, LlmRefused, LlmUnavailable
from app.models import AgentRun, AgentTask
from app.orchestration.engine import Engine
from app.workers.worker import Worker
from conftest import DONE, add, plan, task, work

REQ = {"summary": "Wrote requirements.", "requirements": [
    {"ref": "R1", "title": "SMS reminder", "description": "The system shall send an SMS reminder 24 hours before each appointment.", "req_type": "functional"}]}
APPROVE = {"verdict": "approve", "summary": "Good.", "issues": []}
FINDINGS = {"summary": "Checked.", "findings": []}
TRACE = {"summary": "Traced.", "links": []}


def by_key(run):
    return {t["key"]: t for t in run["tasks"]}


def test_direct_answer_creates_no_tasks(ask, llm):
    llm.on("ExecutionPlan", plan(direct_answer="A BRD describes **why**."))
    run, reply, _ = ask("What is a BRD?")
    assert run["status"] == "completed" and run["tasks"] == [] and "BRD" in reply["content"]
    assert run["usage"] == {"input_tokens": 100, "output_tokens": 50, "calls": 1}


def test_new_client_creates_workspace_and_discovers(ask, llm, client):
    llm.on("ExecutionPlan", plan(task("discover", "requirement_discovery"), new_project={"name": "Healthcare booking", "client": "", "industry": "Healthcare"}))
    llm.on("DiscoveryOutput", {"summary": "Started.", "open_questions": [{"title": "Who books appointments today?", "priority": "high"}],
                               "stakeholders": [{"title": "Receptionist", "role": "Books for patients"}]})
    llm.on("Consolidation", DONE)
    run, reply, _ = ask("I have a client who wants a healthcare appointment platform")
    pid = run["project_id"]
    assert client.get_(f"/projects/{pid}")["name"] == "Healthcare booking"
    assert run["status"] == "completed"
    assert reply["payload"]["next_questions"][0]["code"] == "Q-001"
    assert client.get_(f"/projects/{pid}/records/requirement")["total"] == 0


def test_sequential_dependency_gets_committed_codes(ask, llm, project):
    llm.on("ExecutionPlan", plan(task("reqs", "requirements_engineering"), task("stories", "user_story", ["reqs"])))
    llm.on("RequirementsOutput", REQ).on("ReviewOutput", APPROVE).on("Consolidation", DONE)

    def stories(request):
        prompt = request.messages[0]["content"]
        assert "Records: FR-001" in prompt and "Functional requirements without a story: FR-001" in prompt
        return {"summary": "ok", "user_stories": [{"ref": "US1", "title": "Get a reminder", "as_a": "patient", "i_want": "an SMS", "so_that": "I attend",
                                                   "derives_from": ["FR-001"]}],
                "acceptance_criteria": [{"title": "Sent", "given": "a booking", "when": "24h before", "then": "an SMS is sent", "derives_from": ["US1"]},
                                        {"title": "No phone", "given": "no phone number", "when": "24h before", "then": "no SMS is sent and staff see a warning",
                                         "kind": "negative", "derives_from": ["US1"]}]}

    llm.on("UserStoryOutput", stories)
    run, _, _ = ask("Specify reminders as stories", project["id"])
    t = by_key(run)
    assert run["status"] == "completed", run
    assert t["reqs"]["finished_at"] <= t["stories"]["started_at"]
    assert [c["code"] for c in t["stories"]["committed"]["created"]] == ["US-001", "AC-001", "AC-002"]
    assert t["stories"]["committed"]["links"] == 3


def test_independent_tasks_run_in_parallel(ask, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send a reminder by SMS.")
    barrier = threading.Barrier(2, timeout=10)  # only passes if both model calls are in flight together

    def wait(answer):
        def run(_request):
            barrier.wait()
            return answer
        return run

    llm.on("ExecutionPlan", plan(task("a", "requirement_validation"), task("b", "traceability")))
    llm.on("ValidationOutput", wait(FINDINGS)).on("TraceabilityOutput", wait(TRACE)).on("Consolidation", DONE)
    assert ask("Check everything", project["id"])[0]["status"] == "completed"


def test_invalid_plan_is_repaired_then_fails_honestly(ask, llm, project):
    bad = plan(task("a", "astrologer"))
    cyclic = plan(task("a", "traceability", ["b"]), task("b", "traceability", ["a"]))
    llm.on("ExecutionPlan", bad, cyclic, plan(direct_answer="ok"))
    assert ask("x", project["id"])[0]["status"] == "completed"
    prompts = [c.messages[0]["content"] for c in llm.calls("ExecutionPlan")]
    assert "unknown agent 'astrologer'" in prompts[1] and "in a loop" in prompts[2]
    llm.on("ExecutionPlan", bad)
    run, reply, _ = ask("y", project["id"])
    assert run["status"] == "failed" and "could not produce a valid plan" in reply["content"]


def test_conditional_task(ask, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send a reminder by SMS.")
    conditional = task("fix", "requirements_engineering", condition={"task": "check", "produced": "findings", "at_least": 1})
    llm.on("ExecutionPlan", plan(task("check", "requirement_validation"), conditional)).on("Consolidation", DONE)
    llm.on("ValidationOutput", FINDINGS)
    run, _, _ = ask("Check and fix if needed", project["id"])
    assert by_key(run)["fix"]["status"] == "skipped" and run["status"] == "completed"
    llm.on("ValidationOutput", {"summary": "s", "findings": [{"title": "Channel unclear", "kind": "ambiguity", "target_codes": ["FR-001"]}]})
    llm.on("RequirementsOutput", REQ).on("ReviewOutput", APPROVE)
    assert by_key(ask("Check and fix if needed", project["id"])[0])["fix"]["status"] == "succeeded"


def test_revision_loop_is_bounded_and_unresolved_issues_stay_visible(ask, llm, client, project):
    revise = {"verdict": "revise", "summary": "No", "issues": [{"severity": "blocking", "target": "R1", "problem": "Opt-out is missing", "fix": "State opt-out"}]}
    llm.on("ExecutionPlan", plan(task("reqs", "requirements_engineering"))).on("RequirementsOutput", REQ).on("ReviewOutput", revise).on("Consolidation", DONE)
    run, _, _ = ask("Write it", project["id"])
    t = by_key(run)
    assert len(llm.calls("RequirementsOutput")) == 2 and len(llm.calls("ReviewOutput")) == 2  # max_revisions = 1
    assert "Opt-out is missing" in llm.calls("RequirementsOutput")[1].messages[0]["content"]
    assert t["reqs"]["validation_status"] == "passed_with_issues" and run["status"] == "completed_with_issues"
    finding = client.get_(f"/projects/{project['id']}/records/finding")["items"][0]
    assert finding["target_codes"] == ["FR-001"]


def test_reviewer_failure_never_counts_as_passed(ask, llm, project):
    llm.on("ExecutionPlan", plan(task("reqs", "requirements_engineering"))).on("RequirementsOutput", REQ).on("ReviewOutput", LlmRefused("no")).on("Consolidation", DONE)
    run, reply, _ = ask("Write it", project["id"])
    assert by_key(run)["reqs"]["validation_status"] == "unreviewed" and run["status"] == "completed_with_issues"
    assert any("review could not run" in w for w in reply["payload"]["warnings"])


def test_transient_errors_retry_and_are_logged(ask, llm, project, monkeypatch):
    monkeypatch.setattr("app.integrations.llm.gateway.time.sleep", lambda s: None)
    llm.on("ExecutionPlan", LlmRateLimited("slow", retry_after=1), LlmUnavailable("down"), plan(direct_answer="ok"))
    run, _, _ = ask("x", project["id"])
    assert run["status"] == "completed"
    assert [c["status"] for c in run["calls"]] == ["rate_limited", "unavailable", "ok"]


def test_fallback_model(ask, llm, client, model, project):
    backup = client.post_(f"/providers/{model['provider']['id']}/models", {"model_name": "backup"})
    client.ok("PUT", "/settings/models", json={"fallback": backup["id"]})
    llm.on("ExecutionPlan", lambda r: plan(direct_answer="ok") if r.model == "backup" else (_ for _ in ()).throw(LlmRefused("no")))
    run, _, _ = ask("x", project["id"])
    assert run["status"] == "completed" and [c["is_fallback"] for c in run["calls"]] == [False, True]


def test_failed_task_blocks_dependents_keeps_others_and_retry_resumes(ask, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send a reminder by SMS.")
    llm.on("ExecutionPlan", plan(task("trace", "traceability"), task("check", "requirement_validation"), task("doc", "documentation", ["check"],
                                                                                                          document_type="requirements_report")))
    llm.on("TraceabilityOutput", TRACE).on("ValidationOutput", LlmRefused("The model declined this request."))
    llm.on("Consolidation", {**DONE, "answer": "All good!"})
    run, reply, _ = ask("Report", project["id"])
    t = by_key(run)
    assert (t["trace"]["status"], t["check"]["status"], t["doc"]["status"]) == ("succeeded", "failed", "skipped")
    assert run["status"] == "completed_with_issues"
    # The model claimed success; the platform still reports both problems.
    assert {f["task"] for f in reply["payload"]["failures"]} == {"check", "doc"}

    llm.on("ValidationOutput", FINDINGS)
    llm.on("DocumentationOutput", {"summary": "ok", "document": {"doc_type": "requirements_report", "title": "Report", "sections": [{"key": "summary", "markdown": "One."}]}})
    client.post_(f"/runs/{run['id']}/retry")
    work()
    again = client.get_(f"/runs/{run['id']}")
    assert again["status"] == "completed" and len(llm.calls("TraceabilityOutput")) == 1


def test_not_configured_is_explained(client, llm):
    started = client.post_("/messages", {"content": "Hello"})
    work()
    run = client.get_(f"/runs/{started['run_id']}")
    assert run["status"] == "failed" and run["error"]["code"] == "not_configured"


def test_auth_error_fails_run_without_retry_storm(ask, llm, project):
    llm.on("ExecutionPlan", LlmAuthError("The provider rejected the API key."))
    assert ask("x", project["id"])[0]["error"]["code"] == "authentication"
    assert len(llm.requests) == 1


def test_token_budget_stops_run(ask, llm, client, project):
    client.ok("PUT", "/settings/limits", json={"run_token_budget": 100})
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send a reminder by SMS.")
    llm.on("ExecutionPlan", plan(task("check", "requirement_validation")))
    run, _, _ = ask("x", project["id"])
    assert by_key(run)["check"]["error"]["code"] == "budget_exceeded" and len(llm.requests) == 1


def test_follow_up_round_is_bounded(ask, llm, client, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send a reminder by SMS.")
    llm.on("ExecutionPlan", plan(task("trace", "traceability"))).on("TraceabilityOutput", TRACE).on("ValidationOutput", FINDINGS)
    llm.on("Consolidation", {**DONE, "follow_up_tasks": [task("more", "requirement_validation", ["trace"])]})
    run, _, _ = ask("x", project["id"])
    assert [t["key"] for t in run["tasks"]] == ["trace", "r1_more"]
    assert run["round"] == 1 and len(llm.calls("Consolidation")) == 2


def test_cancel_discards_late_result(client, llm, model, project):
    add(client, project["id"], "requirement", title="Reminder", description="The system shall send a reminder by SMS.")
    entered, release = threading.Event(), threading.Event()

    def slow(_request):
        entered.set()
        release.wait(10)
        return {"summary": "late", "findings": [{"title": "Late finding", "kind": "missing"}]}

    llm.on("ExecutionPlan", plan(task("check", "requirement_validation"))).on("ValidationOutput", slow)
    started = client.post_("/messages", {"content": "x", "project_id": project["id"]})
    w = Worker()
    thread = threading.Thread(target=Engine(w.claim_run(), w.id).execute)
    thread.start()
    assert entered.wait(10)
    client.post_(f"/runs/{started['run_id']}/cancel")
    thread.join(10)
    release.set()
    time.sleep(0.5)
    run = client.get_(f"/runs/{started['run_id']}")
    assert run["status"] == "cancelled" and run["tasks"][0]["status"] == "cancelled"
    assert client.get_(f"/projects/{project['id']}/records/finding")["total"] == 0


def test_crashed_worker_is_recovered_without_repeating_finished_tasks(ask, client, llm, model, project):
    llm.on("ExecutionPlan", plan(task("reqs", "requirements_engineering"), task("check", "requirement_validation", ["reqs"])))
    llm.on("RequirementsOutput", REQ).on("ReviewOutput", APPROVE).on("ValidationOutput", FINDINGS).on("Consolidation", DONE)
    run, _, _ = ask("x", project["id"])
    with session_scope() as db:  # as if the worker died while 'check' was running
        r = db.get(AgentRun, run["id"])
        r.status, r.lease_until, r.worker_id, r.finished_at = "running", None, "dead-worker", None
        db.query(AgentTask).filter_by(run_id=run["id"], key="check").one().status = "running"
    work()
    again = client.get_(f"/runs/{run['id']}")
    assert again["status"] == "completed" and again["recoveries"] == 1
    assert len(llm.calls("RequirementsOutput")) == 1 and len(llm.calls("ValidationOutput")) == 2
    assert client.get_(f"/projects/{project['id']}/records/requirement")["total"] == 1


def test_context_is_consistent_across_conversation(ask, llm, project):
    llm.on("ExecutionPlan", plan(direct_answer="Noted: 14 clinics."))
    _, _, conversation = ask("The client has 14 clinics.", project["id"])
    ask("What did I just tell you?", conversation_id=conversation)
    prompt = llm.calls("ExecutionPlan")[-1].messages[0]["content"]
    assert "The client has 14 clinics." in prompt and "Clinic Booking" in prompt


def test_quick_question_never_creates_a_project(ask, llm, client):
    llm.on("ExecutionPlan", plan(task("a", "requirement_discovery"), new_project={"name": "Invented"}), plan(direct_answer="A BRD explains why."))
    run, reply, _ = ask("What is a BRD?", mode="quick")
    assert run["status"] == "completed" and run["project_id"] is None and client.get_("/projects") == []
