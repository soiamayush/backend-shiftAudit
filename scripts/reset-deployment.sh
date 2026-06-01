#!/usr/bin/env bash
# Full reset of the backend Docker stack on EC2. Destructive — wipes DB/Chroma volumes.
#
# Usage (on the server):
#   cd /opt/shiftaudit/backend
#   bash scripts/reset-deployment.sh --confirm
#
set -euo pipefail

if [[ "${1:-}" != "--confirm" ]]; then
  echo "This stops all backend containers and deletes Docker volumes (Postgres + Chroma data)."
  echo "Re-run with: bash scripts/reset-deployment.sh --confirm"
  exit 1
fi

DEPLOY_DIR="${DEPLOY_DIR:-/opt/shiftaudit/backend}"
cd "$DEPLOY_DIR"

if [[ -f docker-compose.prod.yml ]]; then
  COMPOSE="-f docker-compose.prod.yml"
else
  COMPOSE=""
fi

echo "=== Stopping stack and removing volumes ==="
docker compose $COMPOSE down -v --remove-orphans

echo "=== Removing leftover image exports ==="
find /opt/shiftaudit -maxdepth 4 -type f \( -name '*.tar' -o -name '*.tar.gz' \) -delete 2>/dev/null || true

echo "=== Pruning unused Docker data ==="
docker system prune -af 2>/dev/null || true
docker builder prune -af 2>/dev/null || true
docker volume prune -f 2>/dev/null || true

echo "=== Pulling fresh images and starting ==="
docker compose $COMPOSE pull
docker compose $COMPOSE up -d --remove-orphans

echo "=== Done ==="
docker compose $COMPOSE ps
df -h / | tail -1
