"""Trigram index: build, incremental update, compact binary file format.

File layout (all integers little-endian)::

    b"TGI1"
    u32  header_len, header (UTF-8 JSON: root, options, docs, skipped)
    u32  n_trigrams
    n_trigrams x { u8 key_len, key (UTF-8), u32 n_postings, u32 posting_bytes }
    postings: for each trigram in dictionary order, doc ids as varint deltas
    u32  CRC-32 of everything above

Documents are identified by their position in ``docs``.  A posting list is the
sorted list of doc ids whose folded text contains the trigram.
"""

from __future__ import annotations

import json
import os
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from .fold import fold

MAGIC = b"TGI1"
DEFAULT_MAX_BYTES = 1 << 20
IGNORED_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache"}


class CorruptIndex(Exception):
    pass


@dataclass
class Doc:
    path: str  # relative to root, "/" separated
    size: int
    mtime_ns: int


@dataclass
class Index:
    root: str
    docs: list[Doc]
    postings: dict[str, list[int]]
    max_bytes: int = DEFAULT_MAX_BYTES
    # Files seen but not indexed (binary, too large, not UTF-8): remembered with
    # their stat so searches and updates do not re-read them until they change.
    skipped_files: dict[str, tuple[int, int, str]] = field(default_factory=dict)

    @property
    def skipped(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for _, _, why in self.skipped_files.values():
            out[why] = out.get(why, 0) + 1
        return dict(sorted(out.items()))

    # ---------------------------------------------------------------- queries
    def doc_ids_with(self, tri: str) -> list[int]:
        return self.postings.get(tri, [])

    def stats(self) -> dict:
        return {
            "docs": len(self.docs),
            "trigrams": len(self.postings),
            "postings": sum(len(p) for p in self.postings.values()),
            "skipped": dict(self.skipped),
        }


# ----------------------------------------------------------------- walking
def read_text(path: Path, max_bytes: int) -> tuple[str | None, str]:
    """Return (text, "") or (None, reason) using the same rules as the indexer."""
    try:
        data = path.read_bytes()
    except OSError:
        return None, "unreadable"
    if len(data) > max_bytes:
        return None, "too_large"
    if b"\x00" in data[:8192]:
        return None, "binary"
    try:
        return data.decode("utf-8"), ""
    except UnicodeDecodeError:
        return None, "not_utf8"


def walk(root: Path, exclude: set[Path] | None = None):
    """Yield (relative posix path, absolute Path, stat) for regular files, sorted.

    Uses ``os.scandir`` so the stat comes from one ``lstat`` per file; symlinks
    are not followed (a link loop or a link out of the tree is never indexed).
    """
    root = Path(root)
    excluded = {str(p.resolve()) for p in (exclude or set())}
    root_str = str(root)

    def rec(dir_path: str, prefix: str):
        try:
            entries = sorted(os.scandir(dir_path), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                if e.name not in IGNORED_DIRS:
                    yield from rec(e.path, prefix + e.name + "/")
            elif e.is_file(follow_symlinks=False):
                if excluded and e.path in excluded:
                    continue
                yield prefix + e.name, Path(e.path), e.stat(follow_symlinks=False)

    yield from rec(root_str, "")


def doc_trigrams(text: str) -> set[str]:
    f = fold(text)
    return {f[i : i + 3] for i in range(len(f) - 2)}


# ------------------------------------------------------------- build/update
def build(root: str | Path, max_bytes: int = DEFAULT_MAX_BYTES, exclude: set[Path] | None = None) -> Index:
    root = Path(root).resolve()
    docs: list[Doc] = []
    postings: dict[str, list[int]] = {}
    skipped: dict[str, tuple[int, int, str]] = {}
    for rel, p, st in walk(root, exclude):
        text, why = read_text(p, max_bytes)
        if text is None:
            skipped[rel] = (st.st_size, st.st_mtime_ns, why)
            continue
        doc_id = len(docs)
        docs.append(Doc(rel, st.st_size, st.st_mtime_ns))
        for t in doc_trigrams(text):
            postings.setdefault(t, []).append(doc_id)
    return Index(str(root), docs, postings, max_bytes, skipped)


@dataclass
class UpdateReport:
    unchanged: int
    changed: int
    added: int
    removed: int
    files_read: int


def update(index: Index, exclude: set[Path] | None = None) -> tuple[Index, UpdateReport]:
    """Re-index only files whose (size, mtime) changed; drop deleted files.

    Unchanged documents keep their relative order, so posting lists stay sorted
    after remapping ids; changed and new files are appended at the end.
    """
    root = Path(index.root)
    old = {d.path: (i, d) for i, d in enumerate(index.docs)}
    keep_old_ids: list[int] = []
    fresh: list[tuple[str, Path, os.stat_result]] = []
    seen: set[str] = set()
    skipped: dict[str, tuple[int, int, str]] = {}
    for rel, p, st in walk(root, exclude):
        seen.add(rel)
        prev = old.get(rel)
        prev_skip = index.skipped_files.get(rel)
        if prev and prev[1].size == st.st_size and prev[1].mtime_ns == st.st_mtime_ns:
            keep_old_ids.append(prev[0])
        elif prev_skip and prev_skip[:2] == (st.st_size, st.st_mtime_ns):
            skipped[rel] = prev_skip
        else:
            fresh.append((rel, p, st))
    removed = sum(1 for rel in old if rel not in seen)
    keep_old_ids.sort()
    remap = {old_id: new_id for new_id, old_id in enumerate(keep_old_ids)}
    docs = [index.docs[i] for i in keep_old_ids]
    postings: dict[str, list[int]] = {}
    for tri, ids in index.postings.items():
        new_ids = [remap[i] for i in ids if i in remap]
        if new_ids:
            postings[tri] = new_ids
    changed = added = 0
    for rel, p, st in fresh:
        text, why = read_text(p, index.max_bytes)
        if text is None:
            skipped[rel] = (st.st_size, st.st_mtime_ns, why)
            if rel in old:
                removed += 1  # was text, is now binary/too large
            continue
        if rel in old:
            changed += 1
        else:
            added += 1
        doc_id = len(docs)
        docs.append(Doc(rel, st.st_size, st.st_mtime_ns))
        for t in doc_trigrams(text):
            postings.setdefault(t, []).append(doc_id)
    report = UpdateReport(len(keep_old_ids), changed, added, removed, len(fresh))
    return Index(index.root, docs, postings, index.max_bytes, skipped), report


# ------------------------------------------------------------------ varints
def _put_varint(out: bytearray, n: int) -> None:
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def _get_varints(buf: bytes, start: int, count: int) -> list[int]:
    out = []
    pos = start
    prev = 0
    for _ in range(count):
        shift = n = 0
        while True:
            b = buf[pos]
            pos += 1
            n |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
        prev += n
        out.append(prev)
    return out


# --------------------------------------------------------------- save/load
def save(index: Index, path: str | Path) -> int:
    header = {
        "root": index.root,
        "max_bytes": index.max_bytes,
        "skipped": {k: list(v) for k, v in sorted(index.skipped_files.items())},
        "docs": [[d.path, d.size, d.mtime_ns] for d in index.docs],
    }
    hbytes = json.dumps(header, separators=(",", ":")).encode()
    out = bytearray(MAGIC)
    out += struct.pack("<I", len(hbytes)) + hbytes
    keys = sorted(index.postings)
    out += struct.pack("<I", len(keys))
    blobs = []
    for k in keys:
        ids = index.postings[k]
        blob = bytearray()
        prev = 0
        for i in ids:
            if i < prev:
                raise ValueError(f"posting list for {k!r} is not sorted")
            _put_varint(blob, i - prev)
            prev = i
        kb = k.encode("utf-8")
        out += struct.pack("<B", len(kb)) + kb + struct.pack("<II", len(ids), len(blob))
        blobs.append(blob)
    for blob in blobs:
        out += blob
    out += struct.pack("<I", zlib.crc32(out))
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(out)
    os.replace(tmp, path)  # atomic: readers never see a half-written index
    return len(out)


def load(path: str | Path) -> Index:
    buf = Path(path).read_bytes()
    if len(buf) < 12 or buf[:4] != MAGIC:
        raise CorruptIndex("not a trigrep index")
    (crc,) = struct.unpack_from("<I", buf, len(buf) - 4)
    if zlib.crc32(buf[:-4]) != crc:
        raise CorruptIndex("checksum mismatch")
    pos = 4
    (hlen,) = struct.unpack_from("<I", buf, pos)
    pos += 4
    header = json.loads(buf[pos : pos + hlen])
    pos += hlen
    (n,) = struct.unpack_from("<I", buf, pos)
    pos += 4
    entries = []
    for _ in range(n):
        klen = buf[pos]
        key = buf[pos + 1 : pos + 1 + klen].decode("utf-8")
        pos += 1 + klen
        cnt, nbytes = struct.unpack_from("<II", buf, pos)
        pos += 8
        entries.append((key, cnt, nbytes))
    postings = {}
    for key, cnt, nbytes in entries:
        postings[key] = _get_varints(buf, pos, cnt)
        pos += nbytes
    if pos != len(buf) - 4:
        raise CorruptIndex("trailing bytes")
    docs = [Doc(p, s, m) for p, s, m in header["docs"]]
    skipped = {k: tuple(v) for k, v in header["skipped"].items()}
    return Index(header["root"], docs, postings, header["max_bytes"], skipped)
