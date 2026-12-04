from conftest import add, approve


def test_versions_and_history(client, project):
    pid = project["id"]
    r = add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    assert r["code"] == "FR-001" and r["sources"][0]["source_type"] == "user"
    client.ok("PATCH", f"/projects/{pid}/records/requirement/{r['id']}", json={"values": {"priority": "must"}, "reason": "Client insisted", "expected_version": 1})
    d = client.get_(f"/projects/{pid}/records/requirement/{r['id']}")
    assert [v["version"] for v in d["versions"]] == [2, 1] and d["versions"][0]["reason"] == "Client insisted" and d["versions"][1]["snapshot"]["priority"] == "should"
    client.ok("PATCH", f"/projects/{pid}/records/requirement/{r['id']}", json={"values": {"title": "Other"}, "expected_version": 1}, expect=409)


def test_codes_follow_type(client, project):
    got = [add(client, project["id"], "requirement", title="Some need", description="x", req_type=t)["code"] for t in ("business", "security", "functional", "functional")]
    assert got == ["BR-001", "SEC-001", "FR-001", "FR-002"]


def test_status_cannot_jump_to_approved(client, project):
    r = add(client, project["id"], "requirement", title="Reminder", description="x")
    path = f"/projects/{project['id']}/records/requirement"
    client.ok("PATCH", f"{path}/{r['id']}", json={"status": "approved"}, expect=422)
    client.ok("POST", path, json={"values": {"title": "Sneaky"}, "status": "approved"}, expect=422)


def test_modification_of_approved_requirement(client, project):
    pid = project["id"]
    r = add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    approve(client, pid, r)
    p = client.ok("PATCH", f"/projects/{pid}/records/requirement/{r['id']}", json={"values": {"description": "The system shall send e-mail reminders."}, "reason": "Cost"})
    assert p["pending_approval_id"] and p["description"].endswith("SMS reminders.")
    client.ok("PATCH", f"/projects/{pid}/records/requirement/{r['id']}", json={"values": {"description": "Third"}}, expect=409)
    client.ok("POST", f"/projects/{pid}/approvals/{p['pending_approval_id']}/decide", json={"decision": "rejected"}, expect=422)  # needs a reason
    client.post_(f"/projects/{pid}/approvals/{p['pending_approval_id']}/decide", {"decision": "approved"})
    client.ok("POST", f"/projects/{pid}/approvals/{p['pending_approval_id']}/decide", json={"decision": "approved"}, expect=409)
    d = client.get_(f"/projects/{pid}/records/requirement/{r['id']}")
    assert d["description"].endswith("e-mail reminders.") and d["status"] == "approved"


def test_baseline_and_drift(client, project):
    pid = project["id"]
    a = add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    client.ok("POST", f"/projects/{pid}/approvals/baseline", json={"name": "v1"}, expect=422)
    approve(client, pid, a)
    add(client, pid, "requirement", title="Still draft", description="The system shall export visits.")
    b = client.post_(f"/projects/{pid}/approvals/baseline", {"name": "Release 1"})
    assert b["payload"]["codes"] == ["FR-001"] and b["payload"]["excluded_unapproved"] == ["FR-002"]
    client.post_(f"/projects/{pid}/approvals/{b['id']}/decide", {"decision": "approved"})
    p = client.ok("PATCH", f"/projects/{pid}/records/requirement/{a['id']}", json={"values": {"priority": "must"}})
    client.post_(f"/projects/{pid}/approvals/{p['pending_approval_id']}/decide", {"decision": "approved"})
    drift = client.get_(f"/projects/{pid}/baselines")["drift"]
    assert drift["changed"] == ["FR-001"] and drift["added"] == ["FR-002"]


