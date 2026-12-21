"""On-disk layout, writer and reader.

    "CZN1" | chunk payloads and Bloom blocks ... | footer JSON | u32 footer length | "CZN1"

The footer holds the schema and, for every row group and column, the chunk's
offset/length/CRC32, encoding, codec, null count, min/max (the zone map) and
an optional Bloom block reference. Readers fetch the footer first and then only
the byte ranges they need.
"""

from __future__ import annotations

import csv
import json
import os
import struct
import tempfile
import zlib
from dataclasses import dataclass, field
from typing import Iterable, Iterator

from . import __version__
from .bloom import Bloom, canonical
from .encodings import CorruptChunk, decode_chunk, encode_chunk
from .predicate import ChunkStats, Cond, bloom_may_match, parse_where, row_test, stats_may_match
from .schema import Schema, format_value, parse_value, to_python

MAGIC = b"CZN1"
FORMAT_VERSION = 1


class CorruptFile(ValueError):
    pass


class InputError(ValueError):
    pass


# ====================================================================== input
def read_csv(path: str, schema: Schema) -> Iterator[list]:
    """Yield typed rows; raises InputError with a line number on the first bad value."""
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            raise InputError(f"{path}: empty file") from None
        if sorted(header) != sorted(schema.names) or len(header) != len(schema.names):
            raise InputError(f"{path}: header {header} does not match schema columns {schema.names}")
        order = [header.index(n) for n in schema.names]
        types = [c.type for c in schema.columns]
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise InputError(f"{path}:{reader.line_num}: expected {len(header)} fields, got {len(row)}")
            try:
                yield [parse_value(t, row[j]) for t, j in zip(types, order)]
            except ValueError as exc:
                raise InputError(f"{path}:{reader.line_num}: {exc}") from exc


# ====================================================================== writer
@dataclass
class WriteOptions:
    row_group_size: int = 10_000
    sort_by: tuple[str, ...] = ()
    bloom_columns: tuple[str, ...] = ()
    bloom_fpp: float = 0.01
    encodings: tuple[str, ...] | None = None  # restrict chooser (e.g. ("PLAIN",) for ablation)
    compress: bool = True
    stats: bool = True  # write zone maps (disable for the no-stats baseline)


def _sort_key(idx: int):
    # NULLs first, then values; tuple keeps None away from comparisons.
    return lambda r: (r[idx] is not None, r[idx] if r[idx] is not None else 0)


def write_table(path: str, schema: Schema, rows: Iterable[list], opts: WriteOptions | None = None) -> dict:
    opts = opts or WriteOptions()
    if opts.row_group_size < 1:
        raise ValueError("row_group_size must be >= 1")
    for name in (*opts.sort_by, *opts.bloom_columns):
        schema.column(name)
    if opts.sort_by:
        rows = list(rows)
        for name in reversed(opts.sort_by):
            rows.sort(key=_sort_key(schema.index(name)))
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".colzone-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            footer = _write_body(fh, schema, rows, opts)
            blob = json.dumps(footer, separators=(",", ":"), allow_nan=False).encode()
            fh.write(blob)
            fh.write(struct.pack("<I", len(blob)))
            fh.write(MAGIC)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return footer


def _write_body(fh, schema: Schema, rows: Iterable[list], opts: WriteOptions) -> dict:
    fh.write(MAGIC)
    offset = len(MAGIC)
    groups = []
    total = 0
    ncols = len(schema.columns)
    bloom_idx = {schema.index(n) for n in opts.bloom_columns}
    batch: list[list] = []

    def flush():
        nonlocal offset
        cols_meta = []
        for ci, col in enumerate(schema.columns):
            vals = [r[ci] for r in batch]
            payload, enc, codec, raw = encode_chunk(col.type, vals, opts.encodings, opts.compress)
            fh.write(payload)
            nn = [v for v in vals if v is not None]
            meta = {
                "offset": offset,
                "length": len(payload),
                "crc32": zlib.crc32(payload),
                "encoding": enc,
                "codec": codec,
                "raw": raw,
                "nulls": len(vals) - len(nn),
                "min": (min(nn) if nn else None) if opts.stats else None,
                "max": (max(nn) if nn else None) if opts.stats else None,
                "bloom": None,
            }
            offset += len(payload)
            if ci in bloom_idx and nn:
                distinct = set(nn)
                bf = Bloom.for_capacity(len(distinct), opts.bloom_fpp)
                for v in distinct:
                    bf.add(canonical(col.type, v))
                blob = bf.to_bytes()
                fh.write(blob)
                meta["bloom"] = {"offset": offset, "length": len(blob), "crc32": zlib.crc32(blob)}
                offset += len(blob)
            cols_meta.append(meta)
        groups.append({"rows": len(batch), "columns": cols_meta})

    for r in rows:
        if len(r) != ncols:
            raise InputError(f"row has {len(r)} values, schema has {ncols}")
        batch.append(r)
        total += 1
        if len(batch) == opts.row_group_size:
            flush()
            batch = []
    if batch:
        flush()
    return {
        "format": "colzone",
        "version": FORMAT_VERSION,
        "created_by": f"colzone {__version__}",
        "schema": schema.to_json(),
        "rows": total,
        "sorted_by": list(opts.sort_by),
        "has_stats": opts.stats,
        "row_groups": groups,
    }


