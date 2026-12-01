"""Drop-in caching transport for ``httpx.Client``.

    client = httpx.Client(transport=CacheTransport())

Response bodies are stored *raw* (still content-encoded), so ``httpx`` decodes
cached and fresh responses identically.
"""
from __future__ import annotations

import httpx

from .cache import Cache
from .headers import Headers
from .models import OriginUnavailable, Request, Response


class CacheTransport(httpx.BaseTransport):
    def __init__(self, transport: httpx.BaseTransport | None = None, cache: Cache | None = None):
        self.transport = transport if transport is not None else httpx.HTTPTransport()
        self.cache = cache if cache is not None else Cache()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body = request.read()
        core_request = Request(request.method, str(request.url), Headers(request.headers.multi_items()), body)

        def forward(core: Request) -> Response:
            outgoing = httpx.Request(
                core.method,
                core.url,
                headers=core.headers.items(),
                content=core.body or None,
                extensions=request.extensions,
            )
            try:
                upstream = self.transport.handle_request(outgoing)
                try:
                    # Iterate the stream itself: raw (still content-encoded) bytes, and it
                    # also works for MockTransport responses that were pre-read.
                    raw = b"".join(upstream.stream)  # type: ignore[arg-type]
                finally:
                    upstream.close()
            except httpx.TransportError as exc:
                raise OriginUnavailable(str(exc)) from exc
            headers = Headers(upstream.headers.multi_items()).without_hop_by_hop()
            if "content-length" in headers or raw:
                headers.set("Content-Length", str(len(raw)))
            return Response(upstream.status_code, headers, raw)

        try:
            outcome = self.cache.handle(core_request, forward)
        except OriginUnavailable as exc:
            cause = exc.__cause__
            if isinstance(cause, httpx.TransportError):
                raise cause
            raise httpx.ConnectError(str(exc), request=request) from exc
        resp = outcome.response
        return httpx.Response(
            resp.status,
            headers=resp.headers.items(),
            content=resp.body,
            request=request,
            extensions={"httpfresh": outcome},
        )

    def close(self) -> None:
        self.transport.close()
