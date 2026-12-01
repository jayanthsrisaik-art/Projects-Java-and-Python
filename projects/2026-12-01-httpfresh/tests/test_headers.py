from httpfresh.headers import (
    Headers,
    normalize_field_value,
    parse_cache_control,
    parse_etag,
    parse_etag_list,
    parse_http_date,
    split_list,
    strong_match,
    weak_match,
)
from httpfresh.models import normalize_url, same_origin

EPOCH_1994 = 784111777  # Sun, 06 Nov 1994 08:49:37 GMT (RFC 9110 example)


def test_headers_case_insensitive_and_multi_valued():
    h = Headers([("Cache-Control", "max-age=1"), ("cache-control", "public"), ("X", "y")])
    assert h.get("CACHE-CONTROL") == "max-age=1, public"
    h.set("cache-control", "no-store")
    assert h.get_all("Cache-Control") == ["no-store"]
    assert h.items()[0] == ("cache-control", "no-store")  # position kept
    h.remove("x")
    assert "X" not in h


def test_hop_by_hop_and_connection_listed_fields_dropped():
    h = Headers([("Connection", "close, X-Secret"), ("X-Secret", "1"), ("Transfer-Encoding", "chunked"),
                 ("Keep-Alive", "5"), ("ETag", '"a"')])
    assert h.without_hop_by_hop().items() == [("ETag", '"a"')]


def test_split_list_respects_quotes():
    assert split_list('no-cache="Set-Cookie, X", max-age=5 ,, private') == [
        'no-cache="Set-Cookie, X"', "max-age=5", "private"]


def test_cache_control_parsing():
    cc = parse_cache_control('Max-Age="60", no-cache, private="a,b"')
    assert cc.seconds("max-age") == 60
    assert cc.has("no-cache") and cc.directives["no-cache"] is None
    assert cc.directives["private"] == "a,b"


def test_conflicting_duplicate_delta_directive_is_invalid():
    cc = parse_cache_control("max-age=10, max-age=20")
    assert "max-age" in cc.invalid and cc.seconds("max-age") is None
    assert parse_cache_control("max-age=10, max-age=10").seconds("max-age") == 10


def test_bad_and_huge_delta_seconds():
    assert parse_cache_control("max-age=-1").seconds("max-age") is None
    assert parse_cache_control("max-age=1.5").seconds("max-age") is None
    assert parse_cache_control("max-age=99999999999999").seconds("max-age") == 2**31


def test_http_date_three_formats():
    for value in ("Sun, 06 Nov 1994 08:49:37 GMT", "Sunday, 06-Nov-94 08:49:37 GMT", "Sun Nov  6 08:49:37 1994"):
        assert parse_http_date(value) == EPOCH_1994, value
    assert parse_http_date("0") is None
    assert parse_http_date("yesterday") is None


def test_etags():
    assert parse_etag('W/"x"').weak and not parse_etag('"x"').weak
    assert parse_etag("x") is None  # unquoted is invalid
    assert weak_match(parse_etag('W/"x"'), parse_etag('"x"'))
    assert not strong_match(parse_etag('W/"x"'), parse_etag('"x"'))
    assert strong_match(parse_etag('"x"'), parse_etag('"x"'))
    assert parse_etag_list(' * ') == "*"
    assert [str(t) for t in parse_etag_list('"a", W/"b", bogus')] == ['"a"', 'W/"b"']


def test_field_normalisation_for_vary():
    assert normalize_field_value("gzip,   br") == normalize_field_value("gzip, br")
    assert normalize_field_value(None) is None


def test_url_normalisation():
    assert normalize_url("HTTP://Example.COM:80") == "http://example.com/"
    assert normalize_url("https://a.test:443/x?b=1&a=2#frag") == "https://a.test/x?b=1&a=2"
    assert normalize_url("https://a.test:8443/x") == "https://a.test:8443/x"
    assert same_origin("http://a.test/x", "http://A.test:80/y")
    assert not same_origin("http://a.test/x", "https://a.test/x")
