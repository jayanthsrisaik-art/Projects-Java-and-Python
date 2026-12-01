import threading

import pytest

from httpfresh import Cache, CacheStatus, Headers, MemoryStore, OriginUnavailable, Request, Response, SQLiteStore
from httpfresh.headers import format_http_date
from httpfresh.replay import FakeClock

URL = "http://api.test/item"


class Origin:
    """Scripted origin that records the requests it receives."""

    def __init__(self, clock, *responses):
        self.clock = clock
        self.responses = list(responses)
        self.seen: list[Request] = []

    def __call__(self, request: Request) -> Response:
        self.seen.append(request)
        spec = self.responses.pop(0)
        if isinstance(spec, Exception):
            raise spec
        status, headers, body = spec
        h = Headers(headers)
        if "date" not in h:
            h.add("Date", format_http_date(self.clock()))
        return Response(status, h, body)


@pytest.fixture
def clock():
    return FakeClock(1_800_000_000.0)


def get(cache, origin, url=URL, **headers):
    return cache.handle(Request("GET", url, Headers(list(headers.items()))), origin)


def test_no_store_response_is_never_stored(clock):
    cache = Cache(clock=clock)
    origin = Origin(clock, (200, {"Cache-Control": "no-store, max-age=60"}, b"a"),
                    (200, {"Cache-Control": "max-age=60"}, b"b"))
    assert get(cache, origin).stored is False
    assert get(cache, origin).status is CacheStatus.MISS
    assert len(origin.seen) == 2


def test_request_no_store_prevents_storing(clock):
    cache = Cache(clock=clock)
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60"}, b"a"))
    out = cache.handle(Request("GET", URL, Headers({"Cache-Control": "no-store"})), origin)
    assert out.status is CacheStatus.MISS and not out.stored
    assert cache.store.keys() == []


def test_oversized_bodies_are_not_stored(clock):
    cache = Cache(clock=clock, max_body_bytes=3)
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60"}, b"four"))
    assert get(cache, origin).stored is False


def test_client_conditional_on_miss_is_stripped_then_answered_locally(clock):
    cache = Cache(clock=clock)
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60", "ETag": '"v1"'}, b"body"))
    out = get(cache, origin, **{"If-None-Match": '"v1"'})
    assert "if-none-match" not in origin.seen[0].headers  # full response fetched
    assert out.stored and out.response.status == 304 and out.response.body == b""
    assert out.response.headers.get("etag") == '"v1"'
    # a client without validators gets the full body from cache afterwards
    assert get(cache, origin).response.body == b"body"


def test_if_modified_since_answered_from_cache(clock):
    cache = Cache(clock=clock)
    lm = format_http_date(clock() - 3600)
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60", "Last-Modified": lm}, b"x"))
    get(cache, origin)
    assert get(cache, origin, **{"If-Modified-Since": lm}).response.status == 304
    older = format_http_date(clock() - 7200)
    assert get(cache, origin, **{"If-Modified-Since": older}).response.status == 200


def test_304_merges_headers_but_keeps_body_and_content_length(clock):
    cache = Cache(clock=clock)
    origin = Origin(
        clock,
        (200, {"Cache-Control": "max-age=1", "ETag": '"a"', "Content-Length": "5", "X-Version": "1"}, b"hello"),
        (304, {"ETag": '"a"', "X-Version": "2", "Content-Length": "0", "Connection": "close"}, b""),
    )
    get(cache, origin)
    clock.advance(5)
    out = get(cache, origin)
    assert out.status is CacheStatus.REVALIDATED
    h = out.response.headers
    assert (h.get("x-version"), h.get("content-length"), out.response.body) == ("2", "5", b"hello")
    assert "connection" not in h


def test_hop_by_hop_and_upstream_cache_status_not_stored(clock):
    cache = Cache(clock=clock)
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60", "Keep-Alive": "5",
                                  "Cache-Status": "cdn; hit"}, b"x"))
    get(cache, origin)
    hit = get(cache, origin)
    assert "keep-alive" not in hit.response.headers
    assert hit.response.headers.get_all("cache-status") == ["httpfresh; hit; ttl=60"]


def test_manual_background_refresh(clock):
    cache = Cache(clock=clock, background="manual")
    origin = Origin(clock, (200, {"Cache-Control": "max-age=10, stale-while-revalidate=60"}, b"old"),
                    (200, {"Cache-Control": "max-age=10, stale-while-revalidate=60"}, b"new"))
    get(cache, origin)
    clock.advance(20)
    out = get(cache, origin)
    assert out.status is CacheStatus.STALE_WHILE_REVALIDATE and out.response.body == b"old"
    assert len(origin.seen) == 1  # nothing ran yet
    assert cache.run_pending() == 1
    assert get(cache, origin).response.body == b"new"


