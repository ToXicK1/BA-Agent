"""Interactive screens must stay responsive on a large project. Limits are generous to avoid flaky failures."""

import time

from app.database.session import session_scope
from app.security.principal import Principal
from app.services import records


def test_large_project_stays_responsive(client, project):
    pid = project["id"]
    me = Principal("user", "u", "Loader", memberships={pid: "owner"})
    with session_scope() as db:
        for i in range(400):
            r = records.create(db, pid, "requirement", {"title": f"Need {i}", "description": f"The system shall process item kind {i * 7919} for department {i * 104729}."}, me)
            s = records.create(db, pid, "user_story", {"title": f"Story {i}"}, me)
            a = records.create(db, pid, "acceptance_criterion", {"title": f"Criterion {i}", "given": "a", "when": "b", "then": "c"}, me)
            records.link(db, pid, r, "requirement", s, "user_story", me)
            records.link(db, pid, s, "user_story", a, "acceptance_criterion", me)
    timings = {}
    for path in ("overview", "traceability", "quality", "records/requirement?limit=500"):
        started = time.perf_counter()
        client.get_(f"/projects/{pid}/{path}")
        timings[path] = round(time.perf_counter() - started, 2)
    print(timings)
    assert max(timings.values()) < 3, timings
