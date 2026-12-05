"""Command line interface: python -m chunkwise <command> ..."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .chunkers import ChunkerConfig, build_chunks
from .corpus import load_corpus, make_corpus, write_corpus
from .evaluate import BUDGETS, Index, benchmark, run
from .report import render_benchmark

SPLIT_SEEDS = {"dev": 1, "test": 2}


def _cfg(args) -> ChunkerConfig:
    return ChunkerConfig(args.method, args.size, args.overlap, args.crumbs)


def _add_chunker_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--method", choices=["fixed", "recursive", "structure"], default="structure")
    p.add_argument("--size", type=int, default=128, help="max words per chunk body")
    p.add_argument("--overlap", type=int, default=0, help="word overlap (fixed only)")
    p.add_argument("--crumbs", action="store_true", help="prefix each chunk with its heading path")


def _load(args):
    if args.corpus:
        return load_corpus(Path(args.corpus))
    return make_corpus(args.split, SPLIT_SEEDS[args.split], args.docs)


def _add_corpus_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--corpus", help="directory with *.md and questions.jsonl (default: generate)")
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--docs", type=int, default=12)


def cmd_generate(args) -> int:
    docs, qs = make_corpus(args.split, SPLIT_SEEDS[args.split], args.docs)
    write_corpus(Path(args.out), docs, qs)
    print(f"wrote {len(docs)} documents and {len(qs)} questions to {args.out}")
    return 0


def cmd_chunk(args) -> int:
    path = Path(args.file)
    chunks = build_chunks(path.stem, path.read_text(encoding="utf-8"), _cfg(args))
    if args.json:
        print(json.dumps([
            {"id": c.chunk_id, "tokens": c.n_tokens, "spans": c.spans, "prefix": c.prefix, "body": c.body}
            for c in chunks
        ], indent=2))
    else:
        for c in chunks:
            print(f"=== {c.chunk_id}  tokens={c.n_tokens}  spans={c.spans}")
            print(c.text)
    return 0


def cmd_eval(args) -> int:
    docs, qs = _load(args)
    if not qs:
        print("no questions.jsonl in corpus", file=sys.stderr)
        return 2
    print(json.dumps(run(docs, qs, _cfg(args)), indent=2))
    return 0


def cmd_benchmark(args) -> int:
    dev = make_corpus("dev", SPLIT_SEEDS["dev"], args.docs)
    test = make_corpus("test", SPLIT_SEEDS["test"], args.docs)
    result = benchmark(dev, test)
    md = render_benchmark(result, n_docs=args.docs, n_dev=len(dev[1]), n_test=len(test[1]))
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
        Path(args.out).with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    print(md)
    return 0


def cmd_ask(args) -> int:
    from .llm import answer_claude, answer_mock, format_context

    docs, _ = _load(args)
    index = Index(docs, _cfg(args))
    packed = index.pack(index.search(args.question), args.budget)
    if args.show_context:
        print(format_context(packed))
        print("---")
    ans = answer_claude(args.question, packed) if args.llm == "claude" else answer_mock(args.question, packed, docs)
    print(json.dumps({"answer": ans.text, "chunk": ans.chunk_id, "mode": ans.mode,
                      "context_chunks": [c.chunk_id for c in packed],
                      "context_tokens": sum(c.n_tokens for c in packed)}, indent=2))
    return 0


def cmd_answer_eval(args) -> int:
    """End-to-end answer accuracy on a question set: gold answer string in the reply."""
    from .llm import answer_claude, answer_mock

    docs, qs = _load(args)
    qs = qs[: args.limit] if args.limit else qs
    index = Index(docs, _cfg(args))
    rows, correct = [], 0
    for q in qs:
        packed = index.pack(index.search(q.question), args.budget)
        ans = answer_claude(q.question, packed) if args.llm == "claude" else answer_mock(q.question, packed, docs)
        ok = q.answer.lower() in ans.text.lower()
        correct += ok
        rows.append({"qid": q.qid, "question": q.question, "gold": q.answer, "answer": ans.text, "correct": ok})
    out = {"mode": args.llm, "chunker": index.cfg.describe(), "budget": args.budget,
           "n": len(qs), "accuracy": round(correct / len(qs), 3) if qs else None, "rows": rows}
    print(json.dumps(out, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="chunkwise", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic corpus with questions")
    g.add_argument("--split", choices=["dev", "test"], default="dev")
    g.add_argument("--docs", type=int, default=12)
    g.add_argument("--out", required=True)
    g.set_defaults(func=cmd_generate)

    c = sub.add_parser("chunk", help="chunk one Markdown file and print the chunks")
    c.add_argument("file")
    _add_chunker_args(c)
    c.add_argument("--json", action="store_true")
    c.set_defaults(func=cmd_chunk)

    e = sub.add_parser("eval", help="evaluate one chunker on a corpus")
    _add_corpus_args(e)
    _add_chunker_args(e)
    e.set_defaults(func=cmd_eval)

    b = sub.add_parser("benchmark", help="tune sizes on dev, report all strategies on test")
    b.add_argument("--docs", type=int, default=12)
    b.add_argument("--out", help="write Markdown report (and .json next to it)")
    b.set_defaults(func=cmd_benchmark)

    a = sub.add_parser("ask", help="retrieve, pack and answer one question")
    a.add_argument("question")
    _add_corpus_args(a)
    _add_chunker_args(a)
    a.add_argument("--budget", type=int, default=400)
    a.add_argument("--llm", choices=["mock", "claude"], default="mock")
    a.add_argument("--show-context", action="store_true")
    a.set_defaults(func=cmd_ask)

    ae = sub.add_parser("answer-eval", help="answer accuracy on the corpus questions")
    _add_corpus_args(ae)
    _add_chunker_args(ae)
    ae.add_argument("--budget", type=int, default=400)
    ae.add_argument("--llm", choices=["mock", "claude"], default="mock")
    ae.add_argument("--limit", type=int, default=0)
    ae.set_defaults(func=cmd_answer_eval)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
