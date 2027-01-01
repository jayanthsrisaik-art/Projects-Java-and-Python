"""Server side of the sync protocol, independent of storage.

One request does push and pull:

    {"client": "c1", "since": <cursor>, "ops": [...]}
 -> {"server_time": ms, "cursor": n, "more": bool,
     "accepted": [ids], "rejected": [{"id", "reason", "retry"}], "ops": [...]}

* Pushing is idempotent: an op id already stored with the same body is
  accepted again (a retry after a lost response); the same id with a different
  body is rejected as `id_conflict`.
* Ops stamped more than `max_ahead_ms` ahead of the server clock are rejected
  with `clock_ahead, retry=true`. The client corrects its clock offset from
  `server_time` and re-stamps its *pending* ops (no one else has seen them, so
  this cannot cause divergence). This stops one phone with a wrong clock from
  dragging every replica's timestamps into the future.
* Pull returns every stored op with seq > since (including the caller's own),
  at most `page` at a time.
"""
from __future__ import annotations

from typing import Protocol

from .merge import OpError, canonical, parse_hlc, validate_op, NODE_RE

DEFAULT_MAX_AHEAD_MS = 60_000
DEFAULT_PAGE = 1000
MAX_PUSH = 500


class Backend(Protocol):
    def get_op(self, list_id: str, op_id: str) -> dict | None: ...
    def insert_op(self, list_id: str, op: dict) -> None: ...
    def ops_since(self, list_id: str, since: int, limit: int) -> list[tuple[int, dict]]: ...
    def cursor(self, list_id: str) -> int: ...


class BadRequest(ValueError):
    pass


def handle_sync(
    backend: Backend,
    list_id: str,
    req: dict,
    now_ms: int,
    max_ahead_ms: float = DEFAULT_MAX_AHEAD_MS,
    page: int = DEFAULT_PAGE,
    validate=validate_op,
) -> dict:
    if not isinstance(req, dict):
        raise BadRequest("body must be an object")
    client = req.get("client")
    if not isinstance(client, str) or not NODE_RE.match(client):
        raise BadRequest("bad client id")
    since = req.get("since", 0)
    if isinstance(since, bool) or not isinstance(since, int) or since < 0:
        raise BadRequest("since must be a non-negative integer")
    ops = req.get("ops", [])
    if not isinstance(ops, list) or len(ops) > MAX_PUSH:
        raise BadRequest(f"ops must be a list of at most {MAX_PUSH}")
    accepted: list[str] = []
    rejected: list[dict] = []
    for raw in ops:
        raw_id = raw.get("id") if isinstance(raw, dict) else None
        try:
            op = validate(raw)
        except OpError as e:
            rejected.append({"id": raw_id, "reason": f"invalid: {e}", "retry": False})
            continue
        if op["id"].split(":")[0] != client:
            rejected.append({"id": op["id"], "reason": "op belongs to another client", "retry": False})
            continue
        existing = backend.get_op(list_id, op["id"])
        if existing is not None:
            if canonical(existing) == canonical(op):
                accepted.append(op["id"])
            else:
                rejected.append({"id": op["id"], "reason": "id_conflict", "retry": False})
            continue
        if parse_hlc(op["hlc"])[0] > now_ms + max_ahead_ms:
            rejected.append({"id": op["id"], "reason": "clock_ahead", "retry": True})
            continue
        backend.insert_op(list_id, op)
        accepted.append(op["id"])
    rows = backend.ops_since(list_id, since, page + 1)
    more = len(rows) > page
    rows = rows[:page]
    cursor = rows[-1][0] if rows else max(since, 0)
    return {
        "server_time": now_ms,
        "cursor": cursor,
        "more": more,
        "accepted": accepted,
        "rejected": rejected,
        "ops": [op for _, op in rows],
    }


class MemoryBackend:
    """In-memory backend used by the simulator and tests."""

    def __init__(self) -> None:
        self.log: dict[str, list[dict]] = {}
        self.index: dict[tuple[str, str], dict] = {}

    def get_op(self, list_id, op_id):
        return self.index.get((list_id, op_id))

    def insert_op(self, list_id, op):
        self.log.setdefault(list_id, []).append(op)
        self.index[(list_id, op["id"])] = op

    def ops_since(self, list_id, since, limit):
        log = self.log.get(list_id, [])
        return [(i + 1, op) for i, op in enumerate(log[since : since + limit], start=since)]

    def cursor(self, list_id):
        return len(self.log.get(list_id, []))

    def all_ops(self, list_id):
        return list(self.log.get(list_id, []))
