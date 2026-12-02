#!/bin/sh
# One-time setup for a fresh n8n: create the owner account, import the Asama agent workflow and switch it on.
# Usage: N8N_URL=http://localhost:5678 sh n8n/setup.sh        (you can also just import asama-agents.json in the n8n UI)
set -e
N8N_URL="${N8N_URL:-http://localhost:5678}"
EMAIL="${N8N_EMAIL:-admin@asama.local}"; PASS="${N8N_PASSWORD:-Asama12345}"
DIR="$(cd "$(dirname "$0")" && pwd)"; JAR="$(mktemp)"

until curl -sf "$N8N_URL/healthz/readiness" >/dev/null; do echo "waiting for n8n..."; sleep 2; done
for i in 1 2 3 4 5 6 7 8 9 10; do          # n8n can report "ready" a moment before it accepts the first account
  curl -s -o /dev/null -X POST "$N8N_URL/rest/owner/setup" -H 'Content-Type: application/json' \
    -d "{\"email\":\"$EMAIL\",\"firstName\":\"Asama\",\"lastName\":\"Admin\",\"password\":\"$PASS\"}" || true
  curl -sf -c "$JAR" -X POST "$N8N_URL/rest/login" -H 'Content-Type: application/json' \
    -d "{\"emailOrLdapLoginId\":\"$EMAIL\",\"password\":\"$PASS\"}" >/dev/null && break
  sleep 2
done
CREATED=$(curl -sf -b "$JAR" -X POST "$N8N_URL/rest/workflows" -H 'Content-Type: application/json' --data-binary "@$DIR/asama-agents.json")
ID=$(echo "$CREATED" | grep -o '"id":"[^"]*"' | head -1 | cut -d'"' -f4)
VERSION=$(echo "$CREATED" | grep -o '"versionId":"[^"]*"' | head -1 | cut -d'"' -f4)
curl -sf -b "$JAR" -X POST "$N8N_URL/rest/workflows/$ID/activate" -H 'Content-Type: application/json' \
  -d "{\"versionId\":\"$VERSION\"}" >/dev/null
echo "Asama agent workflow is active: $N8N_URL/webhook/asama-agents   (n8n login: $EMAIL / $PASS)"
