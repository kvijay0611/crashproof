#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ ! -x .venv/bin/pytest ]]; then
  python3 -m venv .venv
  .venv/bin/pip install -r backend/requirements.txt
fi

export KAFKA_BOOTSTRAP_SERVERS="${KAFKA_BOOTSTRAP_SERVERS:-127.0.0.1:9092}"
if ! .venv/bin/python -c 'import socket; s=socket.create_connection(("127.0.0.1", 9092), 1); s.close()'; then
  echo "Kafka is not reachable on 127.0.0.1:9092. Run ./scripts/start-kafka.sh first." >&2
  exit 1
fi

cd backend
exec "$ROOT/.venv/bin/pytest" "$@"
