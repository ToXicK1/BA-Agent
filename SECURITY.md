# Security

## Controls

| Area | Control |
|---|---|
| Sign-in | Argon2 passwords of at least 12 characters; random session tokens stored only as hashes; HttpOnly, SameSite=Strict cookies; expiry; password change ends other sessions |
| Cross-site requests | strict cookies plus a required custom header; CORS allow-list |
| Authorisation | administrator or member; per project viewer, editor, approver, owner; checked in the API and again in approval services |
| Isolation | every record query is scoped by project; other projects return 404; agent context and document search read one project only |
| Approvals | need a signed-in person with the approver or owner role; agents and API tokens are refused in the service layer |
| Agent boundaries | no database handle, no tools that act; write permissions per record type; approved records cannot be edited |
| Prompt injection | untrusted text is delimited, its closing tags neutralised, hidden characters removed, suspicious passages flagged; instructions in it have no path to an approval, a tool or another project |
| Output | strict schema, reference checks, quote verification; Markdown shown without HTML or remote images |
| Uploads | type checked by content; 25 MB; macro files refused; archive expansion limit; no external XML entities; random stored names; parsed in the worker |
| Web research | public addresses on ports 80 and 443 only; connects to the checked address; redirects checked; client, project and stakeholder names removed from queries |
| Secrets | provider keys encrypted with `BIP_ENCRYPTION_KEY`, never returned; redacted in logs; `.env` ignored by Git |
| Audit | append-only table enforced by database triggers; people, agents and tokens identified |
| Limits | request size, sign-in, message and upload rates; run time, tokens and parallel work |
| Exports | spreadsheet formulas in text are neutralised |
| Headers | content security policy, no framing, no content sniffing, no caching of API data |

## Data that leaves the platform

Requests to a model provider contain the project records, passages and messages relevant to the task. Choose a provider your client agreement allows, or a local model. Search providers receive generic queries only.

## Known limits

- Anyone with the server's files and `.env` can read everything. The database and uploads are not encrypted at rest by the application; use disk encryption.
- A database administrator could remove the audit triggers.
- No multi-factor sign-in or single sign-on, and no self-service password reset. An administrator can set a new password through `PATCH /users/{id}`.
- Rate limits are per API process.
- Uploads are not scanned for viruses. Files are read as text and never executed or served back.
- A compromised model can still write misleading drafts within its permissions. That is why drafts need human review.
- A project owner may approve items they created. Use separate approvers if your process requires it.

## Operations

Set `BIP_ENVIRONMENT=production`, serve over HTTPS and set `BIP_COOKIE_SECURE=true`. Behind your own proxy that overwrites `X-Forwarded-For`, set `BIP_TRUST_PROXY_HEADERS=true`. To stop providers on private networks, set `BIP_ALLOW_PRIVATE_LLM_HOSTS=false`. Keep a copy of `BIP_ENCRYPTION_KEY` apart from the backups.
