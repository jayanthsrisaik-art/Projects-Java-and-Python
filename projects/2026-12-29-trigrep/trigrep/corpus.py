"""Deterministic synthetic source-code corpus for tests and benchmarks.

Files look like a small polyglot service repo (Python, TypeScript, Go, SQL,
Markdown): identifiers drawn from a Zipf-like vocabulary, comments with
TODO/FIXME notes, config keys, UUIDs, HTTP routes and error messages.  It is
generated, so benchmarks need no downloads and every run is reproducible.
"""

from __future__ import annotations

import random
import uuid
from pathlib import Path

NOUNS = ["user", "order", "invoice", "payment", "session", "token", "cart", "item", "account",
         "report", "event", "queue", "worker", "retry", "cache", "ledger", "refund", "shipment",
         "address", "profile", "webhook", "tenant", "quota", "schedule", "audit", "metric",
         "deadline", "coupon", "inventory", "warehouse", "carrier", "subscription", "plan",
         "invoice_line", "price", "currency", "discount", "batch", "export", "import_job"]
VERBS = ["get", "create", "update", "delete", "list", "fetch", "sync", "validate", "parse",
         "render", "compute", "apply", "cancel", "refresh", "retry", "flush", "enqueue", "load",
         "store", "merge", "split", "notify", "reconcile", "archive"]
ERRORS = ["connection reset by peer", "deadline exceeded", "permission denied", "not found",
          "invalid argument", "rate limited", "checksum mismatch", "timeout waiting for lock",
          "duplicate key value violates unique constraint", "Deprecated: use v2 endpoint"]


def _zipf_choice(rng: random.Random, items: list[str], s: float = 1.1) -> str:
    weights = [1 / (i + 1) ** s for i in range(len(items))]
    return rng.choices(items, weights)[0]


def _ident(rng: random.Random) -> str:
    return f"{_zipf_choice(rng, VERBS)}_{_zipf_choice(rng, NOUNS)}"


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.title() for w in rest)


def _python_file(rng: random.Random) -> str:
    lines = [f"import {rng.choice(['os', 'sys', 'json', 'time', 'logging', 're'])}", ""]
    for _ in range(rng.randint(3, 9)):
        fn = _ident(rng)
        arg = _zipf_choice(rng, NOUNS)
        lines.append(f"def {fn}({arg}_id, retry_count={rng.randint(0, 5)}):")
        if rng.random() < 0.15:
            lines.append(f"    # TODO({rng.choice(['ana', 'li', 'sam'])}): handle {_zipf_choice(rng, NOUNS)} edge case")
        if rng.random() < 0.05:
            lines.append("    # FIXME: this leaks a file handle")
        lines.append(f"    {arg} = repo.{_ident(rng)}({arg}_id)")
        if rng.random() < 0.3:
            lines.append(f"    if {arg} is None:")
            lines.append(f"        raise ValueError(\"{rng.choice(ERRORS)}\")")
        if rng.random() < 0.1:
            lines.append(f"    request_id = \"{uuid.UUID(int=rng.getrandbits(128))}\"")
        lines.append(f"    return {_ident(rng)}({arg}, timeout_ms={rng.choice([100, 250, 500, 1000, 3000])})")
        lines.append("")
    return "\n".join(lines)


def _ts_file(rng: random.Random) -> str:
    lines = [f"import {{ {_camel(_ident(rng))} }} from \"./{_zipf_choice(rng, NOUNS)}\";", ""]
    for _ in range(rng.randint(3, 8)):
        fn = _camel(_ident(rng))
        noun = _zipf_choice(rng, NOUNS)
        lines.append(f"export async function {fn}({noun}Id: string): Promise<{noun.title()}> {{")
        lines.append(f"  const res = await fetch(`/api/v{rng.choice([1, 1, 2])}/{noun}s/${{{noun}Id}}`);")
        if rng.random() < 0.3:
            lines.append(f"  if (!res.ok) throw new Error(\"{rng.choice(ERRORS)}\");")
        if rng.random() < 0.12:
            lines.append("  // TODO: add retry with backoff")
        lines.append(f"  console.log(\"{fn} took\", Date.now() - start);" if rng.random() < 0.2 else "  return res.json();")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def _go_file(rng: random.Random) -> str:
    lines = [f"package {_zipf_choice(rng, NOUNS)}", "", "import (\n\t\"context\"\n\t\"errors\"\n)", ""]
    for _ in range(rng.randint(2, 7)):
        fn = "".join(w.title() for w in _ident(rng).split("_"))
        lines.append(f"func {fn}(ctx context.Context, id int64) error {{")
        if rng.random() < 0.4:
            lines.append(f"\treturn errors.New(\"{rng.choice(ERRORS)}\")")
        else:
            lines.append(f"\tif err := db.ExecContext(ctx, \"UPDATE {_zipf_choice(rng, NOUNS)} SET status = $1 WHERE id = $2\", id); err != nil {{")
            lines.append("\t\treturn err")
            lines.append("\t}")
            lines.append("\treturn nil")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def _sql_file(rng: random.Random) -> str:
    t = _zipf_choice(rng, NOUNS)
    lines = [f"CREATE TABLE {t} (", "  id BIGINT PRIMARY KEY,"]
    for _ in range(rng.randint(2, 6)):
        lines.append(f"  {_zipf_choice(rng, NOUNS)}_id BIGINT REFERENCES {_zipf_choice(rng, NOUNS)}(id),")
    lines.append("  created_at TIMESTAMP NOT NULL DEFAULT now()")
    lines.append(");")
    lines.append(f"SELECT count(*) FROM {t} WHERE created_at > now() - interval '{rng.randint(1, 30)} days';")
    return "\n".join(lines) + "\n"


def _md_file(rng: random.Random) -> str:
    noun = _zipf_choice(rng, NOUNS)
    lines = [f"# {noun.title()} service", "",
             f"The {noun} service calls `{_ident(rng)}` and retries on \"{rng.choice(ERRORS)}\".", ""]
    if rng.random() < 0.3:
        lines.append(f"Set `{noun.upper()}_TIMEOUT_MS={rng.choice([500, 1000, 2000])}` in production.")
    if rng.random() < 0.2:
        lines.append("Straße, café, naïve and Ελληνικά appear in localized strings.")
    return "\n".join(lines) + "\n"


KINDS = [("py", _python_file, 0.4), ("ts", _ts_file, 0.25), ("go", _go_file, 0.15),
         ("sql", _sql_file, 0.1), ("md", _md_file, 0.1)]


def generate(root: str | Path, n_files: int = 500, seed: int = 0) -> Path:
    root = Path(root)
    rng = random.Random(seed)
    for i in range(n_files):
        ext, make, _ = rng.choices(KINDS, [k[2] for k in KINDS])[0]
        sub = root / rng.choice(["api", "core", "jobs", "web", "db", "docs"]) / f"m{i // 100:02d}"
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f"{_zipf_choice(rng, NOUNS)}_{i:05d}.{ext}").write_text(make(rng), encoding="utf-8")
    # A binary file and an oversize file exercise the skip rules.
    (root / "assets").mkdir(exist_ok=True)
    (root / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00" + bytes(rng.getrandbits(8) for _ in range(256)))
    return root
