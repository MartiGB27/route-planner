#!/usr/bin/env bash
# Small helper for the demo: calls the API with the admin account from .env.
#
#   scripts/demo.sh health
#   scripts/demo.sh run metar            # start an ETL run (admin)
#   scripts/demo.sh result metar         # latest run of that source
#   scripts/demo.sh briefing BCN MAD     # route briefing
#   scripts/demo.sh get /analytics/sigmets
#   export TOKEN=$(scripts/demo.sh token)  # log in once; later calls reuse it
#                                          # (useful when the database is down)
#
# API_URL defaults to http://localhost:8000. Needs curl and python3.
set -euo pipefail

cd "$(dirname "$0")/.."
API_URL="${API_URL:-http://localhost:8000}"

env_value() {  # read one variable from .env without executing the file
  grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//'
}

pretty() { python3 -m json.tool 2>/dev/null || cat; }

token() {
  if [ -n "${TOKEN:-}" ]; then echo "$TOKEN"; return; fi
  local email password
  email="${ADMIN_EMAIL:-$(env_value ADMIN_EMAIL)}"
  password="${ADMIN_PASSWORD:-$(env_value ADMIN_PASSWORD)}"
  email="${email:-admin@example.com}"            # docker-compose.yml defaults, when there is no .env
  password="${password:-admin-dev-password}"
  python3 - "$API_URL" "$email" "$password" <<'PY'
import json, sys, urllib.error, urllib.request
url, email, password = sys.argv[1:]
request = urllib.request.Request(
    f"{url}/auth/login",
    data=json.dumps({"email": email, "password": password}).encode(),
    headers={"Content-Type": "application/json"},
)
try:
    print(json.load(urllib.request.urlopen(request))["access_token"])
except urllib.error.HTTPError as error:  # e.g. 503 when the database is down
    print(f"login failed: HTTP {error.code}", file=sys.stderr)
    print(error.read().decode(), file=sys.stderr)
    sys.exit(1)
PY
}

call() {  # call METHOD PATH
  local bearer
  bearer="$(token)" || exit 1
  curl -sS -X "$1" "$API_URL$2" -H "Authorization: Bearer $bearer" \
       -w '\n' -D /dev/stderr 2> >(grep -iE '^(HTTP|x-request-id)' >&2) | pretty
}

case "${1:-}" in
  health)   curl -sS "$API_URL/health" -w '\n' -D /dev/stderr 2> >(grep -iE '^HTTP' >&2) | pretty ;;
  token)    token ;;
  run)      call POST "/etl/${2:?source}/run" ;;
  result)   call GET "/etl/${2:?source}/results" ;;
  history)  call GET "/etl/${2:?source}/history?limit=5" ;;
  briefing) call GET "/analytics/routes/${2:?origin}/${3:?destination}/briefing" ;;
  get)      call GET "${2:?path}" ;;
  *) sed -n '2,12p' "$0"; exit 1 ;;
esac
