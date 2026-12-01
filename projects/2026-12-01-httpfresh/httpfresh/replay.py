"""Deterministic scenario replay: a fake clock plus a scripted origin.

A scenario is JSON::

    {
      "name": "etag revalidation",
      "start": "2026-12-01T00:00:00Z",
      "steps": [
        {"request": {"url": "http://api.test/a"},
         "origin": {"status": 200, "headers": {"Cache-Control": "max-age=60", "ETag": "\\"v1\\""}, "body": "v1"}},
        {"advance": 90},
        {"request": {"url": "http://api.test/a"},
         "origin": {"status": 304, "headers": {"ETag": "\\"v1\\""}}}
      ]
    }

``origin`` is one response or a list consumed in order; ``{"error": "..."}``
makes the origin unreachable. Missing ``Date`` headers are filled with the
fake clock; any header value of the form ``@-3600`` becomes the HTTP-date
3600 s before "now". The replayer fails loudly if the cache calls the origin
more or fewer times than the scenario scripted.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .cache import Cache, Outcome
from .headers import Headers, format_http_date
from .models import OriginUnavailable, Request, Response
from .store import MemoryStore

_REL_DATE = re.compile(r"^@([+-]\d+)$")
_SHOWN_VALIDATORS = ("if-none-match", "if-modified-since")


class ScenarioError(Exception):
    pass


class FakeClock:
    def __init__(self, start: float):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class StepResult:
    index: int
    t: float
    method: str
    url: str
    status: int
    cache_status: str
    age: str | None
    body: str
    origin_calls: list[str] = field(default_factory=list)
    cache_status_header: str = ""
    note: str = ""
    invalidated: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        return self.__dict__.copy()


def _parse_start(value: str | None) -> float:
    if not value:
        value = "2026-12-01T00:00:00Z"
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _expand(value: str, now: float) -> str:
    m = _REL_DATE.match(value)
    if m:
        return format_http_date(now + int(m.group(1)))
    return value


def _body_preview(body: bytes) -> str:
    text = body.decode("utf-8", "replace")
    return text if len(text) <= 40 else text[:37] + "..."


def run_scenario(scenario: dict) -> list[StepResult]:
    clock = FakeClock(_parse_start(scenario.get("start")))
    start = clock.now
    opts = scenario.get("cache", {})
    cache = Cache(store=MemoryStore(), clock=clock, background="inline", **opts)
    results: list[StepResult] = []

    for index, step in enumerate(scenario["steps"], start=1):
        if "advance" in step:
            clock.advance(float(step["advance"]))
            continue
        req_spec = step["request"]
        request = Request(
            req_spec.get("method", "GET"),
            req_spec["url"],
            Headers(req_spec.get("headers", {})),
            req_spec.get("body", "").encode(),
        )
        scripted = step.get("origin", [])
        queue = list(scripted) if isinstance(scripted, list) else [scripted]
        calls: list[str] = []

        def forward(req: Request, queue: list = queue, calls: list[str] = calls) -> Response:
            sent = [f"{n}: {v}" for n, v in req.headers if n.lower() in _SHOWN_VALIDATORS]
            if not queue:
                raise ScenarioError(
                    f"step {index}: cache contacted the origin ({req.method} {req.url}) but no origin response was scripted"
                )
            spec = queue.pop(0)
            if "delay" in spec:
                clock.advance(float(spec["delay"]))
            if "error" in spec:
                calls.append(f"unreachable [{'; '.join(sent)}]" if sent else "unreachable")
                raise OriginUnavailable(spec["error"])
            headers = Headers({k: _expand(str(v), clock.now) for k, v in spec.get("headers", {}).items()})
            if "date" not in headers:
                headers.add("Date", format_http_date(clock.now))
            status = int(spec.get("status", 200))
            calls.append(f"{status} [{'; '.join(sent)}]" if sent else str(status))
            return Response(status, headers, str(spec.get("body", "")).encode())

        try:
            outcome: Outcome | None = cache.handle(request, forward)
        except OriginUnavailable:
            outcome = None  # surfaced to the client as a transport error
        if queue:
            raise ScenarioError(f"step {index}: {len(queue)} scripted origin response(s) were not used")
        if outcome is None:
            results.append(
                StepResult(index, clock.now - start, request.method, request.url, 0, "ERROR", None, "",
                           calls, "(origin unreachable, no stored response may be used)", step.get("note", ""))
            )
            continue
        resp = outcome.response
        results.append(
            StepResult(
                index=index,
                t=clock.now - start,
                method=request.method,
                url=request.url,
                status=resp.status,
                cache_status=outcome.status.value,
                age=resp.headers.get("age"),
                body=_body_preview(resp.body),
                origin_calls=calls,
                cache_status_header=resp.headers.get_all("cache-status")[-1],
                note=step.get("note", ""),
                invalidated=outcome.invalidated,
            )
        )
    return results


def format_results(name: str, results: list[StepResult]) -> str:
    lines = [f"# {name}"]
    for r in results:
        origin = " ; ".join(r.origin_calls) if r.origin_calls else "-"
        age = r.age if r.age is not None else "-"
        lines.append(
            f"step {r.index:>2}  t=+{int(r.t)}s  {r.method} {r.url} -> {r.status} {r.cache_status}"
            f"  age={age}  origin={origin}  body={r.body!r}"
        )
        lines.append(f"          Cache-Status: {r.cache_status_header}")
        if r.invalidated:
            lines.append(f"          invalidated: {', '.join(r.invalidated)}")
    return "\n".join(lines) + "\n"


def replay_file(path: str | Path) -> tuple[str, list[StepResult]]:
    scenario = json.loads(Path(path).read_text())
    return scenario.get("name", Path(path).stem), run_scenario(scenario)
