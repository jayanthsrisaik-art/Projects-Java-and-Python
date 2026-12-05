"""Render benchmark results as Markdown."""

from __future__ import annotations

from .evaluate import BUDGETS, SIZES, TUNE_BUDGET


def _pct(x: float) -> str:
    return f"{x:.3f}"


def render_benchmark(result: dict, n_docs: int, n_dev: int, n_test: int) -> str:
    lines = [
        "# chunkwise benchmark",
        "",
        f"Corpus: {n_docs} synthetic operations guides per split; dev seed 1 ({n_dev} questions), "
        f"test seed 2 ({n_test} questions) with different product names. Retrieval: BM25 over chunk text. "
        f"Chunk size picked per strategy on dev from {list(SIZES)} words by offline-reader accuracy at a "
        f"{TUNE_BUDGET}-word budget; everything below the tuning table is the test split.",
        "",
        "## Test split, equal context budget",
        "",
        "`hit@B`: the packed context (ranked chunks, greedy, at most B words) contains the full evidence span. "
        "`ctx@B`: ... and that chunk's text also names the product and component. "
        "`reader@B`: the offline extractive reader picks a line that overlaps the evidence span and contains the gold answer.",
        "",
        "| strategy | size | chunks | mean words | " + " | ".join(f"hit@{b}" for b in BUDGETS)
        + " | " + " | ".join(f"ctx@{b}" for b in BUDGETS) + " | " + " | ".join(f"reader@{b}" for b in BUDGETS) + " |",
        "|---|---|---|---|" + "---|" * (3 * len(BUDGETS)),
    ]
    for r in result["test"]:
        cells = [r["name"], str(r["size"]) + (f" (ov {r['overlap']})" if r["overlap"] else ""),
                 str(r["n_chunks"]), str(r["mean_chunk_tokens"])]
        cells += [_pct(r["hit"][b]) for b in BUDGETS]
        cells += [_pct(r["contextual"][b]) for b in BUDGETS]
        cells += [_pct(r["reader"][b]) for b in BUDGETS]
        lines.append("| " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Test split, fixed number of chunks (not budget-normalised)",
        "",
        "| strategy | size | recall@1 | recall@3 | recall@5 | MRR@10 |",
        "|---|---|---|---|---|---|",
    ]
    for r in result["test"]:
        lines.append(f"| {r['name']} | {r['size']} | {_pct(r['recall'][1])} | {_pct(r['recall'][3])} | "
                     f"{_pct(r['recall'][5])} | {_pct(r['mrr@10'])} |")
    kinds = sorted(result["test"][0]["by_kind"])
    lines += [
        "",
        "## Test split by question type (hit@400 / reader@400)",
        "",
        "| strategy | " + " | ".join(f"{k} (n={result['test'][0]['by_kind'][k]['n']})" for k in kinds) + " |",
        "|---|" + "---|" * len(kinds),
    ]
    for r in result["test"]:
        lines.append("| " + r["name"] + " | " + " | ".join(
            f"{_pct(r['by_kind'][k]['hit@400'])} / {_pct(r['by_kind'][k]['reader@400'])}" for k in kinds) + " |")
    lines += [
        "",
        "## Dev tuning (reader@400 / hit@400 per size)",
        "",
        "| strategy | " + " | ".join(str(s) for s in SIZES) + " |",
        "|---|" + "---|" * len(SIZES),
    ]
    by_name: dict[str, dict[int, dict]] = {}
    for r in result["tuning"]:
        by_name.setdefault(r["name"], {})[r["size"]] = r
    for name, rows in by_name.items():
        lines.append(f"| {name} | " + " | ".join(
            f"{_pct(rows[s]['reader'][TUNE_BUDGET])} / {_pct(rows[s]['hit'][TUNE_BUDGET])}" for s in SIZES) + " |")
    lines.append("")
    return "\n".join(lines)
