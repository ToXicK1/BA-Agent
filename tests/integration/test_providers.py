"""Adapters over real HTTP against local stub servers, so request and error handling is exercised end to end."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from app.agents.config import defaults
from app.database.session import session_scope
from app.integrations.llm import gateway
from app.integrations.llm.base import (
    ChatRequest,
    LlmAuthError,
    LlmInvalidOutput,
    LlmRateLimited,
    LlmRefused,
    LlmTimeout,
    LlmTruncated,
    LlmUnavailable,
)
from app.integrations.llm.registry import build_adapter
from app.integrations.llm.schema import extract_json, parse_output
from app.memory.context import search_passages
from pydantic import BaseModel


@pytest.fixture
def server():
    state = {"requests": [], "replies": []}

    class Handler(BaseHTTPRequestHandler):
        def _do(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            state["requests"].append({"path": self.path, "headers": dict(self.headers), "body": json.loads(body) if body else None})
            status, payload, headers = state["replies"].pop(0) if len(state["replies"]) > 1 else state["replies"][0]
            raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            for k, v in {"content-type": "application/json", "content-length": str(len(raw)), **headers}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = _do

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{httpd.server_port}"
    yield state
    httpd.shutdown()


def chat_reply(content="{}", finish="stop", **message):
    return {"choices": [{"message": {"content": content, **message}, "finish_reason": finish}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}


REQ = ChatRequest("m1", "sys", [{"role": "user", "content": "hi"}], 100, 5, {"type": "object"})


def test_openai_compatible_request_and_usage(server):
    server["replies"] = [(200, chat_reply('{"a":1}'), {})]
    result = build_adapter("openai_compatible", server["url"] + "/v1", "sk-abc").chat(REQ)
    sent = server["requests"][0]
    assert (result.text, result.input_tokens, result.output_tokens) == ('{"a":1}', 7, 3)
    assert sent["path"] == "/v1/chat/completions" and sent["headers"]["Authorization"] == "Bearer sk-abc"
    assert sent["body"]["response_format"]["json_schema"]["strict"] is True


@pytest.mark.parametrize("reply,error", [
    ((401, {}, {}), LlmAuthError), ((429, {}, {"retry-after": "3"}), LlmRateLimited), ((503, {}, {}), LlmUnavailable), ((200, b"<html>", {}), LlmUnavailable),
    ((200, {"choices": []}, {}), LlmUnavailable), ((200, chat_reply(finish="length"), {}), LlmTruncated), ((200, chat_reply(refusal="no"), {}), LlmRefused)])
def test_openai_compatible_errors(server, reply, error):
    server["replies"] = [reply]
    with pytest.raises(error):
        build_adapter("openai_compatible", server["url"], "k").chat(REQ)


def test_unreachable_provider():
    with pytest.raises((LlmUnavailable, LlmTimeout)):
        build_adapter("openai_compatible", "http://127.0.0.1:9", "").chat(REQ)


def sse(*events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def anthropic_stream(stop="end_turn"):
    return sse(
        {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None, "stop_sequence": None,
                                              "usage": {"input_tokens": 11, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": '{"ok":true}'}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 9}}, {"type": "message_stop"})


def test_anthropic_streaming_structured_output(server):
    server["replies"] = [(200, anthropic_stream(), {"content-type": "text/event-stream"})]
    result = build_adapter("anthropic", server["url"], "sk-ant-test").chat(REQ)
    body = server["requests"][0]["body"]
    assert result.text == '{"ok":true}' and (result.input_tokens, result.output_tokens) == (11, 9)
    assert body["output_config"]["format"]["type"] == "json_schema" and "temperature" not in body and body["stream"] is True


def test_anthropic_refusal_and_errors(server):
    adapter = build_adapter("anthropic", server["url"], "sk-ant-test")
    server["replies"] = [(200, anthropic_stream("refusal"), {"content-type": "text/event-stream"})]
    with pytest.raises(LlmRefused):
        adapter.chat(REQ)
    server["replies"] = [(401, {"type": "error", "error": {"type": "authentication_error", "message": "bad"}}, {})]
    with pytest.raises(LlmAuthError):
        adapter.chat(REQ)


class Answer(BaseModel):
    n: int


def test_gateway_falls_back_to_prompted_json_when_schema_is_rejected(server, client):
    p = client.post_("/providers", {"name": "Stub", "kind": "openai_compatible", "base_url": server["url"]})
    m = client.post_(f"/providers/{p['id']}/models", {"model_name": "m1"})
    client.ok("PUT", "/settings/models", json={"default": m["id"]})
    server["replies"] = [(400, {"error": "response_format not supported"}, {}), (200, chat_reply('```json\n{"n": 4}\n```'), {})]
    out = gateway.complete(gateway.CallScope("uat"), defaults()["uat"], "sys", [{"role": "user", "content": "x"}], Answer)
    assert out.n == 4 and "response_format" not in server["requests"][1]["body"] and "JSON Schema" in server["requests"][1]["body"]["messages"][0]["content"]


def test_provider_check_lists_models(server, client):
    p = client.post_("/providers", {"name": "Stub", "kind": "openai_compatible", "base_url": server["url"]})
    server["replies"] = [(200, {"data": [{"id": "m1"}, {"id": "m2"}]}, {})]
    r = client.post_(f"/providers/{p['id']}/check")
    assert r["health"]["ok"] and [m["model_name"] for m in r["models"]] == ["m1", "m2"]
    server["replies"] = [(401, {}, {})]
    assert client.post_(f"/providers/{p['id']}/check")["health"]["ok"] is False


def test_json_extraction():
    assert extract_json('<think>{"x":0}</think> Sure! {"n": 1} bye') == {"n": 1}
    with pytest.raises(LlmInvalidOutput):
        extract_json("no json")
    with pytest.raises(LlmInvalidOutput, match="n"):
        parse_output('{"n": "many"}', Answer)


def test_semantic_retrieval_with_embeddings(client, llm, model, project):
    from conftest import work

    llm.embeddings = lambda t: [1.0, 0.0] if any(w in t.lower() for w in ("cancel", "no-show")) else [0.0, 1.0]
    client.ok("POST", f"/projects/{project['id']}/source-documents", files={"file": ("a.txt", b"Patients often cancel late.\n\nInvoices go to the ledger.")})
    work()
    assert search_passages(project["id"], "no-show") == []  # words alone do not match
    e = client.post_(f"/providers/{model['provider']['id']}/models", {"model_name": "emb", "purpose": "embedding"})
    client.ok("PUT", "/settings/models", json={"embedding": e["id"]})
    assert "cancel late" in search_passages(project["id"], "no-show")[0]["text"]
    with session_scope() as db:
        from app.models import DocumentChunk

        assert all(c.embedding for c in db.query(DocumentChunk))
