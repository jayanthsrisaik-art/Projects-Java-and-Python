"""Pure RFC 9111 calculations for a *private* cache: storability, freshness
lifetime and current age. No I/O, no clock - callers pass timestamps in.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .headers import CacheControl, Headers, parse_cache_control, parse_http_date

# RFC 9110 §15.1: status codes that are heuristically cacheable.
HEURISTICALLY_CACHEABLE = frozenset({200, 203, 204, 300, 301, 308, 404, 405, 410, 414, 501})

# Status codes this cache understands well enough to store. 206 needs range
# assembly and 304 is only meaningful as a validation answer, so both are out.
UNDERSTOOD_STATUS = HEURISTICALLY_CACHEABLE | frozenset({201, 302, 303, 307, 400, 403, 500, 502, 503, 504})

DEFAULT_HEURISTIC_FRACTION = 0.10  # RFC 9111 §4.2.2 "typical setting"
DEFAULT_HEURISTIC_CAP = 24 * 3600


@dataclass(frozen=True)
class Storability:
    storable: bool
    reasons: list[str] = field(default_factory=list)


def response_cache_control(headers: Headers) -> CacheControl:
    return parse_cache_control(headers.get("cache-control"))


def request_cache_control(headers: Headers) -> CacheControl:
    """Request directives; HTTP/1.0 ``Pragma: no-cache`` counts as no-cache
    only when there is no Cache-Control field (RFC 9111 §5.4)."""
    if "cache-control" in headers:
        return parse_cache_control(headers.get("cache-control"))
    pragma = (headers.get("pragma") or "").lower()
    if "no-cache" in pragma:
        return CacheControl({"no-cache": None})
    return CacheControl({})


def has_explicit_freshness(headers: Headers) -> bool:
    cc = response_cache_control(headers)
    return cc.has("max-age") or "expires" in headers


def is_storable(method: str, status: int, req_headers: Headers, resp_headers: Headers) -> Storability:
    """RFC 9111 §3 for a private cache."""
    reasons: list[str] = []
    rcc = response_cache_control(resp_headers)
    qcc = request_cache_control(req_headers)
    if method != "GET":
        reasons.append(f"method {method} is not cached")
    if status not in UNDERSTOOD_STATUS:
        reasons.append(f"status {status} is not understood by this cache")
    if rcc.has("no-store"):
        reasons.append("response has Cache-Control: no-store")
    if qcc.has("no-store"):
        reasons.append("request has Cache-Control: no-store")
    vary = (resp_headers.get("vary") or "").strip()
    if any(v.strip() == "*" for v in vary.split(",")):
        reasons.append("Vary: * can never be matched")
    if not reasons:
        explicit = has_explicit_freshness(resp_headers)
        if not (explicit or status in HEURISTICALLY_CACHEABLE or rcc.has("public")):
            reasons.append(
                f"no explicit freshness and status {status} is not heuristically cacheable"
            )
    return Storability(not reasons, reasons)


@dataclass(frozen=True)
class Freshness:
    lifetime: float
    source: str  # "max-age" | "expires" | "heuristic" | "none" | "invalid"


def freshness_lifetime(
    status: int,
    headers: Headers,
    response_time: float,
    heuristic_fraction: float = DEFAULT_HEURISTIC_FRACTION,
    heuristic_cap: float = DEFAULT_HEURISTIC_CAP,
) -> Freshness:
    """RFC 9111 §4.2.1 (private cache: s-maxage is ignored)."""
    cc = response_cache_control(headers)
    if "max-age" in cc.invalid:
        return Freshness(0, "invalid")
    max_age = cc.seconds("max-age")
    if max_age is not None:
        return Freshness(max_age, "max-age")
    if cc.has("max-age"):  # present but malformed -> stale
        return Freshness(0, "invalid")
    date = parse_http_date(headers.get("date"))
    if date is None:
        date = response_time
    if "expires" in headers:
        expires = parse_http_date(headers.get("expires"))
        if expires is None:  # e.g. "Expires: 0" means already expired
            return Freshness(0, "invalid")
        return Freshness(max(0.0, expires - date), "expires")
    if status in HEURISTICALLY_CACHEABLE or cc.has("public"):
        last_modified = parse_http_date(headers.get("last-modified"))
        if last_modified is not None and last_modified < date:
            return Freshness(min((date - last_modified) * heuristic_fraction, heuristic_cap), "heuristic")
    return Freshness(0, "none")


def initial_age(headers: Headers, request_time: float, response_time: float) -> float:
    """``corrected_initial_age`` from RFC 9111 §4.2.3."""
    date = parse_http_date(headers.get("date"))
    if date is None:
        date = response_time
    apparent_age = max(0.0, response_time - date)
    age_header = (headers.get("age") or "").split(",")[0].strip()
    age_value = int(age_header) if age_header.isdigit() else 0
    response_delay = response_time - request_time
    corrected_age_value = age_value + response_delay
    return max(apparent_age, corrected_age_value)


def current_age(headers: Headers, request_time: float, response_time: float, now: float) -> float:
    return initial_age(headers, request_time, response_time) + (now - response_time)


def explain(
    status: int,
    headers: Headers,
    request_time: float,
    response_time: float,
    now: float,
    method: str = "GET",
    request_headers: Headers | None = None,
) -> dict:
    """Human-oriented breakdown used by the ``explain`` CLI command."""
    st = is_storable(method, status, request_headers or Headers(), headers)
    fresh = freshness_lifetime(status, headers, response_time)
    age = current_age(headers, request_time, response_time, now)
    cc = response_cache_control(headers)
    return {
        "storable": st.storable,
        "not_storable_because": st.reasons,
        "freshness_lifetime": fresh.lifetime,
        "freshness_source": fresh.source,
        "current_age": age,
        "fresh": fresh.lifetime > age,
        "ttl": fresh.lifetime - age,
        "always_revalidate": cc.has("no-cache"),
        "must_revalidate": cc.has("must-revalidate"),
        "stale_while_revalidate": cc.seconds("stale-while-revalidate"),
        "stale_if_error": cc.seconds("stale-if-error"),
        "vary": headers.get("vary"),
    }
