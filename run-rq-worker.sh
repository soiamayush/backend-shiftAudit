#!/usr/bin/env bash
# RQ worker for local dev. On macOS, fork()+ObjC can crash the work horse unless this is set:
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

RQ_BIN="${ROOT}/.venv/bin/rq"
if [[ ! -x "$RQ_BIN" ]]; then
  echo "rq not found at $RQ_BIN" >&2
  echo "Create the venv and install deps: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

export OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES
# Browsers live under .playwright-browsers/ — run `.venv/bin/playwright install chromium` once.
export PLAYWRIGHT_BROWSERS_PATH="${ROOT}/.playwright-browsers"
export PYTHONPATH="${ROOT}/src"
exec "$RQ_BIN" worker analysis --path "${ROOT}/src" "$@"
