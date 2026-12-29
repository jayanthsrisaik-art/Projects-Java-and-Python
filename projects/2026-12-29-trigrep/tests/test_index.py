import os

import pytest

from trigrep import index as ix
from trigrep.query import trigrams_of


def write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def paths_by_trigram(idx):
    return {t: sorted(idx.docs[i].path for i in ids) for t, ids in idx.postings.items()}


def test_build_skips_binary_large_ignored_and_symlinks(tmp_path):
    write(tmp_path, "a.py", "def Hello(): pass\n")
    write(tmp_path, "sub/b.txt", "hello world")
    (tmp_path / "bin.dat").write_bytes(b"abc\x00def")
    (tmp_path / "latin1.txt").write_bytes("caf\xe9".encode("latin-1"))
    write(tmp_path, "big.txt", "x" * 2000)
    write(tmp_path, "node_modules/dep.js", "hello")
    write(tmp_path, ".git/config", "hello")
    os.symlink(tmp_path / "a.py", tmp_path / "link.py")
    idx = ix.build(tmp_path, max_bytes=1000)
    assert [d.path for d in idx.docs] == ["a.py", "sub/b.txt"]
    assert idx.skipped == {"binary": 1, "not_utf8": 1, "too_large": 1}
    # postings are over folded text
    assert paths_by_trigram(idx)["hel"] == ["a.py", "sub/b.txt"]
    assert "Hel" not in idx.postings


def test_save_load_roundtrip_and_large_doc_ids(tmp_path):
    idx = ix.Index(str(tmp_path), [ix.Doc(f"f{i}", 1, 1) for i in range(300000)],
                   {"abc": [0, 127, 128, 16384, 299999], "ßüé": [5]})
    out = tmp_path / "x.tgi"
    ix.save(idx, out)
    back = ix.load(out)
    assert back.postings == idx.postings
    assert len(back.docs) == 300000


def test_corruption_is_detected(tmp_path):
    write(tmp_path / "r", "a.txt", "some text here")
    out = tmp_path / "x.tgi"
    ix.save(ix.build(tmp_path / "r"), out)
    data = bytearray(out.read_bytes())
    data[len(data) // 2] ^= 0xFF
    out.write_bytes(bytes(data))
    with pytest.raises(ix.CorruptIndex):
        ix.load(out)
    out.write_bytes(b"nope")
    with pytest.raises(ix.CorruptIndex):
        ix.load(out)


def test_save_refuses_unsorted_postings(tmp_path):
    idx = ix.Index(str(tmp_path), [ix.Doc("a", 1, 1), ix.Doc("b", 1, 1)], {"abc": [1, 0]})
    with pytest.raises(ValueError):
        ix.save(idx, tmp_path / "x.tgi")


def test_incremental_update_equals_fresh_build(tmp_path):
    root = tmp_path / "r"
    for i in range(20):
        write(root, f"d{i % 3}/f{i:02d}.txt", f"file {i} alpha{i} common text")
    idx = ix.build(root)
    # modify, delete, add, and turn one file binary
    os.utime(write(root, "d0/f00.txt", "now says gamma instead"), ns=(1, 1))
    (root / "d1" / "f01.txt").unlink()
    write(root, "d9/new.txt", "brand new delta file")
    (root / "d2" / "f02.txt").write_bytes(b"\x00binary")
    updated, report = ix.update(idx)
    fresh = ix.build(root)
    assert sorted(d.path for d in updated.docs) == sorted(d.path for d in fresh.docs)
    assert paths_by_trigram(updated) == paths_by_trigram(fresh)
    assert (report.changed, report.added, report.removed) == (1, 1, 2)
    assert report.files_read == 3  # only changed/new/binary files were read
    assert updated.skipped == {"binary": 1}
    for ids in updated.postings.values():
        assert ids == sorted(ids)


def test_doc_trigrams_match_helper():
    assert ix.doc_trigrams("AbCd") == set(trigrams_of("abcd"))
