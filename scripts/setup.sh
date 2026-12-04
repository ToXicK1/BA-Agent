#!/usr/bin/env sh
# First-time setup on Linux or macOS. Safe to run again: it never overwrites .env.
set -eu
cd "$(dirname "$0")/.."
(cd backend && uv sync)
if [ ! -f .env ]; then
  key=$(cd backend && uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())")
  password=$(cd backend && uv run python -c "import secrets; print(secrets.token_urlsafe(24))")
  umask 077
  sed -e "s|^BIP_ENCRYPTION_KEY=.*|BIP_ENCRYPTION_KEY=$key|" -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$password|" .env.example > .env
  echo "Created .env with new keys. Back it up: without BIP_ENCRYPTION_KEY, saved API keys cannot be read."
fi
(cd frontend && npm ci && npm run build)
echo "Ready. Start with scripts/start.sh and open http://localhost:8400"