# ====================================================================== reader
@dataclass
class ScanStats:
    row_groups: int = 0
    pruned_by_stats: int = 0
    pruned_by_bloom: int = 0
    emptied_early: int = 0  # row groups dropped after reading only some filter columns
    scanned: int = 0
    chunks_read: int = 0
    blooms_read: int = 0
    bytes_read: int = 0
    rows_matched: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class ScanResult:
    columns: list[str]
    rows: list[tuple]
    stats: ScanStats = field(default_factory=ScanStats)


class ColzoneFile:
    def __init__(self, path: str):
        self.path = path
        self._fh = open(path, "rb")
        self.bytes_read = 0
        try:
            self._load_footer()
        except BaseException:
            self._fh.close()
            raise

    # -- context manager
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        self._fh.close()

    def _read_at(self, offset: int, length: int) -> bytes:
        self._fh.seek(offset)
        data = self._fh.read(length)
        self.bytes_read += len(data)
        if len(data) != length:
            raise CorruptFile(f"short read at {offset} (+{length})")
        return data

    def _load_footer(self) -> None:
        size = os.fstat(self._fh.fileno()).st_size
        if size < 12:
            raise CorruptFile("file too small to be colzone")
        if self._read_at(0, 4) != MAGIC:
            raise CorruptFile("bad leading magic")
        tail = self._read_at(size - 8, 8)
        if tail[4:] != MAGIC:
            raise CorruptFile("bad trailing magic (truncated file?)")
        (flen,) = struct.unpack("<I", tail[:4])
        if flen > size - 12:
            raise CorruptFile("footer length out of range")
        self.data_end = size - 8 - flen
        try:
            footer = json.loads(self._read_at(self.data_end, flen))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CorruptFile(f"footer is not valid JSON: {exc}") from exc
        if footer.get("format") != "colzone" or footer.get("version") != FORMAT_VERSION:
            raise CorruptFile("unsupported format/version")
        self.footer = footer
        self.schema = Schema.from_json(footer["schema"])
        n = 0
        for g in footer["row_groups"]:
            if len(g["columns"]) != len(self.schema.columns):
                raise CorruptFile("row group column count mismatch")
            for m in g["columns"]:
                for ref in (m, m["bloom"]) if m["bloom"] else (m,):
                    if ref["offset"] < 4 or ref["offset"] + ref["length"] > self.data_end:
                        raise CorruptFile("chunk reference outside data area")
            n += g["rows"]
        if n != footer["rows"]:
            raise CorruptFile("row counts do not add up")

    @property
    def num_rows(self) -> int:
        return self.footer["rows"]

    def _chunk(self, gi: int, ci: int, st: ScanStats) -> list:
        g = self.footer["row_groups"][gi]
        m = g["columns"][ci]
        before = self.bytes_read
        payload = self._read_at(m["offset"], m["length"])
        st.bytes_read += self.bytes_read - before
        st.chunks_read += 1
        if zlib.crc32(payload) != m["crc32"]:
            raise CorruptFile(f"CRC mismatch in row group {gi}, column {self.schema.columns[ci].name}")
        try:
            return decode_chunk(self.schema.columns[ci].type, payload, m["encoding"], m["codec"], g["rows"])
        except CorruptChunk as exc:
            raise CorruptFile(f"row group {gi}, column {self.schema.columns[ci].name}: {exc}") from exc

    def _bloom(self, gi: int, ci: int, st: ScanStats) -> Bloom | None:
        ref = self.footer["row_groups"][gi]["columns"][ci]["bloom"]
        if not ref:
            return None
        before = self.bytes_read
        blob = self._read_at(ref["offset"], ref["length"])
        st.bytes_read += self.bytes_read - before
        st.blooms_read += 1
        if zlib.crc32(blob) != ref["crc32"]:
            raise CorruptFile(f"CRC mismatch in Bloom block, row group {gi}")
        return Bloom.from_bytes(blob)

    def stats_for(self, gi: int, ci: int) -> ChunkStats:
        g = self.footer["row_groups"][gi]
        m = g["columns"][ci]
        return ChunkStats(g["rows"], m["nulls"], m["min"], m["max"])

    # -- pruning
    def _keep_group(self, gi: int, conds: list[Cond], st: ScanStats, use_stats: bool, use_bloom: bool) -> bool:
        if use_stats and self.footer.get("has_stats", True):
            for c in conds:
                ci = self.schema.index(c.column)
                s = self.stats_for(gi, ci)
                if c.op not in ("is_null", "not_null") and s.rows - s.nulls > 0 and s.min is None:
                    continue  # no zone map recorded
                if not stats_may_match(c, s):
                    st.pruned_by_stats += 1
                    return False
        if use_bloom:
            for c in conds:
                if c.op not in ("=", "in"):
                    continue
                ci = self.schema.index(c.column)
                if not self.footer["row_groups"][gi]["columns"][ci]["bloom"]:
                    continue
                s = self.stats_for(gi, ci)
                if s.min is None:
                    s = ChunkStats(s.rows, s.nulls, float("-inf"), float("inf"))
                bf = self._bloom(gi, ci, st)
                if not bloom_may_match(c, self.schema.columns[ci].type, bf, s):
                    st.pruned_by_bloom += 1
                    return False
        return True

    # -- scanning
    def scan(
        self,
        where: str | list[Cond] | None = None,
        columns: list[str] | None = None,
        limit: int | None = None,
        use_stats: bool = True,
        use_bloom: bool = True,
        raw: bool = False,
    ) -> ScanResult:
        """Return matching rows (projected). `raw=True` keeps dates as day numbers."""
        conds = parse_where(where, self.schema) if isinstance(where, (str, type(None))) else list(where)
        cols = list(columns) if columns else self.schema.names
        proj = [self.schema.index(c) for c in cols]
        st = ScanStats(row_groups=len(self.footer["row_groups"]))
        st.bytes_read = 0
        out: list[tuple] = []
        # Filter columns in the order given; tests are grouped per column.
        filter_cols: list[int] = []
        for c in conds:
            ci = self.schema.index(c.column)
            if ci not in filter_cols:
                filter_cols.append(ci)
        tests = {ci: [row_test(c) for c in conds if self.schema.index(c.column) == ci] for ci in filter_cols}
        types = [self.schema.columns[ci].type for ci in proj]
        for gi, g in enumerate(self.footer["row_groups"]):
            if limit is not None and len(out) >= limit:
                break
            if conds and not self._keep_group(gi, conds, st, use_stats, use_bloom):
                continue
            decoded: dict[int, list] = {}
            alive = list(range(g["rows"]))
            for ci in filter_cols:
                vals = decoded[ci] = self._chunk(gi, ci, st)
                for t in tests[ci]:
                    alive = [i for i in alive if t(vals[i])]
                if not alive:
                    break
            if not alive:
                if len(decoded) < len(filter_cols):
                    st.emptied_early += 1
                st.scanned += 1
                continue
            st.scanned += 1
            for ci in proj:
                if ci not in decoded:
                    decoded[ci] = self._chunk(gi, ci, st)
            if limit is not None:
                alive = alive[: limit - len(out)]
            colvals = [decoded[ci] for ci in proj]
            if raw:
                out.extend(tuple(cv[i] for cv in colvals) for i in alive)
            else:
                out.extend(tuple(to_python(t, cv[i]) for t, cv in zip(types, colvals)) for i in alive)
        st.rows_matched = len(out)
        return ScanResult(cols, out, st)

    def count(self, where: str | None = None, **kw) -> tuple[int, ScanStats]:
        conds = parse_where(where, self.schema) if isinstance(where, (str, type(None))) else list(where)
        if not conds:
            return self.num_rows, ScanStats(row_groups=len(self.footer["row_groups"]))
        first = conds[0].column
        res = self.scan(conds, columns=[first], **kw)
        return len(res.rows), res.stats

    def inspect(self) -> dict:
        size = os.path.getsize(self.path)
        per_col = {}
        for ci, col in enumerate(self.schema.columns):
            encs: dict[str, int] = {}
            comp = 0
            raw = 0
            bloom = 0
            for g in self.footer["row_groups"]:
                m = g["columns"][ci]
                key = m["encoding"] + ("+zlib" if m["codec"] == "zlib" else "")
                encs[key] = encs.get(key, 0) + 1
                comp += m["length"]
                raw += m["raw"]
                bloom += m["bloom"]["length"] if m["bloom"] else 0
            per_col[col.name] = {
                "type": col.type,
                "encodings": encs,
                "bytes": comp,
                "bytes_before_zlib": raw,
                "bloom_bytes": bloom,
            }
        return {
            "file_bytes": size,
            "rows": self.num_rows,
            "row_groups": len(self.footer["row_groups"]),
            "sorted_by": self.footer["sorted_by"],
            "footer_bytes": size - 8 - self.data_end,
            "columns": per_col,
        }


def write_csv_rows(fh, schema: Schema, columns: list[str], rows: list[tuple]) -> None:
    """Write scan output (already python-typed: dates as ISO strings)."""
    w = csv.writer(fh, lineterminator="\n")
    w.writerow(columns)
    types = [schema.column(c).type for c in columns]
    for r in rows:
        w.writerow(["" if v is None else (v if t == "date" else format_value(t, v)) for t, v in zip(types, r)])
