"""Keyword-rule router: the kind of baseline many help desks start with.

It routes a ticket only when keywords from exactly one queue match; zero or
several matching queues means "send to a human".  So it is itself a selective
classifier, with a coverage that nobody chose and an error rate nobody bounds.
"""
from __future__ import annotations

import re

from . import HUMAN

KEYWORDS: dict[str, tuple[str, ...]] = {
    "billing": ("charge", "charged", "billed", "invoice", "refund", "payment", "subscription", "receipt", "promo"),
    "technical": ("crash", "crashes", "error", "slow", "freezes", "load", "bluetooth", "notifications", "playback"),
    "account": ("password", "account", "login", "logins", "profile", "username", "verification", "two factor"),
    "shipping": ("arrived", "tracking", "delivered", "delivery", "package", "customs", "shipped", "ship"),
    "returns": ("return", "replacement", "exchange", "send it back", "swap", "wrong"),
}

_PATTERNS = {q: re.compile(r"\b(" + "|".join(re.escape(k) for k in ks) + r")\b") for q, ks in KEYWORDS.items()}


def route(text: str) -> str:
    text = text.lower()
    hits = [q for q, pat in _PATTERNS.items() if pat.search(text)]
    return hits[0] if len(hits) == 1 else HUMAN
