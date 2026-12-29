import os
import re

import pytest

from trigrep import corpus, index as ix
from trigrep.baseline import literal_query
from trigrep.bench import QUERIES
from trigrep.search import full_scan, search


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    root = corpus.generate(tmp_path_factory.mktemp("c") / "repo", 300, seed=11)
    return root, ix.build(root)


@pytest.mark.parametrize("pattern", QUERIES)
def test_planner_and_baseline_agree_with_full_scan(repo, pattern):
    root, idx = repo
    truth = full_scan(root, pattern)
    res = search(idx, pattern, files_only=True)
    assert res.matched_files == truth
    assert search(idx, pattern, trust_index=True, files_only=True).matched_files == truth
    base = search(idx, pattern, trust_index=True, query=literal_query(pattern), files_only=True)
    assert base.matched_files == truth
    # the planner never verifies more files than the baseline on these queries
    assert res.stats["candidates"] <= base.stats["candidates"]


def test_planner_prunes_alternations_that_the_baseline_cannot(repo):
    _, idx = repo
    res = search(idx, r"UPDATE (ledger|audit) SET", trust_index=True)
    base = search(idx, r"UPDATE (ledger|audit) SET", trust_index=True, query=literal_query(r"UPDATE (ledger|audit) SET"))
    assert res.stats["candidates"] * 5 < base.stats["candidates"]


def test_line_hits_and_ignorecase(tmp_path):
    (tmp_path / "a.txt").write_text("first\nTimeout here\nnothing\ntimeout again timeout\n")
    idx = ix.build(tmp_path)
    res = search(idx, "timeout", ignorecase=True)
    assert [(h.line_no, h.line) for h in res.hits] == [(2, "Timeout here"), (4, "timeout again timeout")]
    assert search(idx, "timeout").stats["matched"] == 1
    assert search(idx, "^nothing$").hits[0].line_no == 3


def test_multiline_spanning_match_is_found(tmp_path):
    (tmp_path / "a.txt").write_text("def foo():\n    return 1\n")
    idx = ix.build(tmp_path)
    res = search(idx, r"foo\(\):\s+return")
    assert res.matched_files == ["a.txt"] and res.hits[0].line_no == 1


def test_stale_index_is_still_correct(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    (root / "a.txt").write_text("old words only")
    (root / "b.txt").write_text("needle in b")
    idx = ix.build(root)
    (root / "a.txt").write_text("now a has the needle too")
    (root / "c.txt").write_text("needle in a new file")
    (root / "b.txt").unlink()
    res = search(idx, "needle")
    assert res.matched_files == ["a.txt", "c.txt"]
    assert res.stats["stale_scanned"] == 2 and res.stats["deleted"] == 1
    # trusting the index skips the stat walk and therefore misses the new text
    assert search(idx, "needle", trust_index=True).matched_files == []


def test_invalid_pattern_raises(tmp_path):
    idx = ix.build(tmp_path)
    with pytest.raises(re.error):
        search(idx, "(unclosed")


def test_index_file_inside_root_is_excluded(tmp_path):
    (tmp_path / "a.txt").write_text("needle")
    out = tmp_path / "trigrep.tgi"
    idx = ix.build(tmp_path, exclude={out})
    ix.save(idx, out)
    os.utime(out)
    res = search(ix.load(out), "needle", exclude={out})
    assert res.stats["stale_scanned"] == 0 and res.matched_files == ["a.txt"]


def test_known_binary_files_are_not_rescanned_until_they_change(tmp_path):
    (tmp_path / "a.txt").write_text("needle")
    (tmp_path / "logo.bin").write_bytes(b"\x00needle")
    idx = ix.build(tmp_path)
    res = search(idx, "needle")
    assert res.matched_files == ["a.txt"] and res.stats["stale_scanned"] == 0
    (tmp_path / "logo.bin").write_text("now plain text with a needle")
    res = search(idx, "needle")
    assert res.matched_files == ["a.txt", "logo.bin"] and res.stats["stale_scanned"] == 1
