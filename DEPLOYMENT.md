# Deployment

## Local, one user

`scripts/setup` then `scripts/start`. SQLite, and the worker runs inside the API process. Data is in `data/`.

## Docker with PostgreSQL

1. Run `scripts/setup` once. It creates `.env` with the encryption key and database password.
2. Start:

```powershell
docker compose up -d --build
```

3. Open http://localhost:8400.

The stack is `db`, `api` and `worker`, with its own names, network and volumes. Only the API port is published, on 127.0.0.1. Change it with `BIP_PORT`. Containers run as a non-root user with a read-only file system. The API applies migrations at start.

For a model server on the same computer use `http://host.docker.internal:11434/v1` as the base URL. Ollama must listen on that interface.

SQLite data is not moved to PostgreSQL automatically.

## HTTPS

Put a reverse proxy with TLS in front of port 8400. Set `BIP_COOKIE_SECURE=true` and `BIP_ALLOWED_ORIGINS=https://your.domain`. Allow request bodies of 27 MB.

## More capacity

More workers: `docker compose up -d --scale worker=3`. Runs and documents are leased, so workers do not collide. With several API processes, add rate limiting at the proxy.

## Backup and restore

Local:

```powershell
uv run --project backend python scripts/backup.py create
```

```powershell
uv run --project backend python scripts/backup.py restore backups\<file>.zip
```

Docker (Git Bash or Linux): `scripts/backup-docker.sh create` and `scripts/backup-docker.sh restore backups/<folder>`.

Both cover the database and uploads. Store a copy of `.env` separately: without `BIP_ENCRYPTION_KEY`, saved provider keys must be entered again. Everything else stays readable. Schedule backups with your system's scheduler and rehearse a restore.

## Upgrade

Back up, update the code, run `scripts/setup` (local) or `docker compose up -d --build`. Migrations run at start.

## Checks

`GET /api/v1/health` tests the API and database. Worker problems show as runs that stay queued; see `docker compose logs worker`.
