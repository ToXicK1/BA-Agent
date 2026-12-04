# Testing strategy

A passing HTTP status is never the evidence. Tests assert what was stored, what was refused, what reached the model and what the user is told.

| Suite | Covers |
|---|---|
| `tests/unit` | quality rules, BPMN, Markdown, DOCX, PDF, XLSX, extraction, chunking |
| `tests/integration` | records, versions, governance, templates, exports, backup; provider adapters over real HTTP against stub servers; semantic retrieval |
| `tests/agent` | each specialist: facts in the prompt, rejected output, permissions, storage; BA quality on labelled examples |
| `tests/orchestration` | agent selection, parallel and sequential work, conditions, review loops, retries, fallback, budgets, cancellation, crash recovery |
| `tests/security` | authentication on every route, isolation, roles, tokens, prompt injection, malicious files, SSRF, secrets, audit |
| `tests/end_to_end` | one engagement from first message to UAT acceptance |
| `tests/performance` | response time with 1,200 records |
| `tests/live` | a real model; skipped unless requested |
| `frontend/src/test` | sign-in, untrusted text, assistant failures, UAT evidence, generated forms |

The scripted model in `tests/conftest.py` exists only in tests. It fails on any call a test did not expect. The product contains no mock provider.

```powershell
uv run --project backend python -m pytest
```

PostgreSQL (the database is wiped for each test, so use an empty one):

```powershell
$env:BIP_TEST_DATABASE_URL = "postgresql+psycopg://postgres:test@127.0.0.1:5442/bip"; uv run --project backend python -m pytest
```

Frontend, in `frontend`:

```powershell
npm test
```

Real model (costs tokens):

```powershell
$env:BIP_LIVE_TESTS="1"; $env:BIP_LIVE_KIND="anthropic"; $env:BIP_LIVE_MODEL="<model id>"; $env:BIP_LIVE_KEY="<key>"; uv run --project backend python -m pytest -m live
```

Not automated: browser end-to-end tests, accessibility audit, load with many concurrent users.
