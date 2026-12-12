#!/usr/bin/env bash
# Run every check for giftdraw: Python tests, TypeScript build + tests, a live
# server smoke test over HTTP, and the browser e2e flow when Playwright exists.
#   scripts/check_all.sh            (from the project directory)
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
PORT="${SMOKE_PORT:-8799}"

echo "== python tests"
"$PY" -m pytest -q -p no:cacheprovider

echo "== web build + tests"
(cd web && { [ -d node_modules ] || npm install --no-audit --no-fund --silent; } && npm test --silent | grep -E '^# (tests|pass|fail)')

echo "== live server smoke test"
tmp="$(mktemp -d)"
GIFTDRAW_DB="$tmp/smoke.db" "$PY" -m uvicorn giftdraw.api:create_app --factory --port "$PORT" --log-level warning &
server=$!
trap 'kill $server 2>/dev/null; rm -rf "$tmp"' EXIT
for _ in $(seq 50); do curl -fs "http://127.0.0.1:$PORT/api/health" >/dev/null && break; sleep 0.1; done
PORT="$PORT" "$PY" - <<'PYEOF'
import json, os, urllib.request

base = f"http://127.0.0.1:{os.environ['PORT']}"

def call(method, path, body=None, headers=None):
    req = urllib.request.Request(base + path, method=method, headers={"Content-Type": "application/json", **(headers or {})},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req) as r:
        return r.status, json.loads(r.read() or b"null"), r.headers

status, health, _ = call("GET", "/api/health")
assert status == 200 and health["status"] == "ok", health
_, ex, _ = call("POST", "/api/exchanges", {"name": "Smoke", "mode": "cycle"})
org = {"X-Organizer-Token": ex["organizer_token"]}
tokens = {n: call("POST", f"/api/join/{ex['join_code']}", {"name": n, "household": h})[1]["token"]
          for n, h in [("Ann", "a"), ("Bo", "a"), ("Cy", ""), ("Di", ""), ("Ed", "")]}
_, drawn, _ = call("POST", f"/api/exchanges/{ex['exchange_id']}/draw", headers=org)
pairs = {n: call("GET", "/api/me", headers={"X-Participant-Token": t})[1]["recipient"]["name"] for n, t in tokens.items()}
assert sorted(pairs) == sorted(pairs.values()) and all(g != r for g, r in pairs.items()), pairs
assert pairs["Ann"] != "Bo" and pairs["Bo"] != "Ann", pairs
with urllib.request.urlopen(base + "/") as page:
    html = page.read().decode()
    assert "<title>giftdraw</title>" in html and "default-src 'self'" in page.headers["Content-Security-Policy"]
print(f"smoke ok: 5 people drawn ({drawn['method']}), households respected, UI served")
PYEOF

if node -e "require('playwright')" 2>/dev/null; then
  echo "== browser e2e"
  (cd web && node e2e/flow.cjs | tail -1)
else
  echo "== browser e2e skipped (Playwright not installed)"
fi
echo "all checks passed"
