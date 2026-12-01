"""The cache engine: RFC 9111 private-cache semantics around a forward function.

``Cache.handle(request, forward)`` decides whether a request can be answered
from storage, needs validation with the origin, or must be passed through,
and returns an :class:`Outcome` describing exactly what happened. ``forward``
is any callable ``Request -> Response`` that talks to the origin and raises
:class:`OriginUnavailable` when it cannot.
"""
from __future__ import annotations

import enum
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import policy
from .headers import (
    Headers,
    parse_etag,
    parse_etag_list,
    parse_http_date,
    weak_match,
)
from .models import OriginUnavailable, Request, Response, normalize_url, same_origin
from .store import MemoryStore, Store, StoredResponse, vary_values_for

Forward = Callable[[Request], Response]

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
ERROR_STATUSES = frozenset({500, 502, 503, 504})  # RFC 5861 §4
CONDITIONAL_HEADERS = ("if-none-match", "if-modified-since", "if-match", "if-unmodified-since", "if-range")
# Fields a 304 answer carries (RFC 9110 §15.4.5).
NOT_MODIFIED_FIELDS = ("cache-control", "content-location", "date", "etag", "expires", "vary", "last-modified")


class CacheStatus(str, enum.Enum):
    HIT = "HIT"  # fresh stored response, origin not contacted
    MISS = "MISS"  # nothing usable stored; forwarded
    REVALIDATED = "REVALIDATED"  # conditional request answered 304; stored response reused
    REFRESHED = "REFRESHED"  # validation answered with a full response
    STALE = "STALE"  # stale response served because the client allowed it (max-stale)
    STALE_WHILE_REVALIDATE = "STALE_WHILE_REVALIDATE"
    STALE_IF_ERROR = "STALE_IF_ERROR"
    ONLY_IF_CACHED = "ONLY_IF_CACHED"  # 504 for only-if-cached with nothing usable
    GATEWAY_TIMEOUT = "GATEWAY_TIMEOUT"  # must-revalidate response, origin unreachable
    BYPASS = "BYPASS"  # method not cached (unsafe methods may invalidate)


@dataclass
class Outcome:
    status: CacheStatus
    response: Response
    forwarded: bool = False
    stored: bool = False
    origin_status: int | None = None
    validators_sent: dict[str, str] = field(default_factory=dict)
    invalidated: list[str] = field(default_factory=list)
    detail: str = ""
    ttl: float | None = None  # freshness remaining when served from storage


