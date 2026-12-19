from toolslim.query import extract_terms, matches, mentioned_fields
from toolslim.records import find_record_arrays, profile, record_arrays
from toolslim.tokens import count_tokens, dumps


def test_token_count_is_additive_over_json_fragments():
    a, b = dumps({"x": "hello world", "n": 3}), dumps([1, 2.5, "ORD-1"])
    assert count_tokens(a + "," + b) == count_tokens(a) + 1 + count_tokens(b)


def test_find_record_arrays_skips_nested_lists_inside_records():
    obj = {"data": {"orders": [{"id": 1, "lines": [{"sku": "a"}, {"sku": "b"}]}, {"id": 2, "lines": []}]},
           "tags": ["a", "b"], "meta": {"links": [{"rel": "next"}, {"rel": "prev"}]}}
    assert find_record_arrays(obj) == [("data", "orders"), ("meta", "links")]


def test_profile_kinds_and_id_detection():
    recs = [{"order_id": f"O-{i}", "status": ["paid", "shipped"][i % 2], "customer": f"Cust {i % 20}",
             "amount": i * 1.5, "note": "a fairly long free text note about this order", "lines": [i]}
            for i in range(60)]
    idf, fields = profile(recs)
    assert idf == "order_id"
    kinds = {k: f.kind for k, f in fields.items()}
    assert kinds == {"order_id": "id", "status": "category", "customer": "label", "amount": "numeric",
                     "note": "text", "lines": "other"}


def _hosts():
    recs = []
    for i, (role, region) in enumerate([("web", "us-east"), ("db", "us-east"), ("web", "eu-central"), ("cache", "eu-central")] * 5):
        recs.append({"hostname": f"{role}-{region[:2]}-{i:02d}", "role": role, "region": region,
                     "state": ["in_progress", "done"][i % 2], "priority": ["high", "low"][i % 2]})
    return record_arrays({"items": recs})[0]


def test_longest_match_wins_over_value_inside_hostname():
    arr = _hosts()
    t = extract_terms("what is the region of web-us-00?", arr)
    assert t.values == {"hostname": {"web-us-00"}}


def test_hyphenated_compound_and_spaced_underscore_values_match():
    arr = _hosts()
    t = extract_terms("How many high-priority hosts are in progress in US East?", arr)
    assert t.values == {"priority": {"high"}, "state": {"in_progress"}, "region": {"us-east"}}


def test_no_partial_word_matches():
    arr = _hosts()
    assert extract_terms("show the highest webbed dbs", arr).values == {}


def test_mentioned_fields_handles_plural_and_underscores():
    assert mentioned_fields("show the notes and the owner team", ["note", "owner_team", "amount"]) == {"note", "owner_team"}


def test_matches_is_case_insensitive_conjunction():
    r = {"customer": "Acme Foods", "status": "paid"}
    assert matches(r, {"customer": {"acme foods"}, "status": {"paid"}})
    assert not matches(r, {"customer": {"acme foods"}, "status": {"shipped"}})
