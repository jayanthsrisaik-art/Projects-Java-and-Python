import json

import pytest

from deferroute import HUMAN, QUEUES, rules
from deferroute.data import (
    GenConfig,
    chronological_thread_split,
    generate,
    openers,
    random_row_split,
    read_jsonl,
    write_jsonl,
)

SMALL = GenConfig(n_threads=600, seed=3)


def test_generator_is_deterministic_and_well_formed():
    a, b = generate(SMALL), generate(SMALL)
    assert a == b
    assert generate(GenConfig(n_threads=600, seed=4)) != a
    assert [r["created_at"] for r in a] == sorted(r["created_at"] for r in a)
    assert {r["label"] for r in a} <= set(QUEUES)
    assert len({r["id"] for r in a}) == len(a)
    assert len(openers(a)) == 600


def test_threads_share_label_and_noise_rate_is_near_config():
    rows = generate(GenConfig(n_threads=4000, seed=1))
    by_thread = {}
    for r in rows:
        by_thread.setdefault(r["thread_id"], set()).add(r["label"])
    assert all(len(v) == 1 for v in by_thread.values())
    op = openers(rows)
    noise = sum(r["label"] != r["true_label"] for r in op) / len(op)
    assert 0.02 < noise < 0.04


def test_chronological_thread_split_has_no_thread_overlap_and_is_ordered():
    rows = generate(SMALL)
    tr, ca, te = chronological_thread_split(rows)
    t = [{r["thread_id"] for r in part} for part in (tr, ca, te)]
    assert not (t[0] & t[1]) and not (t[0] & t[2]) and not (t[1] & t[2])
    assert len(tr) + len(ca) + len(te) == len(rows)
    first_open = lambda part: {r["thread_id"]: r["created_at"] for r in openers(part)}
    assert max(first_open(tr).values()) <= min(first_open(ca).values())
    assert max(first_open(ca).values()) <= min(first_open(te).values())
    assert len(openers(tr)) == 360 and len(openers(ca)) == 120


def test_split_rejects_bad_fractions():
    with pytest.raises(ValueError):
        chronological_thread_split([], (0.5, 0.5, 0.0))


def test_random_row_split_leaks_threads():
    rows = generate(SMALL)
    tr, te = random_row_split(rows, 0.2, 0)
    assert {r["thread_id"] for r in tr} & {r["thread_id"] for r in te}


def test_jsonl_roundtrip_and_errors(tmp_path):
    p = tmp_path / "x.jsonl"
    write_jsonl([{"id": 1, "text": "héllo"}], p)
    assert read_jsonl(p) == [{"id": 1, "text": "héllo"}]
    p.write_text('{"id": 1}\n')
    with pytest.raises(ValueError, match="text"):
        read_jsonl(p)
    p.write_text("not json\n")
    with pytest.raises(ValueError, match="invalid JSON"):
        read_jsonl(p)


@pytest.mark.parametrize("text,expected", [
    ("i was charged twice", "billing"),
    ("the app crashes on start", "technical"),
    ("i forgot my password", "account"),
    ("tracking has not updated", "shipping"),
    ("how do i get a return label", "returns"),
    ("please call me back", HUMAN),
    ("my package was delivered but i was charged twice", HUMAN),
])
def test_keyword_rules(text, expected):
    assert rules.route(text) == expected
