"""Real model checks. Costs tokens, so it runs only when asked:

    BIP_LIVE_TESTS=1 BIP_LIVE_KIND=anthropic BIP_LIVE_MODEL=<model id> BIP_LIVE_KEY=<key> pytest -m live
    (add BIP_LIVE_URL for an openai_compatible server)
"""

import os

import pytest
from conftest import add, work

pytestmark = [pytest.mark.live, pytest.mark.skipif(os.environ.get("BIP_LIVE_TESTS") != "1", reason="set BIP_LIVE_TESTS=1")]

NOTES = """Kickoff with Northside Clinics. Dana Reyes (sponsor): our no-show rate is 18 percent and we want it below 10 percent in six months.
Omar Haddad (operations): receptionists book by phone today. Patients must get a text message 24 hours before the visit.
Dana: the screens have to be user friendly. Omar: we are not sure yet whether patients should pay online."""


@pytest.fixture
def live(client):
    e = os.environ
    p = client.post_("/providers", {"name": "Live", "kind": e.get("BIP_LIVE_KIND", "anthropic"), "base_url": e.get("BIP_LIVE_URL", ""), "api_key": e.get("BIP_LIVE_KEY", "")})
    m = client.post_(f"/providers/{p['id']}/models", {"model_name": e["BIP_LIVE_MODEL"], "max_output_tokens": 16000})
    client.ok("PUT", "/settings/models", json={"default": m["id"]})

    def ask(content, project_id=None, **kw):
        started = client.post_("/messages", {"content": content, "project_id": project_id, **kw})
        work()
        return client.get_(f"/runs/{started['run_id']}")

    return ask


def test_extraction_is_sourced_and_does_not_invent(live, client, project):
    run = live(NOTES, project["id"], mode="meeting_analysis")
    assert run["status"].startswith("completed"), run["error"] or run["tasks"]
    P = f"/projects/{project['id']}/records"
    reqs = [client.get_(f"{P}/requirement/{r['id']}") for r in client.get_(f"{P}/requirement")["items"]]
    text = " ".join(r["description"].lower() for r in reqs)
    assert "24 hours" in text
    assert "pay" not in text, "the undecided payment topic must be a question, not a requirement"
    assert sum(any(s["quote_verified"] for s in r["sources"]) for r in reqs) >= 0.8 * len(reqs)
    assert any("pay" in q["title"].lower() for q in client.get_(f"{P}/open_question")["items"])


def test_stories_are_complete(live, client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Reminder", description="The system shall send the patient a text message 24 hours before the visit.", priority="must")
    run = live("Convert FR-001 into user stories with acceptance criteria.", pid)
    assert run["status"].startswith("completed"), run["tasks"]
    assert client.get_(f"/projects/{pid}/traceability")["coverage"]["requirements_with_stories"] == {"covered": 1, "total": 1}
    kinds = {c["kind"] for c in client.get_(f"/projects/{pid}/records/acceptance_criterion")["items"]}
    assert kinds - {"positive"}


def test_direct_question_needs_no_agents(live, client):
    run = live("In two sentences: what is the difference between a BRD and an FRD?")
    assert run["status"] == "completed" and run["tasks"] == [] and client.get_("/projects") == []
