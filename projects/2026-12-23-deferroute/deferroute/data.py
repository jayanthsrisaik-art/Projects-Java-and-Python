"""Synthetic support-ticket generator, JSONL I/O and a leakage-safe split.

The generator produces *threads*: an opening ticket plus optional follow-ups
that repeat most of the opening text.  Every ticket in a thread shares the
thread's label (including the rare wrong label from simulated agent noise), so
a split that puts one thread on both sides of the boundary leaks near-duplicate
text and its label into evaluation.  ``chronological_thread_split`` assigns
whole threads by their opening time.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from . import QUEUES

START = datetime(2026, 1, 1, tzinfo=timezone.utc)

SLOTS = {
    "order": lambda r: f"#{r.randint(100000, 999999)}",
    "amount": lambda r: f"${r.randint(5, 400)}.{r.randint(0, 99):02d}",
    "card": lambda r: r.choice(["visa", "mastercard", "amex", "debit card", "paypal"]),
    "device": lambda r: r.choice(["iphone", "android phone", "ipad", "windows laptop", "macbook", "smart tv"]),
    "error": lambda r: r.choice(["error 500", "error code E42", "a blank white screen", "timeout", "sync failed", "error 0x80070005"]),
    "carrier": lambda r: r.choice(["ups", "fedex", "dhl", "the courier", "usps"]),
    "item": lambda r: r.choice(["jacket", "headphones", "blender", "running shoes", "desk lamp", "backpack", "monitor"]),
    "days": lambda r: str(r.randint(2, 21)),
}

# Product names change over time to give the chronological split mild drift.
APP_VERSIONS_EARLY = ["app v3", "the v3 app", "version 3.2"]
APP_VERSIONS_LATE = ["app v4", "the new v4 app", "version 4.0"]

TEMPLATES: dict[str, list[str]] = {
    "billing": [
        "i was charged twice for order {order}, {amount} each time",
        "my {card} was billed {amount} but i cancelled my subscription last month",
        "why is there a {amount} charge on my statement",
        "the invoice for order {order} shows the wrong amount",
        "please refund the duplicate charge of {amount}",
        "my payment with {card} keeps getting declined at checkout",
        "can i get a copy of my invoice and receipt for tax purposes",
        "the promo code was not applied and i paid full price {amount}",
        "i want to change my billing plan to annual",
    ],
    "technical": [
        "the {appv} crashes on my {device} as soon as i open it",
        "i get {error} when i try to log in on {appv}",
        "the website shows {error} when i click checkout",
        "notifications stopped working on my {device} after the update",
        "the {appv} is extremely slow and freezes on my {device}",
        "video playback stutters and then shows {error}",
        "the page will not load, i just see {error}",
        "bluetooth pairing with my {device} fails every time",
        "{appv} keeps logging me out and shows {error}",
    ],
    "account": [
        "i forgot my password and the reset email never arrives",
        "please delete my account and all my personal data",
        "i need to change the email address on my profile",
        "my account was locked after too many login attempts",
        "someone else may have accessed my account, i see unknown logins",
        "how do i enable two factor authentication on my profile",
        "i want to merge my two accounts into one",
        "please update my username and phone number",
        "the verification code for my account is not accepted",
    ],
    "shipping": [
        "my order {order} has not arrived after {days} days",
        "tracking for order {order} has not updated since it left the warehouse",
        "{carrier} says delivered but i never received the package",
        "can i change the delivery address for order {order}",
        "my package with {carrier} is stuck in customs",
        "the delivery date for my {item} keeps getting pushed back",
        "the box arrived crushed and {carrier} left it in the rain",
        "do you ship to canada and how long does delivery take",
        "order {order} shipped to my old address",
    ],
    "returns": [
        "i want to return the {item} from order {order}, it does not fit",
        "how do i get a return label for my {item}",
        "the {item} arrived broken and i would like a replacement",
        "i sent the {item} back {days} days ago, when will the return be processed",
        "can i exchange the {item} for a different size",
        "the {item} is not as described, i want to send it back",
        "is the {item} still within the return window",
        "you sent me the wrong {item}, i need to swap it",
        "my return for order {order} was rejected, why",
    ],
}

VAGUE = [
    "i have a problem with my order {order}, please help",
    "something is wrong, nothing works as expected",
    "please call me back about my issue",
    "i am very unhappy with the service, sort this out",
    "still waiting on an answer about my case",
]

GREETINGS = ["", "hi, ", "hello team, ", "hey, ", "good morning, ", "dear support, "]
CLOSINGS = ["", " thanks", " thank you", " please help asap", " regards", " this is urgent"]
FOLLOWUPS = [
    "following up on my earlier message: ",
    "any update? ",
    "second time asking. ",
    "re: ",
]


@dataclass
class GenConfig:
    n_threads: int = 5000
    days: int = 180
    seed: int = 7
    p_followup: float = 0.35      # chance a thread has follow-ups
    p_secondary: float = 0.18     # chance a ticket also mentions another queue's issue
    p_vague: float = 0.06         # chance the core sentence is vague / queue-agnostic
    p_label_noise: float = 0.03   # chance the thread's recorded label is wrong
    p_typo: float = 0.04          # per-word typo probability
    queue_weights: tuple[float, ...] = (0.26, 0.24, 0.16, 0.20, 0.14)
    start: datetime = field(default=START)


def _fill(template: str, rng: random.Random, appv: str) -> str:
    out = template
    for key, fn in SLOTS.items():
        token = "{" + key + "}"
        while token in out:
            out = out.replace(token, fn(rng), 1)
    return out.replace("{appv}", appv)


def _typos(text: str, rng: random.Random, p: float) -> str:
    words = text.split(" ")
    for i, w in enumerate(words):
        if len(w) > 3 and rng.random() < p:
            j = rng.randrange(len(w) - 1)
            words[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]
    return " ".join(words)


def _ticket_text(queue: str, rng: random.Random, cfg: GenConfig, frac_time: float) -> str:
    early = rng.random() > frac_time  # late tickets mostly mention the v4 app
    appv = rng.choice(APP_VERSIONS_EARLY if early else APP_VERSIONS_LATE)
    if rng.random() < cfg.p_vague:
        core = _fill(rng.choice(VAGUE), rng, appv)
    else:
        core = _fill(rng.choice(TEMPLATES[queue]), rng, appv)
    parts = [rng.choice(GREETINGS) + core]
    if rng.random() < cfg.p_secondary:
        other = rng.choice([q for q in QUEUES if q != queue])
        parts.append("also " + _fill(rng.choice(TEMPLATES[other]), rng, appv))
    text = ". ".join(parts) + rng.choice(CLOSINGS)
    return _typos(text, rng, cfg.p_typo)


def generate(cfg: GenConfig = GenConfig()) -> list[dict]:
    """Return tickets sorted by ``created_at``; deterministic for a given config."""
    rng = random.Random(cfg.seed)
    tickets: list[dict] = []
    span = cfg.days * 86400
    for t in range(cfg.n_threads):
        queue = rng.choices(QUEUES, weights=cfg.queue_weights)[0]
        recorded = queue
        if rng.random() < cfg.p_label_noise:
            recorded = rng.choice([q for q in QUEUES if q != queue])
        offset = rng.uniform(0, span)
        opened = cfg.start + timedelta(seconds=offset)
        text = _ticket_text(queue, rng, cfg, offset / span)
        thread_id = f"T{cfg.seed:03d}-{t:05d}"
        customer = f"C{rng.randint(1, cfg.n_threads // 2):05d}"
        tickets.append(_row(thread_id, 0, customer, opened, text, recorded, queue))
        if rng.random() < cfg.p_followup:
            ts = opened
            for k in range(1, rng.randint(1, 3) + 1):
                ts = ts + timedelta(hours=rng.uniform(4, 96))
                follow = rng.choice(FOLLOWUPS) + text
                if rng.random() < 0.5:
                    follow += ". " + rng.choice(["still not fixed", "no reply yet", "please escalate"])
                tickets.append(_row(thread_id, k, customer, ts, follow, recorded, queue))
    tickets.sort(key=lambda r: (r["created_at"], r["id"]))
    return tickets


def _row(thread_id, k, customer, ts, text, recorded, true_queue) -> dict:
    return {
        "id": f"{thread_id}-{k}",
        "thread_id": thread_id,
        "customer_id": customer,
        "created_at": ts.isoformat(timespec="seconds"),
        "text": text,
        "label": recorded,          # what the agent recorded (may be noisy)
        "true_label": true_queue,   # generator ground truth, used only for diagnostics
    }


def write_jsonl(rows: Iterable[dict], path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def read_jsonl(path: str | Path) -> list[dict]:
    rows = []
    with Path(path).open(encoding="utf-8") as fh:
        for line_no, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(row.get("text"), str):
                raise ValueError(f"{path}:{line_no}: missing string field 'text'")
            rows.append(row)
    return rows


def chronological_thread_split(
    rows: list[dict], fractions: tuple[float, float, float] = (0.6, 0.2, 0.2)
) -> tuple[list[dict], list[dict], list[dict]]:
    """Split into train / calibration / test by each thread's *opening* time.

    Whole threads move together, so no follow-up text crosses a boundary, and
    every calibration thread opens after every training thread (likewise test
    after calibration).
    """
    if abs(sum(fractions) - 1.0) > 1e-9 or min(fractions) <= 0:
        raise ValueError("fractions must be positive and sum to 1")
    opened: dict[str, str] = {}
    for r in rows:
        tid = r["thread_id"]
        if tid not in opened or r["created_at"] < opened[tid]:
            opened[tid] = r["created_at"]
    order = sorted(opened, key=lambda t: (opened[t], t))
    n = len(order)
    c1 = round(n * fractions[0])
    c2 = round(n * (fractions[0] + fractions[1]))
    part = {t: (0 if i < c1 else 1 if i < c2 else 2) for i, t in enumerate(order)}
    out: tuple[list, list, list] = ([], [], [])
    for r in rows:
        out[part[r["thread_id"]]].append(r)
    return out


def openers(rows: list[dict]) -> list[dict]:
    """Opening ticket of each thread.  Routing happens once per thread (follow-ups
    inherit the thread's queue), and openers are independent of each other, which
    the binomial calibration test needs; follow-ups of one thread are not."""
    return [r for r in rows if r["id"].endswith("-0")]


def random_row_split(rows: list[dict], test_frac: float, seed: int) -> tuple[list[dict], list[dict]]:
    """Leaky ablation: shuffles individual tickets, ignoring threads and time."""
    rng = random.Random(seed)
    idx = list(range(len(rows)))
    rng.shuffle(idx)
    cut = round(len(rows) * (1 - test_frac))
    return [rows[i] for i in idx[:cut]], [rows[i] for i in idx[cut:]]