def test_scope_change_leaves_visible_work(client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    cr = add(client, pid, "change_request", title="Use WhatsApp", affected_codes=["FR-001"])
    client.ok("PATCH", f"/projects/{pid}/records/change_request/{cr['id']}", json={"status": "approved"}, expect=422)
    approve(client, pid, cr)
    f = client.get_(f"/projects/{pid}/records/finding")["items"][0]
    assert f["target_codes"] == ["FR-001", "CR-001"]
    client.ok("PATCH", f"/projects/{pid}/records/change_request/{cr['id']}", json={"status": "implemented"})


def test_uat_acceptance_needs_client_evidence(client, project):
    pid = project["id"]
    s = add(client, pid, "uat_scenario", title="Book a visit", steps=["Book"], expected="Booked", business_role="Desk")
    a = client.post_(f"/projects/{pid}/approvals/uat")
    url = f"/projects/{pid}/approvals/{a['id']}/decide"
    client.ok("POST", url, json={"decision": "approved"}, expect=422)
    who = {"decision": "approved", "on_behalf_of": "Dana Reyes", "evidence": "E-mail of 2 Dec"}
    assert "not run" in client.ok("POST", url, json=who, expect=409)["error"]["details"]["gaps"][0]
    client.ok("PATCH", f"/projects/{pid}/records/uat_scenario/{s['id']}", json={"values": {"result": "pass"}})
    assert client.post_(url, who)["on_behalf_of"] == "Dana Reyes"


def test_link_rules_and_gaps(client, project):
    pid = project["id"]
    add(client, pid, "objective", title="Reduce no-shows")
    add(client, pid, "requirement", ["OBJ-001"], title="Reminder", description="The system shall send SMS reminders.", priority="must")
    add(client, pid, "user_story", title="Orphan story")
    client.ok("POST", f"/projects/{pid}/links", json={"upstream": "US-001", "downstream": "OBJ-001"}, expect=422)
    t = client.get_(f"/projects/{pid}/traceability")
    gaps = {(g["code"], g["gap"]) for g in t["gaps"]}
    assert {("US-001", "orphan_story"), ("FR-001", "no_story"), ("FR-001", "untested")} <= gaps and ("OBJ-001", "objective_unaddressed") not in gaps
    client.post_(f"/projects/{pid}/links", {"upstream": "FR-001", "downstream": "US-001"})
    row = client.get_(f"/projects/{pid}/traceability")["matrix"]["rows"][0]
    assert row["cells"]["objective"][0]["code"] == "OBJ-001" and row["cells"]["user_story"][0]["code"] == "US-001"


def test_requirement_loop_is_refused(client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Parent need", description="x")
    add(client, pid, "requirement", ["FR-001"], title="Child need", description="y")
    assert "loop" in client.ok("POST", f"/projects/{pid}/links", json={"upstream": "FR-002", "downstream": "FR-001"}, expect=422)["error"]["message"]


def test_archive_restore_and_search(client, project):
    pid = project["id"]
    r = add(client, pid, "requirement", title="100% uptime", description="x")
    add(client, pid, "requirement", title="Other need", description="y")
    path = f"/projects/{pid}/records/requirement"
    assert [i["code"] for i in client.get_(path, params={"q": "100%"})["items"]] == ["FR-001"]
    client.ok("DELETE", f"{path}/{r['id']}")
    assert client.get_(path)["total"] == 1 and client.get_(path, params={"archived": True})["total"] == 1
    client.post_(f"{path}/{r['id']}/restore")
    assert client.get_(path)["total"] == 2


def test_process_diagram_saves_model_and_drawing(client, project):
    pid = project["id"]
    r = add(client, pid, "business_process", title="Booking", model={"lanes": [], "nodes": [{"id": "s", "type": "start"}, {"id": "e", "type": "end"}], "flows": [{"source": "s", "target": "e"}]})
    got = client.get_(f"/projects/{pid}/processes/{r['id']}/bpmn")
    xml = got["xml"].replace('name=""', 'name="Begin"', 1)
    client.ok("PUT", f"/projects/{pid}/processes/{r['id']}/bpmn", json={"xml": xml, "expected_version": 1})
    assert client.get_(f"/projects/{pid}/processes/{r['id']}/bpmn")["xml"] == xml
    assert client.get_(f"/projects/{pid}/records/business_process/{r['id']}")["version"] == 2


def test_exports(client, project):
    pid = project["id"]
    d = add(client, pid, "deliverable", title="Status", doc_type="project_status_report", content_md="## A\n\n| x | y |\n|---|---|\n| 1 | 2 |")
    for fmt, magic in (("docx", b"PK"), ("xlsx", b"PK"), ("pdf", b"%PDF"), ("md", b"# Status")):
        assert client.get_(f"/projects/{pid}/deliverables/{d['id']}/export", params={"format": fmt}).content.startswith(magic)
    assert client.get_(f"/projects/{pid}/export/traceability").content[:2] == b"PK"
    assert client.get_(f"/projects/{pid}/export/records", params={"types": "requirement,user_story"}).content[:2] == b"PK"


def test_templates_and_agents_are_editable_without_code(client):
    t = next(x for x in client.get_("/templates")["items"] if x["doc_type"] == "brd")
    t["sections"] = t["sections"][:2]
    client.ok("PUT", "/templates/brd", json=t)
    assert next(x for x in client.get_("/templates")["items"] if x["doc_type"] == "brd")["customised"]
    client.ok("DELETE", "/templates/brd")
    client.ok("PATCH", "/agents/uat", json={"instructions": "Be brief.", "max_attempts": 1})
    assert next(a for a in client.get_("/agents") if a["key"] == "uat")["customised"]
    client.ok("PATCH", "/agents/uat", json={"write": ["requirement"]}, expect=422)  # cannot widen
    client.post_("/agents/uat/reset")


def test_project_delete(client, project):
    pid = project["id"]
    add(client, pid, "requirement", title="Reminder", description="x")
    client.ok("DELETE", f"/projects/{pid}", params={"confirm": "wrong"}, expect=422)
    client.ok("DELETE", f"/projects/{pid}", params={"confirm": "Clinic Booking"})
    client.ok("GET", f"/projects/{pid}", expect=404)


def test_dashboard_uses_real_numbers(client, project):
    pid = project["id"]
    r = add(client, pid, "requirement", title="Reminder", description="The system shall send SMS reminders.")
    client.post_(f"/projects/{pid}/approvals/submit", {"items": [{"type": "requirement", "id": r["id"]}]})
    p = client.get_("/dashboard")["projects"][0]
    assert p["requirements"] == 1 and p["requirements_awaiting"] == 1 and p["pending_approvals"] == 1 and "pending approval" in p["next_action"]["title"]
