import os
import random

import pytest

from colzone.bloom import Bloom, canonical
from colzone.datagen import SCHEMA, generate
from colzone.fileformat import ColzoneFile, CorruptFile, InputError, WriteOptions, write_table
from colzone.oracle import SqliteOracle
from colzone.predicate import parse_where
from colzone.schema import Column, Schema, to_python


def key(r):
    # +0.0 folds -0.0 into 0.0 (SQLite stores both as 0.0)
    return tuple((v is None, "" if v is None else str(v + 0.0 if isinstance(v, float) else v)) for v in r)


@pytest.fixture(scope="module")
def rows():
    return generate(6000, seed=11)


@pytest.fixture(scope="module")
def czn(tmp_path_factory, rows):
    p = str(tmp_path_factory.mktemp("czn") / "events.czn")
    write_table(p, SCHEMA, rows, WriteOptions(row_group_size=500, bloom_columns=("user_id", "sku")))
    return p


def test_full_roundtrip_preserves_rows_and_order(czn, rows):
    with ColzoneFile(czn) as f:
        assert f.num_rows == len(rows)
        assert f.scan(raw=True).rows == [tuple(r) for r in rows]
        typed = f.scan().rows
    assert typed[0][2] == to_python("date", rows[0][2])


def test_projection_reads_only_needed_columns(czn):
    with ColzoneFile(czn) as f:
        res = f.scan(columns=["amount"])
        assert res.stats.chunks_read == res.stats.row_groups  # one chunk per row group
        assert all(len(r) == 1 for r in res.rows)


def test_time_range_prunes_row_groups(czn, rows):
    lo = rows[1000][1]
    hi = rows[1200][1]
    with ColzoneFile(czn) as f:
        res = f.scan(f"ts BETWEEN {lo} AND {hi}", ["event_id"])
    assert res.stats.pruned_by_stats >= res.stats.row_groups - 3
    want = sorted((r[0],) for r in rows if lo <= r[1] <= hi)
    assert sorted(res.rows) == want


def test_bloom_prunes_point_lookups_without_false_negatives(czn, rows):
    with ColzoneFile(czn) as f:
        for sku in sorted({r[6] for r in rows if r[6]})[:40]:
            res = f.scan(f"sku = '{sku}'", ["event_id"])
            assert sorted(res.rows) == sorted((r[0],) for r in rows if r[6] == sku)
        # in range of every zone map but absent: only the Bloom filter can skip it
        present = {r[6] for r in rows}
        absent = next(f"SKU-{i:05d}" for i in range(2500, 5000) if f"SKU-{i:05d}" not in present)
        res = f.scan(f"sku = '{absent}'")
        assert res.rows == [] and res.stats.pruned_by_stats == 0
        assert res.stats.pruned_by_bloom >= res.stats.row_groups - 1  # allow one false positive
        off = f.scan(f"sku = '{absent}'", use_bloom=False)
        assert off.stats.pruned_by_bloom == 0 and off.stats.scanned == off.stats.row_groups


def test_late_materialisation_stops_after_empty_filter(czn):
    with ColzoneFile(czn) as f:
        # event_type check empties every group, so amount's chunks are never read
        res = f.scan("event_type = 'nope' AND amount > 0")
    assert res.rows == []
    assert res.stats.chunks_read == res.stats.scanned  # only event_type chunks
    assert res.stats.emptied_early == res.stats.scanned


def test_limit_stops_reading(czn):
    with ColzoneFile(czn) as f:
        res = f.scan(limit=3)
        assert len(res.rows) == 3 and res.stats.scanned == 1


def test_count_without_filter_reads_no_chunks(czn, rows):
    with ColzoneFile(czn) as f:
        n, st = f.count()
        assert n == len(rows) and st.chunks_read == 0
        n, _ = f.count("event_type = 'refund'")
        assert n == sum(r[5] == "refund" for r in rows)


