import json
import os
import shutil
import sys
from collections import defaultdict
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

os.environ["BIP_ENVIRONMENT"] = "test"
os.environ["BIP_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["BIP_EMBEDDED_WORKER"] = "false"

from app.core.config import get_settings  # noqa: E402
from app.database import session as dbsession  # noqa: E402
from app.database.migrate import upgrade  # noqa: E402
from app.integrations.llm.base import ChatResult  # noqa: E402
from app.integrations.llm.registry import ADAPTERS  # noqa: E402
from app.security.ratelimit import limiter  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PG_URL = os.environ.get("BIP_TEST_DATABASE_URL", "")


class Script:
    """Deterministic model. Answers are looked up by output schema name; unexpected calls fail loudly."""

    def __init__(self):
        self.answers = defaultdict(list)
        self.requests = []
        self.embeddings = None

    def on(self, schema, *answers):
        """Each answer is a dict, an exception, or a function of the request. The last one repeats."""
        self.answers[schema] = list(answers)
        return self

    def calls(self, schema):
        return [r for r in self.requests if r.schema_name == schema]

    def chat(self, request):
        self.requests.append(request)
        queue = self.answers.get(request.schema_name)
        if not queue:
            raise AssertionError(f"Unexpected model call: {request.schema_name}")
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(answer) and not isinstance(answer, Exception):
            answer = answer(request)
        if isinstance(answer, Exception):
            raise answer
        return ChatResult(answer if isinstance(answer, str) else json.dumps(answer), 100, 50)

    def list_models(self):
        return [{"model_name": "scripted-1", "label": "Scripted", "context_tokens": None, "max_output_tokens": None}]

    def embed(self, model, texts, timeout):
        return [self.embeddings(t) for t in texts]

    def web_search(self, model, query, timeout):
        raise AssertionError("not scripted")


@pytest.fixture(scope="session")
def template_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("db") / "template.db"
    dbsession.configure(f"sqlite:///{path.as_posix()}")
    upgrade()
    dbsession.get_engine().dispose()
    return path


@pytest.fixture(autouse=True)
def database(request, tmp_path, monkeypatch):
    monkeypatch.setenv("BIP_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    limiter.reset()
    if PG_URL:
        engine = dbsession.configure(PG_URL)
        with engine.begin() as c:
            c.exec_driver_sql("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        upgrade()
    else:
        path = tmp_path / "test.db"
        shutil.copy(request.getfixturevalue("template_db"), path)
        dbsession.configure(f"sqlite:///{path.as_posix()}")
    yield
    dbsession.get_engine().dispose()


@pytest.fixture
def llm():
    script = Script()
    ADAPTERS["scripted"] = lambda base_url, key: script
    yield script
    ADAPTERS.pop("scripted")


class Client(TestClient):
    """Browser-like client: cookie session plus the CSRF header, and errors that show the body."""

    def ok(self, method, path, expect=None, **kw):
        r = self.request(method, "/api/v1" + path, **kw)
        assert (r.status_code == expect) if expect else r.status_code < 300, f"{method} {path} -> {r.status_code} {r.text[:800]}"
        return r.json() if r.content and "json" in r.headers.get("content-type", "") else r

    def get_(self, path, **kw):
        return self.ok("GET", path, **kw)

    def post_(self, path, body=None, **kw):
        return self.ok("POST", path, json=body if body is not None else {}, **kw)


def new_client():
    from app.main import create_app

    return Client(create_app(), headers={"x-bip-request": "1"})


PASSWORD = "correct horse battery"


@pytest.fixture
def client():
    c = new_client()
    c.post_("/auth/setup", {"email": "lead@example.com", "name": "Lead Analyst", "password": PASSWORD})
    return c


@pytest.fixture
def project(client):
    return client.post_("/projects", {"name": "Clinic Booking", "client": "Northside Clinics", "industry": "Healthcare"})


@pytest.fixture
def other_user(client):
    client.post_("/users", {"email": "other@example.com", "name": "Other Person", "password": PASSWORD})
    c = new_client()
    c.post_("/auth/login", {"email": "other@example.com", "password": PASSWORD})
    return c


@pytest.fixture
def model(client, llm):
    """A scripted provider chosen as the default model."""
    p = client.post_("/providers", {"name": "Scripted", "kind": "scripted", "api_key": "sk-test-secret-value"})
    m = client.post_(f"/providers/{p['id']}/models", {"model_name": "scripted-1"})
    client.ok("PUT", "/settings/models", json={"default": m["id"]})
    return {"provider": p, "model": m}


def work():
    """Runs everything queued, synchronously."""
    from app.orchestration.engine import Engine
    from app.workers.worker import Worker

    w = Worker()
    while w.process_document():
        pass
    while run_id := w.claim_run():
        Engine(run_id, w.id).execute()


@pytest.fixture
def ask(client, llm, model):
    def send(content, project_id=None, **kw):
        started = client.post_("/messages", {"content": content, "project_id": project_id, **kw}, expect=202)
        work()
        run = client.get_(f"/runs/{started['run_id']}")
        conversation = client.get_(f"/conversations/{started['conversation_id']}")
        return run, conversation["messages"][-1], started["conversation_id"]

    return send


def add(client, project_id, type_key, derives_from=(), **values):
    return client.post_(f"/projects/{project_id}/records/{type_key}", {"values": values, "derives_from": list(derives_from)})


def approve(client, project_id, *recs):
    rows = client.post_(f"/projects/{project_id}/approvals/submit", {"items": [{"type": r["type"], "id": r["id"]} for r in recs]})
    for a in rows:
        client.post_(f"/projects/{project_id}/approvals/{a['id']}/decide", {"decision": "approved"})


DONE = {"answer": "Done.", "assessments": [], "contradictions": [], "questions": [], "next_actions": [], "follow_up_tasks": []}


def plan(*tasks, **kw):
    return {"understanding": "Understood.", "direct_answer": "", "tasks": list(tasks), **kw}


def task(key, agent, depends_on=(), **kw):
    return {"key": key, "agent": agent, "objective": f"Do the {key} work properly", "depends_on": list(depends_on), **kw}