class Cache:
    """A private HTTP cache.

    Parameters
    ----------
    store: storage back-end (default: in-memory LRU).
    clock: returns "now" in POSIX seconds; injectable for deterministic tests.
    background: how stale-while-revalidate refreshes run: ``"thread"`` (a
        daemon thread per key), ``"inline"`` (before the stale response is
        returned - deterministic, used by the scenario replayer) or
        ``"manual"`` (queued until :meth:`run_pending`).
    cache_status_header: add an RFC 9211 ``Cache-Status`` member to responses.
    """

    def __init__(
        self,
        store: Store | None = None,
        clock: Callable[[], float] = time.time,
        name: str = "httpfresh",
        background: str = "thread",
        max_body_bytes: int = 10 * 1024 * 1024,
        heuristic_fraction: float = policy.DEFAULT_HEURISTIC_FRACTION,
        heuristic_cap: float = policy.DEFAULT_HEURISTIC_CAP,
        cache_status_header: bool = True,
    ):
        if background not in {"thread", "inline", "manual"}:
            raise ValueError("background must be 'thread', 'inline' or 'manual'")
        self.store: Store = store if store is not None else MemoryStore()
        self.clock = clock
        self.name = name
        self.background = background
        self.max_body_bytes = max_body_bytes
        self.heuristic_fraction = heuristic_fraction
        self.heuristic_cap = heuristic_cap
        self.cache_status_header = cache_status_header
        self._pending: list[tuple[Request, Forward]] = []
        self._inflight: set[str] = set()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ API
    def handle(self, request: Request, forward: Forward) -> Outcome:
        if request.method not in ("GET", "HEAD"):
            outcome = self._pass_through(request, forward)
        else:
            outcome = self._handle_cacheable(request, forward)
        if self.cache_status_header:
            outcome.response.headers.add("Cache-Status", self._cache_status_value(outcome))
        return outcome

    def run_pending(self) -> int:
        """Run queued stale-while-revalidate refreshes (``background="manual"``)."""
        with self._lock:
            jobs, self._pending = self._pending, []
        for req, fwd in jobs:
            self._background_refresh(req, fwd)
        return len(jobs)

    def invalidate(self, url: str) -> int:
        return self.store.delete(normalize_url(url))

    # ------------------------------------------------------------ internals
    def _pass_through(self, request: Request, forward: Forward) -> Outcome:
        response = forward(request)
        invalidated: list[str] = []
        if request.method not in SAFE_METHODS and 200 <= response.status < 400:
            # RFC 9111 §4.4: invalidate the target URI and same-origin
            # Location / Content-Location targets.
            targets = [request.url]
            for name in ("location", "content-location"):
                value = response.headers.get(name)
                if value:
                    from urllib.parse import urljoin

                    absolute = urljoin(request.url, value.strip())
                    if same_origin(absolute, request.url):
                        targets.append(absolute)
            for target in targets:
                key = normalize_url(target)
                if self.store.delete(key):
                    invalidated.append(key)
        return Outcome(
            CacheStatus.BYPASS,
            response,
            forwarded=True,
            origin_status=response.status,
            invalidated=invalidated,
            detail="method",
        )

    def _select(self, request: Request) -> tuple[StoredResponse | None, bool]:
        """Return (most recent matching variant, whether the URL had any variants)."""
        variants = self.store.variants(normalize_url(request.url))
        matching = [v for v in variants if v.matches(request.headers)]
        if not matching:
            return None, bool(variants)

        def recency(entry: StoredResponse) -> tuple[float, float]:
            date = parse_http_date(entry.headers.get("date"))
            return (date if date is not None else entry.response_time, entry.response_time)

        return max(matching, key=recency), True

    def _handle_cacheable(self, request: Request, forward: Forward) -> Outcome:
        qcc = policy.request_cache_control(request.headers)
        stored, had_variants = self._select(request)
        if stored is None:
            if qcc.has("only-if-cached"):
                return Outcome(CacheStatus.ONLY_IF_CACHED, self._gateway_timeout(), detail="only-if-cached")
            return self._miss(request, forward, "vary-miss" if had_variants else "uri-miss")

        now = self.clock()
        age = policy.current_age(stored.headers, stored.request_time, stored.response_time, now)
        lifetime = policy.freshness_lifetime(
            stored.status, stored.headers, stored.response_time, self.heuristic_fraction, self.heuristic_cap
        ).lifetime
        ttl = lifetime - age
        rcc = policy.response_cache_control(stored.headers)

        must_validate = None
        if rcc.has("no-cache"):
            must_validate = "no-cache"
        elif qcc.has("no-cache"):
            must_validate = "request"
        req_max_age = qcc.seconds("max-age")
        req_min_fresh = qcc.seconds("min-fresh")
        request_rejects = (req_max_age is not None and age > req_max_age) or (
            req_min_fresh is not None and ttl < req_min_fresh
        )

        if must_validate is None and not request_rejects:
            if ttl > 0:
                return self._serve(request, stored, CacheStatus.HIT, now)
            if qcc.has("max-stale") and not rcc.has("must-revalidate"):
                allowance = qcc.seconds("max-stale")
                if qcc.directives.get("max-stale") is None or (allowance is not None and -ttl <= allowance):
                    return self._serve(request, stored, CacheStatus.STALE, now, detail="max-stale")
            swr = rcc.seconds("stale-while-revalidate")
            if swr is not None and -ttl <= swr and not rcc.has("must-revalidate") and request.method == "GET":
                outcome = self._serve(request, stored, CacheStatus.STALE_WHILE_REVALIDATE, now)
                self._schedule_refresh(request, forward)
                return outcome

        if qcc.has("only-if-cached"):
            return Outcome(CacheStatus.ONLY_IF_CACHED, self._gateway_timeout(), detail="only-if-cached")
        if request.method == "HEAD":
            # Validating a GET entry with HEAD would not refresh the body; just forward.
            response = forward(request)
            return Outcome(CacheStatus.MISS, response, forwarded=True, origin_status=response.status, detail="head")
        return self._validate(request, forward, stored, ttl, must_validate or ("request" if request_rejects else "stale"))

    def _miss(self, request: Request, forward: Forward, detail: str) -> Outcome:
        # Strip the client's own validators so a full, storable response comes
        # back; the client's conditional is then answered locally.
        upstream = self._without_conditionals(request) if request.method == "GET" else request
        request_time = self.clock()
        response = forward(upstream)
        response_time = self.clock()
        stored = False
        entry = None
        if request.method == "GET":
            entry = self._maybe_store(request, response, request_time, response_time)
            stored = entry is not None
        outcome = Outcome(
            CacheStatus.MISS, response, forwarded=True, stored=stored, origin_status=response.status, detail=detail
        )
        if entry is not None:
            outcome.response = self._answer_client_conditional(request, entry, response)
        return outcome

    def _validate(
        self, request: Request, forward: Forward, stored: StoredResponse, ttl: float, reason: str
    ) -> Outcome:
        conditional = self._without_conditionals(request)
        validators: dict[str, str] = {}
        etag = stored.headers.get("etag")
        if etag and parse_etag(etag):
            validators["If-None-Match"] = etag.strip()
        last_modified = stored.headers.get("last-modified")
        if last_modified and parse_http_date(last_modified) is not None:
            validators["If-Modified-Since"] = last_modified.strip()
        for name, value in validators.items():
            conditional.headers.set(name, value)

        request_time = self.clock()
        try:
            response = forward(conditional)
        except OriginUnavailable:
            return self._on_origin_failure(request, stored, ttl, None, reason, validators)
        response_time = self.clock()

        if response.status == 304 and validators:
            new_etag = parse_etag(response.headers.get("etag"))
            old_etag = parse_etag(etag)
            if new_etag is not None and old_etag is not None and not weak_match(new_etag, old_etag):
                # The 304 refers to a representation we do not hold.
                outcome = self._miss(request, forward, "etag-mismatch")
                outcome.status = CacheStatus.REFRESHED
                outcome.validators_sent = validators
                return outcome
            updated = self._merge_304(stored, response, request_time, response_time)
            self.store.put(normalize_url(request.url), updated)
            outcome = self._serve(request, updated, CacheStatus.REVALIDATED, self.clock(), detail=reason)
            outcome.forwarded, outcome.stored, outcome.origin_status = True, True, 304
            outcome.validators_sent = validators
            return outcome

        if response.status in ERROR_STATUSES:
            failure = self._on_origin_failure(request, stored, ttl, response, reason, validators)
            if failure is not None:
                return failure

        entry = self._maybe_store(request, response, request_time, response_time)
        outcome = Outcome(
            CacheStatus.REFRESHED,
            response,
            forwarded=True,
            stored=entry is not None,
            origin_status=response.status,
            validators_sent=validators,
            detail=reason,
        )
        if entry is not None:
            outcome.response = self._answer_client_conditional(request, entry, response)
        return outcome

    def _on_origin_failure(
        self,
        request: Request,
        stored: StoredResponse,
        ttl: float,
        error_response: Response | None,
        reason: str,
        validators: dict[str, str],
    ) -> Outcome | None:
        """Origin unreachable (error_response None) or answered 5xx."""
        rcc = policy.response_cache_control(stored.headers)
        qcc = policy.request_cache_control(request.headers)
        staleness = max(0.0, -ttl)
        allowed = [v for v in (rcc.seconds("stale-if-error"), qcc.seconds("stale-if-error")) if v is not None]
        if allowed and staleness <= max(allowed) and not rcc.has("must-revalidate"):
            outcome = self._serve(request, stored, CacheStatus.STALE_IF_ERROR, self.clock(), detail="stale-if-error")
            outcome.forwarded = True
            outcome.origin_status = error_response.status if error_response else None
            outcome.validators_sent = validators
            return outcome
        if error_response is not None:
            return None  # caller forwards the origin's error as-is
        if rcc.has("must-revalidate") or rcc.has("no-cache"):
            # RFC 9111 §5.2.2.2: must generate an error rather than reuse.
            return Outcome(
                CacheStatus.GATEWAY_TIMEOUT,
                self._gateway_timeout(),
                forwarded=True,
                validators_sent=validators,
                detail="must-revalidate",
            )
        raise OriginUnavailable(f"origin unavailable for {request.url}")

    def _schedule_refresh(self, request: Request, forward: Forward) -> None:
        job = (Request(request.method, request.url, request.headers.copy(), request.body), forward)
        if self.background == "inline":
            self._background_refresh(*job)
        elif self.background == "manual":
            with self._lock:
                self._pending.append(job)
        else:
            key = normalize_url(request.url)
            with self._lock:
                if key in self._inflight:
                    return
                self._inflight.add(key)

            def run() -> None:
                try:
                    self._background_refresh(*job)
                finally:
                    with self._lock:
                        self._inflight.discard(key)

            threading.Thread(target=run, name=f"httpfresh-swr:{key}", daemon=True).start()

    def _background_refresh(self, request: Request, forward: Forward) -> None:
        stored, _ = self._select(request)
        if stored is None:
            return
        try:
            self._validate(request, forward, stored, 0.0, "stale-while-revalidate")
        except OriginUnavailable:
            pass  # the stale copy stays; next request will try again

    # -------------------------------------------------------------- helpers
    def _maybe_store(
        self, request: Request, response: Response, request_time: float, response_time: float
    ) -> StoredResponse | None:
        verdict = policy.is_storable(request.method, response.status, request.headers, response.headers)
        if not verdict.storable or len(response.body) > self.max_body_bytes:
            return None
        headers = response.headers.without_hop_by_hop()
        headers.remove("cache-status")  # members from upstream caches describe *that* hop only
        entry = StoredResponse(
            url=normalize_url(request.url),
            status=response.status,
            headers=headers,
            body=response.body,
            request_time=request_time,
            response_time=response_time,
            vary_values=vary_values_for(response.headers.get("vary"), request.headers),
        )
        self.store.put(entry.url, entry)
        return entry

    @staticmethod
    def _merge_304(
        stored: StoredResponse, not_modified: Response, request_time: float, response_time: float
    ) -> StoredResponse:
        """RFC 9111 §3.2 / §4.3.4: freshen stored headers from a 304."""
        headers = stored.headers.copy()
        incoming = not_modified.headers.without_hop_by_hop()
        seen: set[str] = set()
        for name, _ in incoming:
            lname = name.lower()
            if lname in seen or lname in ("content-length", "cache-status"):
                continue
            seen.add(lname)
            headers.remove(lname)
            for value in incoming.get_all(lname):
                headers.add(name, value)
        if "age" not in incoming:
            headers.remove("age")
        return StoredResponse(
            url=stored.url,
            status=stored.status,
            headers=headers,
            body=stored.body,
            request_time=request_time,
            response_time=response_time,
            vary_values=stored.vary_values,
        )

    def _serve(
        self, request: Request, stored: StoredResponse, status: CacheStatus, now: float, detail: str = ""
    ) -> Outcome:
        headers = stored.headers.copy()
        age = policy.current_age(stored.headers, stored.request_time, stored.response_time, now)
        headers.set("Age", str(int(age)))
        body = b"" if request.method == "HEAD" else stored.body
        response = Response(stored.status, headers, body)
        response = self._answer_client_conditional(request, stored, response)
        lifetime = policy.freshness_lifetime(
            stored.status, stored.headers, stored.response_time, self.heuristic_fraction, self.heuristic_cap
        ).lifetime
        return Outcome(status, response, detail=detail, ttl=lifetime - age)

    @staticmethod
    def _answer_client_conditional(request: Request, stored: StoredResponse, response: Response) -> Response:
        """Evaluate the client's If-None-Match / If-Modified-Since against the
        selected response (RFC 9111 §4.3.2) and turn a match into a 304."""
        if stored.status != 200:
            return response
        inm = request.headers.get("if-none-match")
        matched = False
        if inm is not None:
            tags = parse_etag_list(inm)
            stored_tag = parse_etag(stored.headers.get("etag"))
            if tags == "*":
                matched = True
            elif stored_tag is not None:
                matched = any(weak_match(t, stored_tag) for t in tags)  # type: ignore[union-attr]
        else:
            ims = parse_http_date(request.headers.get("if-modified-since"))
            lm = parse_http_date(stored.headers.get("last-modified"))
            matched = ims is not None and lm is not None and lm <= ims
        if not matched:
            return response
        headers = Headers(
            [(n, v) for n, v in response.headers if n.lower() in NOT_MODIFIED_FIELDS or n.lower() == "age"]
        )
        return Response(304, headers, b"")

    @staticmethod
    def _without_conditionals(request: Request) -> Request:
        headers = request.headers.copy()
        for name in CONDITIONAL_HEADERS:
            headers.remove(name)
        return Request(request.method, request.url, headers, request.body)

    @staticmethod
    def _gateway_timeout() -> Response:
        return Response(504, Headers([("Content-Type", "text/plain")]), b"504 Gateway Timeout (cache)\n")

    def _cache_status_value(self, outcome: Outcome) -> str:
        """RFC 9211 Cache-Status member for this hop."""
        params: list[str] = [self.name]
        s = outcome.status
        if s in (CacheStatus.HIT, CacheStatus.STALE, CacheStatus.STALE_WHILE_REVALIDATE):
            params.append("hit")
        elif s == CacheStatus.MISS:
            params.append(f"fwd={'vary-miss' if outcome.detail == 'vary-miss' else 'uri-miss'}")
        elif s == CacheStatus.BYPASS:
            params.append("fwd=method")
        elif s in (CacheStatus.REVALIDATED, CacheStatus.REFRESHED, CacheStatus.STALE_IF_ERROR, CacheStatus.GATEWAY_TIMEOUT):
            params.append(f"fwd={'request' if outcome.detail == 'request' else 'stale'}")
        if outcome.origin_status is not None:
            if s != CacheStatus.MISS and s != CacheStatus.BYPASS:
                params.append(f"fwd-status={outcome.origin_status}")
        if outcome.stored:
            params.append("stored")
        if s in (CacheStatus.HIT, CacheStatus.STALE, CacheStatus.STALE_WHILE_REVALIDATE, CacheStatus.REVALIDATED):
            if outcome.ttl is not None:
                params.append(f"ttl={int(outcome.ttl)}")
        if s in (
            CacheStatus.STALE,
            CacheStatus.STALE_WHILE_REVALIDATE,
            CacheStatus.STALE_IF_ERROR,
            CacheStatus.ONLY_IF_CACHED,
            CacheStatus.GATEWAY_TIMEOUT,
        ):
            params.append(f'detail="{s.value.lower().replace("_", "-")}"')
        return "; ".join(params)
