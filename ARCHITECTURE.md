# Architecture

BA Intelligence Platform is a standalone product: a Lead BA Supervisor and eleven specialist agents working over a structured project repository. It shares no code, database or runtime with any other system.

## Shape

A **modular monolith plus a worker process**. One Python package (`backend/app`) is started two ways: as the HTTP API and as the agent worker. They communicate only through the database, so no message broker is needed.

```
 Browser (React)
    |  HTTPS, cookie session + CSRF header  (or Bearer token for API clients)
    v
 FastAPI  ----------------------------------+
    | validates, authorises, audits         |
    v                                       v
 PostgreSQL / SQLite  <---- lease ----  Worker
  records, versions, links,              | document ingestion
  approvals, runs, tasks,                | run engine
  LLM calls, audit log                   v
                                   Orchestration engine
                                    plan -> graph -> execute -> review -> commit -> consolidate
                                         |
                           agents --> LLM gateway --> Anthropic | any OpenAI-compatible API | local
                                  \-> research toolkit --> search provider, guarded page fetch
```

## Modules

| Package | Responsibility | May depend on |
|---|---|---|
| `core` | configuration, errors, text utilities | nothing |
| `database`, `models` | engine, types, tables | core |
| `security` | passwords, sessions, encryption, RBAC, rate limits, untrusted-content handling, SSRF guard | models |
| `integrations/llm` | provider adapters, gateway, usage and budgets | models, security |
| `integrations/research` | search backends, page fetch | security |
| `services` | BA domain logic with no LLM: records, versions, traceability, quality lint, impact, readiness, BPMN, documents, exports, approvals | models, security |
| `memory` | project context selection and retrieval | services |
| `agents` | output contracts, specialist behaviour, deterministic checks, commit of drafts | services, memory, integrations |
| `orchestration` | plan validation, execution graph, engine | agents |
| `workers` | job leasing, crash recovery | orchestration, services |
| `api` | HTTP only | services, orchestration (enqueue) |

## Key decisions

1. **Relational records are the source of truth.** Requirements and every other BA item are typed rows with versions, sources and links. The text index only supports retrieval.
2. **Agents propose; the platform commits.** Agents return typed drafts. A committer checks agent write permissions, resolves references, verifies quotes against the source text, and stores drafts. Agents never receive a database handle.
3. **Humans approve.** Approval functions require an interactive human principal. Agent principals and API tokens are rejected in the service layer, not only in the UI. An agent change to an approved record becomes a modification request.
4. **Deterministic before generative.** Traceability gaps, impact, coverage, ambiguity lint, duplicate detection, readiness gates and next actions are computed in code. LLMs add judgement on top and cannot overrule the computed facts.
5. **The execution graph is data.** The supervisor's plan is validated (known and enabled agents, acyclic, bounded), stored as tasks, and executed by the engine. A crash resumes from completed tasks.
6. **Bounded everything.** Tasks per run, parallelism, attempts, revisions, follow-up rounds, wall-clock and tokens all have limits, editable in Settings.
7. **No hardcoded models.** Providers and models are rows. Agents reference a model or a profile (reasoning, conversational, economy, structured, research) that settings map to a model.
8. **Agent configuration is data.** YAML files seed agents; edits are stored in the database and can be reset.

Records of individual decisions are in `docs/adr/`.

## Technology

| Choice | Why | Alternative rejected |
|---|---|---|
| Python 3.12+, FastAPI, Pydantic 2 | one typed schema language for API, agent contracts and structured output | Node backend: weaker document tooling |
| SQLAlchemy 2, Alembic | one model for PostgreSQL and SQLite, real migrations | raw SQL |
| PostgreSQL in Docker, SQLite for local | zero-setup local run, concurrent server deployment | PostgreSQL only: blocks a first run on a laptop |
| Database-leased jobs | durable and resumable with no extra service | Celery and Redis: more infrastructure for one workload |
| Own engine, not an agent framework | explicit graph, review and governance rules are the product | LangGraph, CrewAI: hide the parts that need control |
| BM25 plus optional embeddings, computed per project | project corpora are small; no vector extension to operate | pgvector now: revisit above about 50k chunks per project |
| React, TypeScript, Vite, TanStack Query | typed, mature | server-rendered pages: weak for a BPMN editor |
| bpmn-js | a real BPMN 2.0 editor | drawing our own |

## Run lifecycle

`queued -> planning -> running -> consolidating -> completed | completed_with_issues | failed | cancelled`

1. The user's message creates a run.
2. A playbook (document, meeting, discovery, full analysis) or the Supervisor LLM produces a plan. The plan is validated; one repair attempt is allowed.
3. Ready tasks run in parallel. Dependents receive upstream output and committed record codes.
4. Each output passes schema validation, deterministic checks, then independent review when the agent requires it. Rejected work is revised a bounded number of times.
5. Drafts are committed in one transaction with task completion.
6. The Supervisor assesses results against the objective, may add one bounded follow-up round, and writes the reply. Failures are listed by the platform, so the model cannot hide them.

## Milestones

| # | Deliverable | Evidence required |
|---|---|---|
| M1 | Foundation: schema, auth, RBAC, LLM layer, registry | unit, integration, security tests |
| M2 | Engine, supervisor, all specialists | scripted multi-agent tests |
| M3 | Project intelligence: documents, sources, versions, approvals | end-to-end API test |
| M4 | Advanced: BPMN, research, traceability, impact, QA, UAT | agent and service tests |
| M5 | Workspace UI | build, component tests, browser walkthrough |
| M6 | Docker, backup and restore, docs | container run, restore rehearsal |

## Technical risks

| Risk | Mitigation |
|---|---|
| Model invents facts | quote verification, citation ids, mandatory human approval, readiness gate before documents |
| Prompt injection in uploads or web pages | untrusted content is delimited, flagged, and has no path to tools or approvals; output is schema- and permission-checked |
| Weak or local models fail large schemas | per-agent models, repair attempts, native or prompted JSON, clear failure |
| Runaway cost | per-run and per-project token budgets, bounded loops |
| Long runs interrupted | leased jobs, heartbeats, resume from completed tasks |
| SQLite write contention | short transactions, none held across LLM calls; PostgreSQL for teams |
| Parser attacks in uploads | size, type and expansion limits, no external XML entities, parsing in the worker |
