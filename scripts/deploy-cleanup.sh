#!/usr/bin/env bash
# Free disk on the EC2 / self-hosted runner after deploy.
# Safe for scheduled use: does NOT prune Docker volumes (Postgres/Chroma data kept).
set -euo pipefail

echo "=== Disk before cleanup ==="
df -h / | tail -1

remove_stale_archives() {
  local dir="$1"
  [[ -d "$dir" ]] || return 0
  find "$dir" -maxdepth 4 -type f \( -name '*.tar' -o -name '*.tar.gz' -o -name '*.tgz' \) \
    -print -delete 2>/dev/null || true
}

echo "=== Removing stale .tar exports ==="
remove_stale_archives /opt/shiftaudit
remove_stale_archives /opt/shiftaudit/backend
remove_stale_archives /opt/shiftaudit/frontend
remove_stale_archives /tmp

RUNNER_ROOT="${RUNNER_ROOT:-${HOME}/actions-runner}"
if [[ -d "${RUNNER_ROOT}/_work" ]]; then
  find "${RUNNER_ROOT}/_work" -type f \( -name '*.tar' -o -name '*.tar.gz' \) -size +50M -mtime +0 \
    -print -delete 2>/dev/null || true
fi

echo "=== Docker cleanup (images/build cache; volumes untouched) ==="
docker container prune -f 2>/dev/null || true
docker image prune -af 2>/dev/null || true
docker builder prune -af --keep-storage 1gb 2>/dev/null || true

echo "=== Disk after cleanup ==="
df -h / | tail -1
docker system df 2>/dev/null || true
