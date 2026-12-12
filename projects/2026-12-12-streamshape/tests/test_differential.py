"""Differential tests: streamshape vs json.loads and jsonschema on random inputs."""
import json
import random

import pytest

from fuzzgen import dumps_random, mutate_text, rand_any, rand_schema, rand_value, random_chunks
from streamshape import IncrementalParser, JSONStreamError, check_text
from streamshape.baseline import strict_loads, validate_at_end


@pytest.mark.parametrize("seed", range(4))
def test_accepts_exactly_what_json_loads_accepts(seed):
    rng = random.Random(seed)
    for _ in range(2500):
        text = dumps_random(rng, rand_any(rng))
        if rng.random() < 0.8:
            text = mutate_text(rng, text)
        try:
            ref, ref_ok = strict_loads(text), True
        except ValueError:
            ref_ok = False
        p = IncrementalParser(reject_duplicate_keys=False)
        try:
            for c in random_chunks(rng, text):
                p.feed(c)
            got, ok = p.finish(), True
        except JSONStreamError:
            ok = False
        assert ok == ref_ok, repr(text)
        if ok:
            assert json.dumps(got) == json.dumps(ref), repr(text)


@pytest.mark.parametrize("seed", range(4))
def test_schema_verdict_matches_jsonschema(seed):
    rng = random.Random(100 + seed)
    for _ in range(1000):
        schema = rand_schema(rng)
        text = dumps_random(rng, rand_value(rng, schema))
        expected, _ = validate_at_end(schema, text)
        res = check_text(schema, text, random_chunks(rng, text), stop_on_violation=rng.random() < 0.5)
        assert res.status == expected, (json.dumps(schema), text, [str(v) for v in res.violations])


@pytest.mark.parametrize("seed", range(3))
def test_no_early_alarm_on_any_prefix_of_a_valid_document(seed):
    """Soundness of early detection: a prefix of a valid document must never
    be reported as a violation -- only as truncated."""
    rng = random.Random(200 + seed)
    checked = 0
    while checked < 300:
        schema = rand_schema(rng)
        text = dumps_random(rng, rand_value(rng, schema))
        if validate_at_end(schema, text)[0] != "valid":
            continue
        checked += 1
        for cut in sorted({rng.randint(0, len(text)) for _ in range(6)}):
            prefix = text[:cut]
            try:
                strict_loads(prefix)
                if prefix != text:
                    continue  # e.g. "0" from "0.7": a different complete document
            except ValueError:
                pass
            res = check_text(schema, prefix)
            assert res.status in ("truncated", "valid"), (json.dumps(schema), prefix, res.to_dict())


@pytest.mark.parametrize("seed", range(2))
def test_detection_offset_independent_of_chunking(seed):
    rng = random.Random(300 + seed)
    for _ in range(400):
        schema = rand_schema(rng)
        text = dumps_random(rng, rand_value(rng, schema))
        if rng.random() < 0.3:
            text = mutate_text(rng, text)
        a = check_text(schema, text)
        b = check_text(schema, text, random_chunks(rng, text))
        c = check_text(schema, text, list(text))
        assert a.status == b.status == c.status
        assert a.detected_at == b.detected_at == c.detected_at
