#!/usr/bin/env sh
# Usage: scripts/backup-docker.sh create | restore backups/<folder>
# The encryption key in .env is not included. Keep a separate copy of it.
set -eu
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."
case "${1:-}" in
  create)
    out="backups/docker-$(date -u +%Y%m%d-%H%M%S)"; mkdir -p "$out"
    docker compose exec -T db pg_dump -U bip -Fc bip > "$out/db.dump"
    docker compose exec -T api tar -C /data -cf - . > "$out/data.tar"
    test -s "$out/db.dump"; echo "Created $out" ;;
  restore)
    in="${2:?give the backup folder}"; test -s "$in/db.dump"; test -s "$in/data.tar"
    if [ "${3:-}" != "--yes" ]; then printf 'This replaces the current data. Type yes: '; read -r answer; [ "$answer" = yes ] || exit 1; fi
    docker compose stop worker
    docker compose stop api
    docker compose exec -T db pg_restore -U bip -d bip --clean --if-exists --single-transaction < "$in/db.dump"
    docker compose run --rm -T --no-deps --entrypoint sh api -c 'rm -rf /data/* && tar -C /data -xf -' < "$in/data.tar"
    docker compose up -d; echo "Restored." ;;
  *) echo "Usage: $0 create | restore <folder> [--yes]"; exit 2 ;;
esac
