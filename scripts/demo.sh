#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
  .venv/bin/pip install -r backend/requirements.txt
fi

if [[ ! -d frontend/node_modules ]]; then
  (cd frontend && npm install)
fi

if [[ ! -f frontend/dist/index.html ]]; then
  (cd frontend && npm run build)
fi

export KAFKA_BOOTSTRAP_SERVERS="${KAFKA_BOOTSTRAP_SERVERS:-127.0.0.1:9092}"
if ! PYTHONPATH=backend .venv/bin/python - <<'PY'
from app.kafka_bus import kafka_ready
from app.settings import Settings
raise SystemExit(0 if kafka_ready(Settings.from_env()) else 1)
PY
then
  echo "Kafka is not reachable at $KAFKA_BOOTSTRAP_SERVERS. Run ./scripts/start-kafka.sh first." >&2
  exit 1
fi

exec .venv/bin/python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port "${PORT:-8000}"