def test_differential_against_sqlite_with_nulls(tmp_path):
    rng = random.Random(5)
    schema = Schema((Column("a", "int"), Column("b", "float"), Column("c", "string"), Column("d", "date")))
    data = []
    for _ in range(3000):
        data.append(
            [
                rng.choice([None, rng.randint(-50, 50)]),
                rng.choice([None, round(rng.uniform(-5, 5), 1)]),
                rng.choice([None, "", "x", "y", "zz", "é"]) if rng.random() < 0.9 else None,
                rng.choice([None, 19000 + rng.randint(0, 40)]),
            ]
        )
    data = [[None if v == "" else v for v in r] for r in data]  # CSV semantics: empty == NULL
    p = str(tmp_path / "t.czn")
    write_table(p, schema, data, WriteOptions(row_group_size=128, sort_by=("d",), bloom_columns=("a", "c")))
    oracle = SqliteOracle(schema, data)
    wheres = [
        "a = 3", "a != 3", "a < -40", "b >= 4.5", "b BETWEEN -0.5 AND 0.5", "c IN ('x', 'zz')",
        "c NOT IN ('x')", "a IS NULL AND b IS NOT NULL", "d >= '2022-01-30'", "d < '2022-01-05' AND c = 'é'",
        "a = 2.5", "a > 10 AND a < 12 AND b IS NULL", "c > 'x'", "d = '2030-01-01'",
    ]
    with ColzoneFile(p) as f:
        for w in wheres:
            conds = parse_where(w, schema)
            assert sorted(f.scan(conds).rows, key=key) == sorted(oracle.query(conds), key=key), w


def test_sort_by_clusters_and_puts_nulls_first(tmp_path):
    schema = Schema((Column("k", "int"),))
    data = [[v] for v in [5, None, 3, None, 9, 1]]
    p = str(tmp_path / "s.czn")
    write_table(p, schema, data, WriteOptions(row_group_size=2, sort_by=("k",)))
    with ColzoneFile(p) as f:
        assert [r[0] for r in f.scan().rows] == [None, None, 1, 3, 5, 9]
        assert f.scan("k IS NULL").stats.scanned == 1


def test_bitflip_is_caught_by_crc(czn, tmp_path):
    data = bytearray(open(czn, "rb").read())
    data[100] ^= 0x01
    bad = tmp_path / "bad.czn"
    bad.write_bytes(bytes(data))
    with ColzoneFile(str(bad)) as f:
        with pytest.raises(CorruptFile, match="CRC"):
            f.scan()


def test_truncated_and_garbage_files_rejected(czn, tmp_path):
    data = open(czn, "rb").read()
    for name, blob in [("trunc", data[:-5]), ("tiny", b"CZN1"), ("junk", b"x" * 100), ("nofooter", data[:4] + b"\0" * 20 + data[-8:])]:
        p = tmp_path / name
        p.write_bytes(blob)
        with pytest.raises(CorruptFile):
            ColzoneFile(str(p))


def test_failed_write_leaves_no_partial_file(tmp_path):
    p = tmp_path / "out.czn"
    with pytest.raises(InputError):
        write_table(str(p), SCHEMA, [[1, 2, 3]])
    assert not p.exists()
    assert [x for x in os.listdir(tmp_path)] == []


def test_bloom_false_positive_rate_is_near_target():
    bf = Bloom.for_capacity(5000, 0.01)
    for i in range(5000):
        bf.add(canonical("int", i))
    assert all(bf.might_contain(canonical("int", i)) for i in range(5000))
    fp = sum(bf.might_contain(canonical("int", i)) for i in range(10**6, 10**6 + 20000)) / 20000
    assert fp < 0.02
    assert Bloom.from_bytes(bf.to_bytes()).bits == bf.bits


def test_canonical_keys_match_across_literal_types():
    assert canonical("int", 5) == canonical("int", 5.0)
    assert canonical("int", 5.5) is None
    assert canonical("float", -0.0) == canonical("float", 0.0)
