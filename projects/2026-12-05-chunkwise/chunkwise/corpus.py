"""Seeded synthetic corpus: product operations guides with shared vocabulary.

The failure mode this corpus is built to expose is common in real documentation: many documents
(one per product) and many sections (one per component) reuse the same parameter names and
phrasing, so the words that disambiguate a fact (product and component names) live in headings
far from the fact itself. Each question records the exact character span of its evidence and the
expected answer string, so scoring needs no judgement.
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

PRODUCTS_DEV = ["Orion", "Vega", "Lyra", "Cygnus", "Draco", "Hydra", "Pavo", "Lupus", "Norma", "Ara", "Volans", "Mensa"]
PRODUCTS_TEST = ["Kestrel", "Osprey", "Merlin", "Harrier", "Petrel", "Tern", "Gannet", "Shrike", "Plover", "Avocet", "Dunlin", "Godwit"]

COMPONENTS = [
    ("HTTP gateway", "gateway"),
    ("database pool", "dbpool"),
    ("cache tier", "cache"),
    ("message broker", "broker"),
    ("metrics exporter", "metrics"),
    ("auth service", "auth"),
    ("job scheduler", "scheduler"),
    ("object store", "store"),
    ("search indexer", "indexer"),
    ("mail relay", "relay"),
]

PARAMS = [
    ("timeout_ms", ["ms"], (100, 30000)),
    ("max_retries", [""], (1, 12)),
    ("pool_size", [""], (2, 256)),
    ("buffer_kb", ["KB"], (4, 4096)),
    ("idle_timeout_s", ["s"], (5, 3600)),
    ("max_connections", [""], (10, 5000)),
    ("batch_size", [""], (8, 2048)),
    ("flush_interval_ms", ["ms"], (50, 10000)),
    ("queue_depth", [""], (16, 65536)),
    ("worker_threads", [""], (1, 64)),
    ("backoff_base_ms", ["ms"], (10, 2000)),
    ("tls_handshake_ms", ["ms"], (100, 9000)),
    ("max_payload_kb", ["KB"], (16, 16384)),
    ("health_interval_s", ["s"], (1, 300)),
]

NOTES = [
    "Raise this under sustained load.",
    "Lower values fail faster.",
    "Applies per node.",
    "Reloaded without restart.",
    "Requires a restart to change.",
    "Shared by all tenants.",
    "Tune together with the retry budget.",
    "Set to the vendor recommendation.",
]

FILLER = [
    "The {c} is deployed as a stateless set of replicas behind the internal load balancer.",
    "Operators should review the {c} dashboards after every configuration change.",
    "Changes to the {c} are rolled out region by region to limit the blast radius.",
    "Most incidents involving the {c} are caused by exhausted connection limits.",
    "The {c} writes structured logs that include a request identifier and the caller.",
    "Capacity for the {c} is planned quarterly using the previous peak as a baseline.",
    "During maintenance windows the {c} keeps serving reads while writes are queued.",
    "Alerts for the {c} page the on-call engineer after five minutes of sustained errors.",
    "Configuration for the {c} lives in the shared settings repository.",
    "The {c} exposes a readiness probe that the orchestrator checks before routing traffic.",
]

INTRO = [
    "This guide describes how to operate {p} in production.",
    "It covers configuration defaults, troubleshooting steps and restart procedures for each component.",
    "Values listed here are the shipped defaults; site overrides take precedence.",
    "Read the component sections before changing any setting in {p}.",
]

STEP_POOL = [
    "Check the recent error rate on the {c} dashboard.",
    "Look for configuration changes merged in the last hour.",
    "Compare latency against the previous day at the same time.",
    "Drain one replica and watch whether errors follow it.",
    "Escalate to the owning team if errors persist for fifteen minutes.",
    "Capture a thread dump before restarting anything.",
    "Verify that upstream dependencies report healthy.",
]


@dataclass
class Question:
    qid: str
    doc_id: str
    kind: str  # table | port | step | grace
    question: str
    answer: str
    evidence_start: int
    evidence_end: int
    must_mention: list[str]  # disambiguating names a self-contained chunk should carry


class _Doc:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.pos = 0

    def add(self, text: str) -> tuple[int, int]:
        start = self.pos
        self.parts.append(text)
        self.pos += len(text)
        return start, start + len(text)

    def line(self, text: str = "") -> tuple[int, int]:
        span = self.add(text)
        self.add("\n")
        return span

    def text(self) -> str:
        return "".join(self.parts)


def _value(rng: random.Random, unit: str, lo: int, hi: int) -> str:
    return f"{rng.randint(lo, hi)}{unit}"


def make_document(product: str, rng: random.Random, qprefix: str) -> tuple[str, list[Question]]:
    d = _Doc()
    questions: list[Question] = []
    slug = product.lower()

    def q(kind: str, text: str, answer: str, span: tuple[int, int], comp: str) -> None:
        questions.append(
            Question(f"{qprefix}-{len(questions):03d}", slug, kind, text, answer, span[0], span[1], [product, comp])
        )

    d.line(f"# {product} Operations Guide")
    d.line()
    d.line(" ".join(s.format(p=product) for s in INTRO))
    d.line()

    comps = rng.sample(COMPONENTS, 6)
    used_ports: set[int] = set()
    for comp, cslug in comps:
        fill = rng.sample(FILLER, 5)
        d.line(f"## {comp.capitalize()}")
        d.line()
        port = rng.randint(1025, 65000)
        while port in used_ports:
            port = rng.randint(1025, 65000)
        used_ports.add(port)
        d.add(" ".join(s.format(c=comp) for s in fill[:3]) + " ")
        port_span = d.add(f"In this deployment the {comp} listens on port {port}.")
        d.line(" " + " ".join(s.format(c=comp) for s in fill[3:]))
        d.line()
        port_q = rng.choice([
            "Which port does the {c} of {p} listen on?",
            "What port is the {p} {c} listening on?",
        ])
        q("port", port_q.format(c=comp, p=product), str(port), port_span, comp)

        d.line("### Configuration")
        d.line()
        d.line(f"The table lists the shipped defaults for the {comp}.")
        d.line()
        d.line("| Parameter | Default | Notes |")
        d.line("|---|---|---|")
        params = rng.sample(PARAMS, rng.randint(8, 13))
        rows = []
        for name, units, (lo, hi) in params:
            val = _value(rng, units[0], lo, hi)
            span = d.line(f"| `{name}` | {val} | {rng.choice(NOTES)} |")
            rows.append((name, val, span))
        d.line()
        for name, val, span in rng.sample(rows, 2):
            tmpl = rng.choice([
                "What is the default value of `{n}` for the {c} in {p}?",
                "In {p}, what does `{n}` default to for the {c}?",
                "Default {n} of the {p} {c}?",
            ])
            q("table", tmpl.format(n=name, c=comp, p=product), val, span, comp)

        d.line("### Troubleshooting")
        d.line()
        steps = rng.sample(STEP_POOL, rng.randint(4, 6))
        first_span = None
        for k, s in enumerate(steps, 1):
            span = d.line(f"{k}. {s.format(c=comp)}")
            if k == 1:
                first_span = span
        d.line()
        first_text = steps[0].format(c=comp)
        q("step", f"What is the first troubleshooting step for the {comp} in {product}?", first_text, first_span, comp)

        d.line("### Restart")
        d.line()
        d.line(f"Restart the {comp} with a graceful drain so in-flight requests complete:")
        d.line()
        grace = rng.choice([5, 10, 15, 20, 30, 45, 60, 90, 120])
        d.line("```")
        code_span = d.line(f"{slug}ctl restart {cslug} --grace {grace}s --drain")
        d.line("```")
        d.line()
        q("grace", f"What grace period does the restart command for the {comp} in {product} use?", f"{grace}s", code_span, comp)

    return d.text(), questions


def make_corpus(split: str, seed: int, n_docs: int = 12) -> tuple[dict[str, str], list[Question]]:
    products = {"dev": PRODUCTS_DEV, "test": PRODUCTS_TEST}[split]
    if n_docs > len(products):
        raise ValueError(f"at most {len(products)} documents per split")
    rng = random.Random(seed)
    docs: dict[str, str] = {}
    questions: list[Question] = []
    for i, product in enumerate(products[:n_docs]):
        text, qs = make_document(product, rng, f"{split}{i:02d}")
        docs[product.lower()] = text
        questions.extend(qs)
    return docs, questions


def write_corpus(out_dir: Path, docs: dict[str, str], questions: list[Question]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for doc_id, text in docs.items():
        (out_dir / f"{doc_id}.md").write_text(text, encoding="utf-8")
    with (out_dir / "questions.jsonl").open("w", encoding="utf-8") as f:
        for qn in questions:
            f.write(json.dumps(asdict(qn)) + "\n")


def load_corpus(in_dir: Path) -> tuple[dict[str, str], list[Question]]:
    docs = {p.stem: p.read_text(encoding="utf-8") for p in sorted(in_dir.glob("*.md"))}
    questions = []
    qpath = in_dir / "questions.jsonl"
    if qpath.exists():
        for line in qpath.read_text(encoding="utf-8").splitlines():
            if line.strip():
                questions.append(Question(**json.loads(line)))
    return docs, questions
