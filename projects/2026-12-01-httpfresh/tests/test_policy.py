from httpfresh.headers import Headers, format_http_date
from httpfresh.policy import current_age, freshness_lifetime, is_storable

NOW = 1_800_000_000.0


def H(**kw):
    return Headers([(k.replace("_", "-"), v) for k, v in kw.items()])


def test_storable_matrix():
    ok = is_storable("GET", 200, Headers(), H(Cache_Control="max-age=5"))
    assert ok.storable
    assert not is_storable("POST", 200, Headers(), H(Cache_Control="max-age=5")).storable
    assert not is_storable("GET", 200, Headers(), H(Cache_Control="max-age=5, no-store")).storable
    assert not is_storable("GET", 200, H(Cache_Control="no-store"), H(Cache_Control="max-age=5")).storable
    assert not is_storable("GET", 206, Headers(), H(Cache_Control="max-age=5")).storable
    assert not is_storable("GET", 200, Headers(), H(Cache_Control="max-age=5", Vary="Accept, *")).storable
    # heuristically cacheable status needs no explicit freshness; 201 does
    assert is_storable("GET", 404, Headers(), Headers()).storable
    assert not is_storable("GET", 201, Headers(), Headers()).storable
    # 302 is storable only with explicit freshness or public
    assert not is_storable("GET", 302, Headers(), Headers()).storable
    assert is_storable("GET", 302, Headers(), H(Expires=format_http_date(NOW + 5))).storable
    assert is_storable("GET", 302, Headers(), H(Cache_Control="public")).storable


def test_private_cache_ignores_s_maxage_and_prefers_max_age_over_expires():
    h = H(Cache_Control="s-maxage=999, max-age=30", Date=format_http_date(NOW), Expires=format_http_date(NOW + 500))
    f = freshness_lifetime(200, h, NOW)
    assert (f.lifetime, f.source) == (30, "max-age")
    f = freshness_lifetime(200, H(Cache_Control="s-maxage=999", Date=format_http_date(NOW)), NOW)
    assert f.source == "none"


def test_expires_relative_to_date_not_local_clock():
    h = H(Date=format_http_date(NOW - 1000), Expires=format_http_date(NOW - 900))
    assert freshness_lifetime(200, h, NOW).lifetime == 100


def test_invalid_expires_and_malformed_max_age_mean_stale():
    assert freshness_lifetime(200, H(Expires="0"), NOW).source == "invalid"
    f = freshness_lifetime(200, H(Cache_Control="max-age=abc", Expires=format_http_date(NOW + 100)), NOW)
    assert (f.lifetime, f.source) == (0, "invalid")


def test_heuristic_fraction_and_cap():
    h = H(Date=format_http_date(NOW), Last_Modified=format_http_date(NOW - 1000))
    assert freshness_lifetime(200, h, NOW).lifetime == 100
    h = H(Date=format_http_date(NOW), Last_Modified=format_http_date(NOW - 10**7))
    assert freshness_lifetime(200, h, NOW).lifetime == 24 * 3600
    assert freshness_lifetime(200, h, NOW, heuristic_cap=60).lifetime == 60
    # explicit freshness disables heuristics; non-heuristic status gets none
    assert freshness_lifetime(201, h, NOW).lifetime == 0
    assert freshness_lifetime(201, Headers(h.items() + [("Cache-Control", "public")]), NOW).source == "heuristic"


def test_age_calculation_rfc9111_4_2_3():
    # request sent at 100, response at 104 (4s delay), Age: 10, Date says 102
    h = H(Date=format_http_date(102), Age="10")
    # apparent_age = 2; corrected_age_value = 10 + 4 = 14 -> initial 14; +6s resident
    assert current_age(h, 100, 104, 110) == 20
    # skewed origin: Date far in the past dominates
    h = H(Date=format_http_date(0))
    assert current_age(h, 100, 104, 104) == 104
    # Date in the future never yields negative apparent age
    assert current_age(H(Date=format_http_date(10_000)), 100, 100, 100) == 0
