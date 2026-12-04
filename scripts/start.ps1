# Runs the API, the agent worker and the built web app on http://localhost:8400
param([int]$Port = 8400)
$root = Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root "backend")
try { uv run python -m uvicorn app.main:app --host 127.0.0.1 --port $Port } finally { Pop-Location }
