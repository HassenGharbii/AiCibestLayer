#!/usr/bin/env bash
# Quick health check of the CDGX AI server on this Jetson. Read-only.
#   cd /opt/cdgx && ./check.sh
cd "$(dirname "$0")"
[ -f .env ] && set -a && . ./.env && set +a

ok=0; ko=0
pass() { echo "  [OK]   $*"; ok=$((ok + 1)); }
warn() { echo "  [FAIL] $*"; ko=$((ko + 1)); }

echo "Containers:"
for name in aicibestlayer_db tx2_service mqtt_bridge_service; do
  status="$(docker inspect -f '{{.State.Status}} (restarts: {{.RestartCount}})' "$name" 2>/dev/null)"
  case "$status" in
    running*) pass "$name $status" ;;
    *)        warn "$name ${status:-not found}" ;;
  esac
done

echo "tx2 (cameras / line crossing):"
if out="$(curl -fsS -m 5 http://localhost:8000/api/health)"; then pass "API :8000 $out"; else warn "API :8000 not answering"; fi
if docker exec tx2_service python3 -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)" 2>/dev/null; then
  pass "GPU visible in tx2"
else
  warn "GPU NOT visible in tx2 (detection would run on CPU, very slow)"
fi

echo "mqtt-service (MDR-6, alarms, history):"
if out="$(curl -fsS -m 10 http://localhost:8001/health)"; then pass "API :8001 $out"; else warn "API :8001 not answering"; fi
if curl -fsS -m 5 http://localhost:8001/state | grep -q '"train_state"'; then
  pass "train state received from the MDR-6"
else
  warn "no train state yet from the MDR-6 (broker ${MQTT_HOST:-?}:${MQTT_PORT:-?})"
fi

echo "Milestone:"
if [ -z "${MILESTONE_HOST:-}" ]; then
  warn "MILESTONE_HOST empty in .env: alarms are saved but not sent"
elif timeout 5 bash -c "</dev/tcp/$MILESTONE_HOST/${MILESTONE_PORT:-1234}" 2>/dev/null; then
  pass "TCP $MILESTONE_HOST:${MILESTONE_PORT:-1234} reachable"
else
  warn "TCP $MILESTONE_HOST:${MILESTONE_PORT:-1234} NOT reachable (network firewall?)"
fi

echo
echo "Result: $ok OK, $ko FAIL"
[ "$ko" -eq 0 ]
