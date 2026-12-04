# Development status

Last updated: 2 December 2026

## Completed and tested

| Area | Evidence |
|---|---|
| Accounts, roles, API tokens, encryption, audit, rate limits | `tests/security` |
| Records, versions, sources, links, archive, search | `tests/integration` |
| Approvals, modification requests, baselines and drift, scope changes, UAT acceptance | `tests/integration`, browser |
| Provider layer: Anthropic SDK, OpenAI-compatible, profiles, per-agent models, fallback, budgets, usage, health check | `tests/integration`, over HTTP |
| Orchestration: planning, parallel and dependent tasks, conditions, review, revision, retry, cancel, crash recovery | `tests/orchestration` |
| Supervisor and eleven specialists with deterministic gates and checks | `tests/agent` |
| Document intelligence: PDF, DOCX, XLSX, CSV, TXT, Markdown, VTT, SRT, with locators | `tests/unit`, `tests/end_to_end` |
| Quality rules, traceability, change impact, coverage, readiness, next actions | `tests/agent`, `tests/integration` |
| Document templates and DOCX, PDF, XLSX, Markdown exports | `tests/unit`; a DOCX opened in Microsoft Word |
| BPMN generation, editing and download | `tests/unit`; browser (display only) |
| Workspace UI: all screens | component tests; browser walkthrough on desktop and mobile size |
| Docker stack; backup and restore for SQLite and PostgreSQL | rehearsed |

136 backend tests pass on SQLite and 135 on PostgreSQL 17 (the SQLite backup test does not apply there). Three live-model tests are skipped without a key. 5 component tests pass.

## Partially completed

- **Real model quality is not proven.** With a local 4B model on this PC, planning succeeded once and specialist work timed out: the computer had no free memory and produced about 1.6 tokens per second. No cloud key was available. Everything else ran with scripted answers. Run the live suite with your model before client work.
- **Web research.** Tavily, Brave, SearXNG and Anthropic search are implemented. The flow is tested with simulated results; none was called for real.
- **Editing a diagram in the browser.** Saving is tested through the API, not by dragging shapes.
- **PDF and XLSX.** Checked by reading them back, not by visual review of every template.

## Not implemented

- OCR for scanned documents and images.
- Streaming replies; the UI polls progress.
- Single sign-on, multi-factor sign-in, self-service password reset.
- Automatic sending of emails. Emails are drafts.
- Integrations with external platforms (out of scope).
- Automated browser tests and continuous integration.

## Known issues

- SQLite allows one writer at a time. Use PostgreSQL for a team.
- An agent cannot set a field back to its default value, such as priority from must to should, because structured output cannot tell that from "unchanged". Edit it by hand.
- In the Anthropic adapter, tokens of refused or cut-off answers are not counted.
- A failed or timed-out call counts no tokens, so budgets can be slightly exceeded.
- Long local model calls need a higher timeout in the agent's settings.
- Windows Application Control blocks some unsigned files on the development PC. See `docs/adr/0002-no-unsigned-native-extensions.md`.

## Blockers

None for local use. Agents need a model provider with a key, or a capable local model.

## Next steps

See [ROADMAP.md](ROADMAP.md).