def test_thread_background_refresh_deduplicates_per_url(clock):
    cache = Cache(clock=clock, background="thread")
    gate = threading.Event()
    calls = []

    def origin(request):
        calls.append(request)
        if len(calls) > 1:
            gate.wait(5)
        return Response(200, Headers({"Cache-Control": "max-age=10, stale-while-revalidate=60",
                                      "Date": format_http_date(clock())}), f"v{len(calls)}".encode())

    get(cache, origin)
    clock.advance(20)
    for _ in range(5):
        assert get(cache, origin).status is CacheStatus.STALE_WHILE_REVALIDATE
    gate.set()
    for t in threading.enumerate():
        if t.name.startswith("httpfresh-swr"):
            t.join(5)
    assert len(calls) == 2  # one origin fill + exactly one background refresh
    assert get(cache, origin).response.body == b"v2"


def test_unsafe_method_error_does_not_invalidate_and_origin_errors_propagate(clock):
    cache = Cache(clock=clock)
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60"}, b"x"), OriginUnavailable("down"))
    get(cache, origin)
    with pytest.raises(OriginUnavailable):
        cache.handle(Request("POST", URL), origin)
    assert get(cache, origin).status is CacheStatus.HIT


def test_sqlite_store_persists_across_cache_instances(tmp_path, clock):
    db = str(tmp_path / "cache.db")
    origin = Origin(clock, (200, {"Cache-Control": "max-age=60", "Vary": "Accept"}, b"\x00\xffbin"))
    Cache(store=SQLiteStore(db), clock=clock).handle(Request("GET", URL, Headers({"Accept": "a/b"})), origin)
    clock.advance(10)
    fresh = Cache(store=SQLiteStore(db), clock=clock)
    out = fresh.handle(Request("GET", URL, Headers({"Accept": "a/b"})), origin)
    assert out.status is CacheStatus.HIT and out.response.body == b"\x00\xffbin"
    assert out.response.headers.get("age") == "10"
    with pytest.raises(IndexError):  # different variant must go to the (exhausted) origin
        fresh.handle(Request("GET", URL, Headers({"Accept": "text/html"})), origin)


@pytest.mark.parametrize("store_factory", [lambda: MemoryStore(max_variants=2), lambda: SQLiteStore(max_variants=2)])
def test_variant_cap_keeps_most_recent(store_factory, clock):
    cache = Cache(store=store_factory(), clock=clock)
    for lang in ("en", "fr", "de"):
        origin = Origin(clock, (200, {"Cache-Control": "max-age=60", "Vary": "Accept-Language"}, lang.encode()))
        get(cache, origin, **{"Accept-Language": lang})
        clock.advance(1)
    bodies = sorted(v.body for v in cache.store.variants("http://api.test/item"))
    assert bodies == [b"de", b"fr"]


def test_memory_store_lru_eviction(clock):
    cache = Cache(store=MemoryStore(max_keys=2), clock=clock)
    for path in ("a", "b"):
        get(cache, Origin(clock, (200, {"Cache-Control": "max-age=60"}, path.encode())), f"http://x.test/{path}")
    get(cache, Origin(clock), "http://x.test/a")  # touch a -> b is least recent
    get(cache, Origin(clock, (200, {"Cache-Control": "max-age=60"}, b"c")), "http://x.test/c")
    assert sorted(cache.store.keys()) == ["http://x.test/a", "http://x.test/c"]


def test_most_recent_matching_variant_wins(clock):
    store = MemoryStore()
    cache = Cache(store=store, clock=clock)
    get(cache, Origin(clock, (200, {"Cache-Control": "max-age=60", "Vary": "X-A"}, b"first")), **{"X-A": "1"})
    clock.advance(5)
    # a later response that varies on a different header also matches the request
    get(cache, Origin(clock, (200, {"Cache-Control": "max-age=60", "Vary": "X-B"}, b"second")),
        **{"X-A": "2"})
    out = get(cache, Origin(clock), **{"X-A": "1"})
    assert out.response.body == b"second"


def test_cache_status_header_can_be_disabled(clock):
    cache = Cache(clock=clock, cache_status_header=False)
    out = get(cache, Origin(clock, (200, {"Cache-Control": "max-age=60"}, b"x")))
    assert "cache-status" not in out.response.headers


def test_invalid_background_mode_rejected():
    with pytest.raises(ValueError):
        Cache(background="later")
