# BA Intelligence Platform

A standalone workspace for Business Analysts. You talk to a Lead BA Supervisor. It plans the work, delegates to eleven specialist agents, checks their results and stores them as structured, sourced, versioned project records. People approve; agents never do.

## Start on Windows

Needs [uv](https://docs.astral.sh/uv/) and Node.js 22 or newer.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\start.ps1
```

Open http://localhost:8400 and create the administrator account. On Linux or macOS use `scripts/setup.sh` and `scripts/start.sh`.

For several users or a server, use Docker with PostgreSQL: see [DEPLOYMENT.md](DEPLOYMENT.md).

## Connect an AI model

Settings, AI providers, Add provider.

| Service | Kind | Base URL |
|---|---|---|
| Anthropic | Anthropic | leave empty |
| OpenAI, OpenRouter, Groq, Gemini and similar | OpenAI compatible | the address in their documentation, ending in `/v1` or equivalent |
| Ollama on this computer | OpenAI compatible | `http://localhost:11434/v1` |

Choose **Check connection**, add a model from the list, then set it as the default under **Model choice**. You can give each type of work, or each agent, its own model.

Local models need a context of about 32,000 tokens (for Ollama set `OLLAMA_CONTEXT_LENGTH=32768`) and enough memory to answer within the agent's timeout. A 4B model on a small laptop is too slow and too weak for real work.

Without a model, requirements, quality rules, traceability, impact, approvals and exports still work.

## First project

1. Open **Lead BA** and describe the client in your own words.
2. Answer the next questions it shows, or upload documents and transcripts.
3. Review drafts in **Requirements**, submit them and decide under **Approvals**, then request a baseline.
4. Ask for stories, processes, tests, UAT scenarios and documents.
5. **Overview** always lists what to do next.

## Documentation

| File | Content |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | structure, decisions, technology, risks |
| [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) | what works, what does not, next steps |
| [AGENT_REGISTRY.md](AGENT_REGISTRY.md) | every agent, its permissions and limits |
| [AGENT_COMMUNICATION.md](AGENT_COMMUNICATION.md) | protocol, task states, review and recovery |
| [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) | entities and tables |
| [API_DOCUMENTATION.md](API_DOCUMENTATION.md) | authentication, errors, endpoints |
| [SECURITY.md](SECURITY.md) | controls and known limits |
| [TESTING_STRATEGY.md](TESTING_STRATEGY.md) | suites and how to run them |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Docker, HTTPS, backup and restore |
| [ROADMAP.md](ROADMAP.md) | planned work |

## Development

```powershell
uv run --project backend python -m pytest
```

Run `npm run dev` in `frontend` for a live UI on http://localhost:5273; it uses the API on port 8400. After changing models, routes or agents run `uv run --project backend python scripts/generate_docs.py`.

The process designer uses bpmn-js. Its license requires the bpmn.io logo to stay visible.
