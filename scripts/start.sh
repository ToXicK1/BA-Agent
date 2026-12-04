#!/usr/bin/env sh
# Runs the API, the agent worker and the built web app on http://localhost:8400
cd "$(dirname "$0")/../backend" && exec uv run python -m uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8400}"
