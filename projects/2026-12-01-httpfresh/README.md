# httpfresh – an RFC 9111 private HTTP cache you can reason about

## Problem

Service clients call the same slow or rate-limited APIs again and again. The
usual fix is a dictionary with a TTL bolted onto the HTTP client. That throws
away what the server already said about caching:

- It ignores `Cache-Control`, `ETag` and `Last-Modified`. Either it re-downloads
  full bodies the server would have confirmed with a cheap `304`, or it serves
  data the server marked `no-cache` / `must-revalidate`.
- It computes age from its own clock and ignores the `Age` header and network
  delay. A response that already sat 50 s in a CDN gets another full `max-age`.
- It keys only on the URL and ignores `Vary`, so a French user can be served
  the English page.
- It never forgets after a `PUT`/`POST`/`DELETE`, so a client reads its own
  stale write.
- It has no policy for outages: it either fails hard or serves anything, when
  `stale-if-error` / `stale-while-revalidate` say exactly how stale is acceptable.

**httpfresh** is a small *private* (single-client) HTTP cache that follows
RFC 9111 (HTTP Caching) plus the RFC 5861 stale extensions. It reports every
decision with an RFC 9211 `Cache-Status` header and a typed `Outcome`. The
decision logic is a pure function of request, stored response and an
injectable clock, so every rule can be replayed and tested step by step.

## Architecture

```
            httpx.Client
                 │  transport=CacheTransport()
                 ▼
 ┌──────────── httpx_transport.py ────────────┐   converts httpx <-> core types,
 │ raw (still gzip'd) body, hop-by-hop strip  │   network errors -> OriginUnavailable
 └───────────────────┬────────────────────────┘
                     ▼
 ┌──────────────── cache.py: Cache.handle(request, forward) ─────────────────┐
 │ unsafe method ─► forward ─► 2xx/3xx? invalidate URI + same-origin Location │
 │ GET/HEAD ─► select variant (Vary) ─► age / lifetime (policy.py)            │
 │    fresh & allowed by request ───────────────────────────────► HIT         │
 │    stale, client max-stale ok ──────────────────────────────► STALE        │
 │    stale within stale-while-revalidate ─► serve + refresh ──► SWR         │
 │    otherwise conditional GET (If-None-Match / If-Modified-Since)          │
 │        304 + matching ETag ─► merge headers (§3.2) ─────────► REVALIDATED  │
 │        full response ─► store if storable ──────────────────► REFRESHED    │
 │        5xx / unreachable ─► stale-if-error? ────────────────► STALE_IF_ERROR│
 │        unreachable + must-revalidate/no-cache ───────────────► 504         │
 │ client's own If-None-Match / If-Modified-Since answered locally (304)     │
 └───────────────────┬───────────────────────────────────────────────────────┘
                     ▼
     store.py: MemoryStore (LRU) | SQLiteStore (persistent)
     primary key = normalised URL, one row per Vary variant
```

| Module | Role |
|---|---|
| `headers.py` | case-insensitive multi-map, quote-aware list splitting, `Cache-Control` parser (conflicting duplicates are flagged invalid), HTTP-date (all 3 formats), entity tags with weak/strong comparison |
| `policy.py` | pure RFC 9111 maths: storability (§3), freshness lifetime (§4.2.1, heuristic §4.2.2), age (§4.2.3), plus `explain()` |
| `cache.py` | the decision engine, the 304 merge, invalidation, client conditional evaluation, background refresh, `Cache-Status` |
| `store.py` | `MemoryStore` (LRU over URLs, capped variants) and `SQLiteStore` (survives restarts) |
| `httpx_transport.py` | `CacheTransport`, a drop-in `httpx` transport |
| `replay.py` | deterministic scenario replayer: fake clock plus a scripted origin that fails on unexpected or unused origin calls |
| `cli.py` | `replay`, `explain`, `get` |

## Setup

```bash
cd projects/2026-12-01-httpfresh
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest            # 54 tests
```

The core needs only the Python ≥3.10 standard library. `httpx` is needed only
for the transport, the `get` command and the tests.

## Usage

### As an httpx transport

```python
import httpx
from httpfresh import Cache, SQLiteStore
from httpfresh.httpx_transport import CacheTransport

cache = Cache(store=SQLiteStore("api-cache.db"))       # or default in-memory LRU
client = httpx.Client(transport=CacheTransport(cache=cache))

r = client.get("https://example.org/data.json")
r.extensions["httpfresh"].status      # CacheStatus.MISS / HIT / REVALIDATED / ...
r.headers["cache-status"]             # 'httpfresh; hit; ttl=42'
```

### As a library around any HTTP stack

```python
from httpfresh import Cache, Request, Response, OriginUnavailable

def forward(req: Request) -> Response:      # your HTTP call; raise OriginUnavailable on network failure
    ...

outcome = Cache().handle(Request("GET", "https://api.test/x"), forward)
```

### CLI

```bash
# Replay the sample scenarios (fake clock, scripted origin)
python -m httpfresh replay samples/scenarios/*.json
python -m httpfresh replay --json samples/scenarios/04-stale-extensions.json

# Why is (or isn't) this response cacheable, and for how long?
python -m httpfresh explain -H "Cache-Control: max-age=60" -H 'ETag: "x"' --received-ago 90

# Fetch a real URL twice through a persistent cache
python -m httpfresh get http://127.0.0.1:8000/file.txt --db cache.db --repeat 2
```

## Sample inputs and expected outputs

`samples/scenarios/*.json` are the inputs. `samples/expected/*.txt` hold the
exact replay output, and `tests/test_scenarios.py` checks the two match. Each
scenario covers one area:

