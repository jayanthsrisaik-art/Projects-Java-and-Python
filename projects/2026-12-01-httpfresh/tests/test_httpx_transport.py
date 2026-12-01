import gzip
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from httpfresh import Cache, CacheStatus
from httpfresh.httpx_transport import CacheTransport


def counting_mock(handler):
    calls = []

    def wrapped(request):
        calls.append(request)
        return handler(request)

    return httpx.MockTransport(wrapped), calls


def test_hit_through_httpx_client_and_extension():
    mock, calls = counting_mock(lambda r: httpx.Response(200, headers={"Cache-Control": "max-age=60"}, text="hi"))
    with httpx.Client(transport=CacheTransport(mock)) as client:
        first = client.get("http://svc.test/a")
        second = client.get("http://svc.test/a")
    assert first.extensions["httpfresh"].status is CacheStatus.MISS
    assert second.extensions["httpfresh"].status is CacheStatus.HIT
    assert second.text == "hi" and len(calls) == 1
    assert second.headers["cache-status"].startswith("httpfresh; hit")


def test_gzip_body_is_stored_raw_and_decoded_by_httpx():
    payload = gzip.compress(b"compressed hello")
    mock, calls = counting_mock(lambda r: httpx.Response(
        200, headers={"Cache-Control": "max-age=60", "Content-Encoding": "gzip"}, content=payload))
    with httpx.Client(transport=CacheTransport(mock)) as client:
        assert client.get("http://svc.test/z").text == "compressed hello"
        hit = client.get("http://svc.test/z")
    assert hit.text == "compressed hello" and len(calls) == 1
    assert hit.headers["content-length"] == str(len(payload))


def test_post_body_forwarded_and_invalidates():
    def handler(request):
        if request.method == "POST":
            assert request.content == b'{"x":1}'
            return httpx.Response(201)
        return httpx.Response(200, headers={"Cache-Control": "max-age=60"}, text="list")

    mock, calls = counting_mock(handler)
    with httpx.Client(transport=CacheTransport(mock)) as client:
        client.get("http://svc.test/items")
        client.post("http://svc.test/items", content=b'{"x":1}')
        again = client.get("http://svc.test/items")
    assert again.extensions["httpfresh"].status is CacheStatus.MISS
    assert [c.method for c in calls] == ["GET", "POST", "GET"]


def test_transport_error_propagates_unless_stale_if_error():
    state = {"down": False}

    def handler(request):
        if state["down"]:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, headers={"Cache-Control": "max-age=0, stale-if-error=60"}, text="saved")

    mock, _ = counting_mock(handler)
    with httpx.Client(transport=CacheTransport(mock)) as client:
        client.get("http://svc.test/s")
        state["down"] = True
        out = client.get("http://svc.test/s")
        assert out.text == "saved"
        assert out.extensions["httpfresh"].status is CacheStatus.STALE_IF_ERROR
        with pytest.raises(httpx.ConnectError):
            client.get("http://svc.test/never-cached")


class _Handler(BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):  # noqa: N802
        type(self).hits.append(dict(self.headers))
        etag = '"rev-1"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "max-age=0")
            self.end_headers()
            return
        body = b"live origin body"
        self.send_response(200)
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "max-age=0")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def test_end_to_end_against_real_http_server():
    _Handler.hits = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/doc"
        with httpx.Client(transport=CacheTransport(cache=Cache(background="inline"))) as client:
            first = client.get(url)
            second = client.get(url)
    finally:
        server.shutdown()
    assert first.text == second.text == "live origin body"
    assert second.extensions["httpfresh"].status is CacheStatus.REVALIDATED
    assert second.status_code == 200
    assert _Handler.hits[1].get("If-None-Match") == '"rev-1"'
