"""Writing results and comparing two runs (restatements)."""

from __future__ import annotations

import csv
from pathlib import Path

from .model import BRIDGE_COLUMNS, CATEGORIES, Result

MONEY = {"opening", *CATEGORIES, "fx", "closing", "delta"}


def dollars(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def check_invariants(res: Result) -> list[str]:
    """Return a list of broken invariants (empty means the bridge ties out)."""
    problems = []
    prev_closing = None
    for row in res.bridge:
        moved = row["opening"] + sum(row[c] for c in CATEGORIES) + row["fx"]
        if moved != row["closing"]:
            problems.append(f"{row['month']}: opening + movements + fx != closing")
        if prev_closing is not None and row["opening"] != prev_closing:
            problems.append(f"{row['month']}: opening != previous closing")
        prev_closing = row["closing"]
        mv = [m for m in res.movements if m[0] == row["month"]]
        if sum(m[6] for m in mv) != row["closing"] or sum(m[3] for m in mv) != row["opening"]:
            problems.append(f"{row['month']}: customer movements do not sum to the bridge")
    for m in res.movements:
        if m[3] + m[4] + m[5] != m[6]:
            problems.append(f"{m[0]} {m[1]}: customer row does not tie out")
        if m[2] == "new" and m[3] != 0 or m[2] == "churn" and m[6] != 0:
            problems.append(f"{m[0]} {m[1]}: {m[2]} with wrong opening/closing")
    return problems


def write_outputs(res: Result, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "bridge.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(BRIDGE_COLUMNS)
        for row in res.bridge:
            w.writerow([dollars(row[c]) if c in MONEY else row[c] for c in BRIDGE_COLUMNS])
    with open(out_dir / "customer_movements.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["month", "customer_id", "category", "opening", "delta", "fx", "closing"])
        for m in res.movements:
            w.writerow([m[0], m[1], m[2], *(dollars(v) for v in m[3:])])
    with open(out_dir / "rejects.csv", "w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["row", "event_id", "reason"])
        w.writerows(res.rejects)


def restatement(published: Result, current: Result) -> list[tuple[str, str, int, int]]:
    """Cells of the bridge that changed: (month, column, published, current)."""
    old = {r["month"]: r for r in published.bridge}
    diffs = []
    for row in current.bridge:
        before = old.get(row["month"])
        for col in BRIDGE_COLUMNS[1:]:
            a = before[col] if before else 0
            if a != row[col]:
                diffs.append((row["month"], col, a, row[col]))
    return diffs


def format_bridge(res: Result) -> str:
    cols = BRIDGE_COLUMNS[:-2]
    lines = ["  ".join(f"{c:>12}" for c in cols)]
    for row in res.bridge:
        lines.append("  ".join(
            f"{(dollars(row[c]) if c in MONEY else row[c]):>12}" for c in cols))
    return "\n".join(lines)