| Scenario | What it demonstrates |
|---|---|
| `01-max-age-etag` | miss → hit → `If-None-Match` 304 that carries a new `max-age` → refresh to v2 → URL normalisation hit |
| `02-heuristic-freshness` | 10 % of (Date − Last-Modified) heuristic, `If-Modified-Since`, non-storable 201, `Expires: 0` |
| `03-vary` | per-`Accept-Language` variants, missing header as its own variant, `Vary: *` |
| `04-stale-extensions` | stale-while-revalidate, then stale-if-error on 503 and on an unreachable origin, then expiry of that allowance |
| `05-revalidation-rules` | `no-cache`, a 304 whose ETag does not match (unconditional re-fetch), `must-revalidate` beats `stale-if-error` and `max-stale`, offline error |
| `06-invalidation` | PUT/POST invalidate the URI and same-origin `Location`; cross-origin `Content-Location` and failed DELETE do not |
| `07-request-directives` | request `max-age`, `min-fresh`, `max-stale`, `only-if-cached`, `Pragma: no-cache`, a local 304 for the client's weak ETag, HEAD from a stored GET |
| `08-age-calculation` | upstream `Age`, response delay, origin clock skew |

Excerpt (`samples/expected/01-max-age-etag.txt`):

```
step  3  t=+30s  GET http://api.test/products/1 -> 200 HIT  age=30  origin=-  body='widget v1'
          Cache-Status: httpfresh; hit; ttl=30
step  5  t=+75s  GET http://api.test/products/1 -> 200 REVALIDATED  age=0  origin=304 [If-None-Match: "v1"]  body='widget v1'
          Cache-Status: httpfresh; fwd=stale; fwd-status=304; stored; ttl=120
```

## Tests (54)

- `test_headers.py`: list splitting inside quotes, duplicate/oversized/negative
  delta-seconds, all three HTTP-date formats, ETag weak/strong comparison, URL
  normalisation, hop-by-hop removal including fields named in `Connection`.
- `test_policy.py`: storability matrix, `s-maxage` ignored (private cache),
  max-age over Expires, Expires measured against `Date` and not the local clock,
  heuristic fraction and cap, and the RFC 9111 §4.2.3 age formula with delay,
  `Age` and skew.
- `test_cache.py`: no-store (response and request), body size limit,
  validators stripped on a miss so a full response can be stored, local
  `If-Modified-Since`, the 304 merge keeps `Content-Length` and the body,
  upstream `Cache-Status` not stored, manual and threaded background refresh
  (deduplicated per URL), SQLite persistence across instances, variant cap,
  LRU eviction, most-recent variant selection.
- `test_scenarios.py`: golden replay of all 8 scenarios, headline decisions
  asserted independently of the golden files, and replayer strictness.
- `test_httpx_transport.py`: hits through `httpx.Client`, gzip bodies stored
  raw and decoded once, POST body forwarded and the URL invalidated,
  `ConnectError` turned into stale-if-error or re-raised, and an end-to-end
  revalidation against a real local `http.server`.
- `test_cli.py`: `explain` and `replay` output and exit codes.

## Design decisions

- **The forward function is the only I/O.** `Cache.handle` never touches the
  network or the wall clock. The clock is injected and the origin is a
  callable, so the replayer can check every RFC rule step by step with exact
  ages.
- **Strict replayer.** A scenario fails if the cache calls the origin when no
  response was scripted, or leaves a scripted response unused. The golden files
  therefore also record *how many* origin calls each step made, so an extra
  round-trip shows up as a test failure.
- **Private-cache semantics only.** `s-maxage`, `proxy-revalidate` and the
  `Authorization` rule are for shared caches and are ignored. `private`
  responses are stored.
- **Validators are stripped on a miss.** If a client sends `If-None-Match`
  and the cache has nothing stored, forwarding it would return an unstorable
  304. httpfresh fetches the full response, stores it, and answers the
  client's condition itself (RFC 9111 §4.3.2).
- **A 304 must match.** A 304 whose strong or weak ETag differs from the
  stored one is not applied. The cache re-fetches without conditions
  (`05-revalidation-rules`, step 3).
- **Explicit failure policy.** An unreachable origin with no stale allowance
  re-raises the transport error and does not quietly serve stale data.
  `must-revalidate` or `no-cache` turns that case into a 504, as §5.2.2.2
  requires. `must-revalidate` also overrides `stale-if-error` and the client's
  `max-stale`.
- **Bodies are stored raw.** The httpx adapter stores content-encoded bytes,
  so `Content-Length` stays truthful and httpx decodes cached and live
  responses the same way.
- **Background refresh is pluggable:** `thread` (default, one in-flight
  refresh per URL), `inline` (deterministic, used by the replayer) or `manual`
  (`run_pending()`, for callers that own their own scheduler).

## Limitations

- Sync only. There is no `httpx.AsyncBaseTransport` adapter, although the
  core would support one.
- Responses are read fully into memory before they are stored. This does not
  suit large downloads; `max_body_bytes` (10 MiB by default) skips storing them.
- No range requests (206) or partial-content assembly. Responses to methods
  other than GET are never stored. HEAD is answered from a fresh stored GET,
  otherwise it is forwarded.
- `no-cache="field"` and `private="field"` qualified forms are treated as the
  unqualified directive, which is stricter than required. `immutable` is
  ignored.
- Vary matching only normalises whitespace and list separators. It does not
  parse content negotiation, so `gzip, br` and `br, gzip` count as different
  variants.
- With origin clock skew (`08-age-calculation`) a response can be stale on
  arrival, as the RFC requires. The cache does not try to correct the origin's
  clock.
- Eviction is LRU by URL in memory. `SQLiteStore` caps variants per URL but
  has no total size limit.
- An unreachable origin with no applicable stale directive gives an error.
  RFC 9111 §4.2.4 would allow serving stale while disconnected; httpfresh
  deliberately does not.
