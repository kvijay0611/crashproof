#!/usr/bin/env bash
# Start a local single-node Apache Kafka broker (KRaft) on 127.0.0.1:9092.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
KAFKA_HOME="${KAFKA_HOME:-$HOME/kafka}"
DATA_DIR="${KAFKA_DATA_DIR:-$ROOT/backend/data/kafka}"
LOG_DIR="${KAFKA_LOG_DIR:-$ROOT/backend/data/kafka-logs}"
PORT="${KAFKA_PORT:-9092}"

if [[ ! -x "$KAFKA_HOME/bin/kafka-server-start.sh" ]]; then
  echo "Kafka is not installed at $KAFKA_HOME. Set KAFKA_HOME to an Apache Kafka directory." >&2
  exit 1
fi

if command -v nc >/dev/null 2>&1 && nc -z 127.0.0.1 "$PORT" >/dev/null 2>&1; then
  echo "Kafka already listening on $PORT"
  exit 0
fi

mkdir -p "$DATA_DIR" "$LOG_DIR"
CONFIG="$DATA_DIR/server.properties"
cat > "$CONFIG" <<EOF
process.roles=broker,controller
node.id=1
controller.quorum.voters=1@127.0.0.1:9093
listeners=PLAINTEXT://127.0.0.1:${PORT},CONTROLLER://127.0.0.1:9093
advertised.listeners=PLAINTEXT://127.0.0.1:${PORT}
controller.listener.names=CONTROLLER
listener.security.protocol.map=CONTROLLER:PLAINTEXT,PLAINTEXT:PLAINTEXT
inter.broker.listener.name=PLAINTEXT
log.dirs=${LOG_DIR}
num.partitions=2
offsets.topic.replication.factor=1
transaction.state.log.replication.factor=1
transaction.state.log.min.isr=1
group.initial.rebalance.delay.ms=0
auto.create.topics.enable=false
EOF

if [[ ! -f "$LOG_DIR/meta.properties" ]]; then
  CLUSTER_ID="$("$KAFKA_HOME/bin/kafka-storage.sh" random-uuid)"
  "$KAFKA_HOME/bin/kafka-storage.sh" format -t "$CLUSTER_ID" -c "$CONFIG" >/dev/null
fi

nohup "$KAFKA_HOME/bin/kafka-server-start.sh" "$CONFIG" > "$DATA_DIR/kafka.out" 2>&1 &
echo $! > "$DATA_DIR/kafka.pid"

for _ in $(seq 1 40); do
  if "$KAFKA_HOME/bin/kafka-broker-api-versions.sh" --bootstrap-server "127.0.0.1:${PORT}" >/dev/null 2>&1; then
    echo "Kafka ready on 127.0.0.1:${PORT}"
    exit 0
  fi
  sleep 0.5
done

echo "Kafka failed to start. See $DATA_DIR/kafka.out" >&2
exit 1
