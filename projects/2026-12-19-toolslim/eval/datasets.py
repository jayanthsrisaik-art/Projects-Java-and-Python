"""Synthetic tool results and questions with known answers.

Three API-shaped schemas: ``orders`` and ``tickets`` (used while developing toolslim)
and ``hosts`` (held out: only in the test split). Questions are rendered from a
structured probe with phrasing templates that differ between dev and test, so the
test split checks that value detection does not depend on the exact wording it was
tuned on. Answers are computed from the full payload.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field as dc_field
from typing import Any

SIZES = (60, 120, 250, 400)

FIRST = ["Acme", "Blue Heron", "Northwind", "Cobalt", "Juniper", "Redwood", "Silverline", "Orchard",
         "Granite", "Lumen", "Harbor", "Vantage"]
SECOND = ["Foods", "Logistics", "Labs", "Outfitters", "Health", "Studio", "Supply", "Partners"]
PEOPLE = ["Priya Nair", "Tom Becker", "Ana Souza", "Kenji Mori", "Lena Fischer", "Omar Haddad",
          "Grace Kim", "Diego Ramos", "Sofia Rossi", "Ivan Petrov", "Maya Cohen", "Sam Okafor",
          "Elif Yilmaz", "Noah Lindqvist", "Zara Ahmed"]
NOTE_WORDS = ("customer asked for gift wrapping and a delivery window after five pm on weekdays "
              "please call before arrival leave parcel with the neighbour if nobody answers").split()
TITLE_WORDS = ("webhook retries fail after token rotation export to csv times out dashboard "
               "widgets render blank on refresh login loop on mobile invoice totals rounding "
               "wrong sync job stuck in queue").split()


@dataclass
class Probe:
    kind: str
    id_field: str
    answer: Any
    field: str | None = None
    id: Any = None
    filter: dict = dc_field(default_factory=dict)

    def as_dict(self) -> dict:
        d = {"kind": self.kind, "id_field": self.id_field, "answer": self.answer}
        if self.field is not None:
            d["field"] = self.field
        if self.id is not None:
            d["id"] = self.id
        d["filter"] = dict(self.filter)
        return d


@dataclass
class Case:
    case_id: str
    schema: str
    split: str
    payload_id: str
    question: str
    probe: dict


# --------------------------------------------------------------------------- payloads
def _customers(rng: random.Random) -> list[str]:
    pool = [f"{a} {b}" for a in FIRST for b in SECOND]
    rng.shuffle(pool)
    return pool[:40]


def _zipf_choice(rng: random.Random, items: list, s: float = 1.1):
    weights = [1 / (i + 1) ** s for i in range(len(items))]
    return rng.choices(items, weights=weights)[0]


def make_orders(rng: random.Random, n: int) -> dict:
    customers = _customers(rng)
    statuses = ["pending", "paid", "shipped", "delivered", "refunded", "cancelled"]
    channels = ["web", "mobile", "phone", "partner"]
    start = rng.randint(10000, 50000)
    orders = []
    for i in range(n):
        orders.append({
            "order_id": f"ORD-{start + i}",
            "customer": _zipf_choice(rng, customers),
            "status": rng.choices(statuses, weights=[3, 4, 5, 8, 1, 1])[0],
            "channel": rng.choices(channels, weights=[6, 3, 1, 2])[0],
            "amount": round(rng.lognormvariate(4.3, 0.8), 2),
            "items": rng.randint(1, 12),
            "created": f"2026-{rng.randint(9, 11):02d}-{rng.randint(1, 28):02d}",
            "note": " ".join(rng.choices(NOTE_WORDS, k=rng.randint(8, 18))),
            "lines": [{"sku": f"SKU-{rng.randint(100, 999)}", "qty": rng.randint(1, 4)}
                      for _ in range(rng.randint(1, 3))],
        })
    return {"data": {"orders": orders}, "page": 1, "next_cursor": None,
            "request_id": f"req_{rng.getrandbits(48):012x}"}


def make_tickets(rng: random.Random, n: int) -> dict:
    priorities = ["low", "normal", "high", "urgent"]
    states = ["open", "in_progress", "waiting", "resolved", "closed"]
    products = ["billing", "api", "mobile_app", "dashboard", "integrations"]
    start = rng.randint(1000, 8000)
    tickets = []
    for i in range(n):
        tickets.append({
            "ticket_id": f"T-{start + i}",
            "assignee": _zipf_choice(rng, PEOPLE, 0.7),
            "priority": rng.choices(priorities, weights=[3, 5, 2, 1])[0],
            "state": rng.choices(states, weights=[3, 3, 2, 4, 5])[0],
            "product": rng.choice(products),
            "age_hours": round(rng.expovariate(1 / 60), 1),
            "reopen_count": rng.choices([0, 1, 2, 3], weights=[10, 3, 1, 1])[0],
            "title": " ".join(rng.choices(TITLE_WORDS, k=rng.randint(5, 8))).capitalize(),
            "body": " ".join(rng.choices(TITLE_WORDS + NOTE_WORDS, k=rng.randint(30, 60))),
        })
    return {"results": tickets, "total": n, "has_more": False}


def make_hosts(rng: random.Random, n: int) -> dict:
    regions = {"us-east": "use", "us-west": "usw", "eu-central": "euc", "ap-south": "aps"}
    roles = ["web", "db", "cache", "queue", "batch"]
    statuses = ["healthy", "degraded", "down", "draining"]
    teams = ["platform", "payments", "search", "growth", "data", "identity"]
    counters: dict = {}
    hosts = []
    for _ in range(n):
        region = rng.choice(list(regions))
        role = rng.choices(roles, weights=[5, 2, 2, 1, 2])[0]
        key = (role, region)
        counters[key] = counters.get(key, 0) + 1
        hosts.append({
            "hostname": f"{role}-{regions[region]}-{counters[key]:02d}",
            "region": region,
            "role": role,
            "status": rng.choices(statuses, weights=[20, 3, 1, 1])[0],
            "cpu_pct": round(rng.uniform(2, 98), 1),
            "mem_gb": rng.choice([8, 16, 32, 64, 128]),
            "uptime_days": rng.randint(0, 400),
            "owner_team": rng.choice(teams),
            "tags": rng.sample(["prod", "canary", "spot", "gpu", "pci", "legacy"], k=rng.randint(0, 3)),
            "last_incident": None if rng.random() < 0.6 else
            " ".join(rng.choices(NOTE_WORDS + TITLE_WORDS, k=rng.randint(10, 20))),
        })
    return {"items": hosts, "meta": {"count": n, "generated_at": "2026-12-19T09:00:00Z"}}


SCHEMAS = {
    "orders": {
        "make": make_orders, "path": ("data", "orders"), "id": "order_id", "noun": "order",
        "filters": ["customer", "status", "channel"], "numeric": ["amount", "items"],
        "argmax": ["amount"], "lookup": ["customer", "status", "channel", "amount", "items", "note"],
    },
    "tickets": {
        "make": make_tickets, "path": ("results",), "id": "ticket_id", "noun": "ticket",
        "filters": ["assignee", "priority", "state", "product"], "numeric": ["age_hours", "reopen_count"],
        "argmax": ["age_hours"], "lookup": ["assignee", "priority", "state", "product", "age_hours", "title"],
    },
    "hosts": {
        "make": make_hosts, "path": ("items",), "id": "hostname", "noun": "host",
        "filters": ["region", "role", "status", "owner_team"], "numeric": ["cpu_pct", "mem_gb", "uptime_days"],
        "argmax": ["cpu_pct"], "lookup": ["region", "role", "status", "owner_team", "cpu_pct", "uptime_days"],
    },
}


# --------------------------------------------------------------------------- phrasing
# spelling variants a user might type that differ from the stored value
TEST_VARIANTS = {"cancelled": "canceled"}


def _v(value: str, split: str) -> str:
    if split != "test":
        return value
    return TEST_VARIANTS.get(value, value.replace("_", " "))


# field -> (position, template) ; position "pre" goes before the noun, "post" after it
PHRASES = {
    "dev": {
        "customer": ("post", "for customer {v}"), "status": ("post", "with status {v}"),
        "channel": ("post", "from the {v} channel"), "assignee": ("post", "assigned to {v}"),
        "priority": ("post", "with priority {v}"), "state": ("post", "in state {v}"),
        "product": ("post", "for product {v}"), "region": ("post", "in region {v}"),
        "role": ("post", "with role {v}"), "owner_team": ("post", "owned by team {v}"),
    },
    "test": {
        "customer": ("post", "that {v} placed"), "status": ("pre", "{v}"),
        "channel": ("post", "that came in through {v}"), "assignee": ("post", "that {v} is handling"),
        "priority": ("pre", "{v}-priority"), "state": ("post", "currently {v}"),
        "product": ("post", "about {v}"), "region": ("post", "running in {v}"),
        "role": ("pre", "{v}"), "status": ("pre", "{v}"), "owner_team": ("post", "that the {v} team owns"),
    },
}
NUM_NAMES = {
    "dev": {"amount": "amount", "items": "items", "age_hours": "age_hours",
            "reopen_count": "reopen_count", "cpu_pct": "cpu_pct", "mem_gb": "mem_gb", "uptime_days": "uptime_days"},
    "test": {"amount": "order value", "items": "item count", "age_hours": "age",
             "reopen_count": "number of reopens", "cpu_pct": "CPU load", "mem_gb": "memory",
             "uptime_days": "uptime"},
}
TEMPLATES = {
    "dev": {
        "lookup": ["What is the {field} of {noun} {id}?", "Show the {field} for {noun} {id}."],
        "count": ["How many {np} are there?", "Count the {np}."],
        "sum": ["What is the total {num} of {np}?", "Sum the {num} over {np}."],
        "argmax": ["Which {noun} has the highest {num} among {np}?", "Find the {np} with the largest {num}."],
    },
    "test": {
        "lookup": ["I need the {field} on {id}, can you check?", "For {id}, what does the {field} say?"],
        "count": ["I need the number of {np} in this result.", "Give me a count of {np}, please."],
        "sum": ["Add up the {num} across {np}.", "What do {np} come to in {num}, all together?"],
        "argmax": ["Among {np}, which one is largest by {num}?", "Of the {np}, whose {num} is the biggest?"],
    },
}
LOOKUP_NAMES = {"test": {"amount": "order value", "age_hours": "age", "cpu_pct": "CPU load",
                         "uptime_days": "uptime", "owner_team": "owning team", "note": "note",
                         "title": "title"}}


def _plural(noun: str) -> str:
    return noun + "s"


def render(schema: str, probe: Probe, split: str, rng: random.Random) -> str:
    cfg = SCHEMAS[schema]
    noun = cfg["noun"]
    pre, post = [], []
    for f, v in probe.filter.items():
        pos, tpl = PHRASES[split][f]
        (pre if pos == "pre" else post).append(tpl.format(v=_v(v, split)))
    np_ = " ".join(pre + [_plural(noun)] + post)
    tpl = rng.choice(TEMPLATES[split][probe.kind])
    if probe.kind == "lookup":
        fname = LOOKUP_NAMES.get(split, {}).get(probe.field, probe.field.replace("_", " ") if split == "test" else probe.field)
        return tpl.format(field=fname, noun=noun, id=probe.id)
    num = NUM_NAMES[split].get(probe.field, probe.field) if probe.field else ""
    if probe.kind == "argmax" and not probe.filter and split == "dev":
        return f"Which {noun} has the highest {num}?"
    if not probe.filter and split == "test":
        np_ = "all the " + _plural(noun)
    return tpl.format(np=np_, num=num, noun=noun)


# --------------------------------------------------------------------------- probes
def _gold(records: list[dict], probe: Probe, idf: str):
    rs = [r for r in records if all(r.get(f) == v for f, v in probe.filter.items())]
    if probe.kind == "count":
        return len(rs)
    vals = [r[probe.field] for r in rs]
    if probe.kind == "sum":
        s = sum(vals)
        return round(s, 2) if isinstance(s, float) else s
    if probe.kind == "argmax":
        mx = max(vals)
        if vals.count(mx) != 1:
            return None  # ambiguous
        return next(r[idf] for r in rs if r[probe.field] == mx)
    raise ValueError(probe.kind)


def make_probes(schema: str, payload: dict, rng: random.Random, per_kind: int = 3) -> list[Probe]:
    cfg = SCHEMAS[schema]
    records = payload
    for p in cfg["path"]:
        records = records[p]
    idf = cfg["id"]
    out: list[Probe] = []
    for _ in range(per_kind):
        r = rng.choice(records)
        f = rng.choice(cfg["lookup"])
        out.append(Probe("lookup", idf, r[f], field=f, id=r[idf]))
    for kind in ("count", "sum", "argmax"):
        made = 0
        tries = 0
        while made < per_kind and tries < 50:
            tries += 1
            anchor = rng.choice(records)
            nf = rng.choices([0, 1, 2], weights=[1, 3, 3])[0] if kind != "count" else rng.choices([0, 1, 2], weights=[1, 4, 4])[0]
            fields = rng.sample(cfg["filters"], k=nf)
            flt = {f: anchor[f] for f in fields}
            field_ = None
            if kind == "sum":
                field_ = rng.choice(cfg["numeric"])
            elif kind == "argmax":
                field_ = rng.choice(cfg["argmax"])
            probe = Probe(kind, idf, None, field=field_, filter=flt)
            probe.answer = _gold(records, probe, idf)
            if probe.answer is None:
                continue
            out.append(probe)
            made += 1
    return out


def build(split: str, seeds: list[int] | None = None, schemas: list[str] | None = None,
          sizes: tuple = SIZES) -> tuple[dict[str, dict], list[Case]]:
    """Return (payloads by id, cases) for ``split`` in {"dev", "test"}."""
    if seeds is None:
        seeds = [0, 1, 2] if split == "dev" else [100, 101, 102, 103, 104]
    if schemas is None:
        schemas = ["orders", "tickets"] if split == "dev" else ["orders", "tickets", "hosts"]
    payloads: dict[str, dict] = {}
    cases: list[Case] = []
    for seed in seeds:
        for schema in schemas:
            for n in sizes:
                rng = random.Random(f"{split}-{seed}-{schema}-{n}")
                payload = SCHEMAS[schema]["make"](rng, n)
                pid = f"{split}-{schema}-s{seed}-n{n}"
                payloads[pid] = payload
                for j, probe in enumerate(make_probes(schema, payload, rng)):
                    q = render(schema, probe, split, rng)
                    cases.append(Case(f"{pid}-q{j}", schema, split, pid, q, probe.as_dict()))
    return payloads, cases
