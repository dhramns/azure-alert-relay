#!/usr/bin/env bash
# Fire a sample alert at a running relay (local `func start` or deployed).
#   ./scripts/send-sample.sh                                   # local, metric alert
#   ./scripts/send-sample.sh https://<app>.azurewebsites.net/api/alerts?code=<key> log_resolved
set -euo pipefail
URL="${1:-http://localhost:7071/api/alerts}"
SAMPLE="${2:-metric_fired}"
curl -sS -X POST "$URL" -H 'Content-Type: application/json' \
  --data-binary @"$(dirname "$0")/../tests/samples/${SAMPLE}.json"
echo
