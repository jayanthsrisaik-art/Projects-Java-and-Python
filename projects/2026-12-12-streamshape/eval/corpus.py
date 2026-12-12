"""Synthetic tool-call outputs with the failure modes LLMs actually produce.

Every document starts as a valid argument object for one of the three sample
tool schemas.  A failure mode then corrupts it the way a model would (an enum
synonym, an extra "reasoning" key, a stringified number, a markdown fence, a
max_tokens cut, ...).  The label for each document comes from the oracle
(``json.loads`` + ``jsonschema``), never from streamshape itself.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "samples" / "schemas"

WORDS = ("invoice charge refund login password export dashboard report sync mobile app crash timeout "
         "upgrade plan seat license card payment double renewal webhook api key error page slow csv "
         "import billing portal email notification team admin role sso calendar").split()
FIRST = "ana ben chen dara eli fatima gus hana ivan jo kai lena".split()
DOMAINS = ["acme.com", "globex.io", "initech.co.uk", "umbrella.org"]
SUPPLIERS = ["Northwind Traders", "Contoso Ltd", "Fabrikam Supplies", "Tailspin Parts", "Litware GmbH"]


def load_schemas() -> dict:
    return {p.stem: json.loads(p.read_text()) for p in sorted(SCHEMA_DIR.glob("*.json"))}


def _sentence(rng, lo, hi):
    words = [rng.choice(WORDS) for _ in range(rng.randint(lo, hi))]
    return " ".join(words).capitalize() + "."


def _text(rng, max_chars, lo=6, hi=60):
    out = []
    while True:
        s = _sentence(rng, lo // 3 + 2, 12)
        if len(" ".join(out + [s])) > max_chars:
            break
        out.append(s)
        if len(out) >= rng.randint(1, 6):
            break
    return " ".join(out) or "See attached."


def gen_ticket(rng):
    doc = {
        "customer_id": f"C{rng.randint(0, 999999):06d}",
        "title": _sentence(rng, 2, 8)[:80].rstrip(".") or "Login fails",
        "priority": rng.choice(["low", "normal", "high"]),
        "category": rng.choice(["billing", "bug", "account", "feature_request", "outage"]),
        "refund_amount": rng.choice([None, round(rng.uniform(5, 900), 2), rng.randint(10, 500)]),
        "summary": _text(rng, 400),
        "tags": sorted({rng.choice(WORDS) for _ in range(rng.randint(0, 5))}),
    }
    if len(doc["title"]) < 5:
        doc["title"] = "Customer issue"
    if rng.random() < 0.3:
        del doc["refund_amount"]
    return doc


def gen_meeting(rng):
    people = rng.sample(FIRST, rng.randint(1, 6))
    return {
        "subject": _sentence(rng, 2, 9)[:120],
        "start": f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T{rng.randint(7, 18):02d}:{rng.choice(['00', '15', '30', '45'])}",
        "duration_minutes": rng.choice([15, 25, 30, 45, 50, 60, 90, 120]),
        "attendees": [{"email": f"{p}@{rng.choice(DOMAINS)}", "optional": rng.random() < 0.25} for p in people],
        "video": rng.random() < 0.7,
        **({"agenda": _text(rng, 600)} if rng.random() < 0.6 else {}),
    }


def gen_invoice(rng):
    lines = [{"description": _sentence(rng, 1, 5)[:100], "quantity": rng.randint(1, 40),
              "unit_price": round(rng.uniform(0.5, 2500), 2)} for _ in range(rng.randint(1, 8))]
    total = round(sum(li["quantity"] * li["unit_price"] for li in lines), 2)
    doc = {
        "invoice_number": f"INV-{rng.randint(1000, 99999999)}",
        "supplier": rng.choice(SUPPLIERS),
        "currency": rng.choice(["USD", "EUR", "GBP"]),
        "issue_date": f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
        "line_items": lines,
        "total": total,
    }
    if rng.random() < 0.4:
        doc["notes"] = rng.choice([None, _text(rng, 300)])
    return doc


GENERATORS = {"create_ticket": gen_ticket, "book_meeting": gen_meeting, "record_invoice": gen_invoice}

# fields each failure mode may target, per schema
ENUM_FIELDS = {"create_ticket": {"priority": ["urgent", "High", "medium", "critical", "p1", "normal priority"],
                                 "category": ["billing_issue", "technical", "Bug", "other", "account access"]},
               "record_invoice": {"currency": ["usd", "US$", "EURO", "CAD", "£"]},
               "book_meeting": {}}
NUMERIC_AS_STRING = {"create_ticket": ["refund_amount"], "book_meeting": ["duration_minutes"],
                     "record_invoice": ["total"]}
LONG_FIELDS = {"create_ticket": [("title", 80), ("summary", 400)], "book_meeting": [("subject", 120), ("agenda", 600)],
               "record_invoice": [("supplier", 80)]}
PATTERN_FIELDS = {"create_ticket": [("customer_id", ["c-104233", "C10423", "customer 104233", "#C104233"])],
                  "book_meeting": [("start", ["2026-03-04 10:00", "tomorrow 10am", "2026-03-04T10:00:00Z"])],
                  "record_invoice": [("invoice_number", ["INV 2041", "2041", "inv-2041"]),
                                     ("issue_date", ["04/03/2026", "March 4, 2026"])]}
RANGE_FIELDS = {"create_ticket": [("refund_amount", [-25, -0.5])],
                "book_meeting": [("duration_minutes", [0, 600, 1440])],
                "record_invoice": [("total", [-12.5])]}
EXTRA_KEYS = ["reasoning", "notes", "confidence", "explanation", "customer_name", "assistant_note"]


def _insert_at(doc: dict, key, value, pos: int) -> dict:
    items = list(doc.items())
    items.insert(pos, (key, value))
    return dict(items)


def _dumps(rng, doc) -> str:
    return json.dumps(doc, ensure_ascii=rng.random() < 0.3, indent=rng.choice([None, None, 2]))


# Each mode returns text, or None when it does not apply to this document.
def m_valid(rng, name, doc):
    return _dumps(rng, doc)


def m_enum_drift(rng, name, doc):
    fields = ENUM_FIELDS[name]
    if not fields:
        return None
    f = rng.choice(sorted(fields))
    doc[f] = rng.choice(fields[f])
    return _dumps(rng, doc)


def m_extra_key(rng, name, doc):
    key = rng.choice(EXTRA_KEYS)
    value = _text(rng, 200) if key in ("reasoning", "explanation", "notes", "assistant_note") else (
        round(rng.uniform(0.5, 1), 2) if key == "confidence" else "Jane Doe")
    if name == "record_invoice" and key == "notes":
        key = "reasoning"
    # models tend to put commentary first; sometimes at the end or in the middle
    pos = rng.choice([0, 0, len(doc), rng.randint(0, len(doc))])
    return _dumps(rng, _insert_at(doc, key, value, pos))


def m_wrong_type(rng, name, doc):
    f = rng.choice(NUMERIC_AS_STRING[name])
    if doc.get(f) is None:
        doc[f] = 30 if f == "duration_minutes" else 120.0
    doc[f] = rng.choice([str(doc[f]), f"{doc[f]} minutes" if f == "duration_minutes" else f"${doc[f]}"])
    if name == "create_ticket" and rng.random() < 0.3:
        doc["tags"] = ", ".join(doc["tags"]) or "billing"
    return _dumps(rng, doc)


def m_too_long(rng, name, doc):
    f, limit = rng.choice(LONG_FIELDS[name])
    base = doc.get(f) or _sentence(rng, 3, 8)
    while len(base) <= limit:
        base += " " + _sentence(rng, 6, 14)
    doc[f] = base
    return _dumps(rng, doc)


def m_missing_required(rng, name, doc):
    req = {"create_ticket": ["customer_id", "priority", "category", "tags"],
           "book_meeting": ["start", "duration_minutes", "video"],
           "record_invoice": ["currency", "issue_date", "total"]}[name]
    doc.pop(rng.choice(req), None)
    return _dumps(rng, doc)


def m_pattern(rng, name, doc):
    f, bad = rng.choice(PATTERN_FIELDS[name])
    doc[f] = rng.choice(bad)
    return _dumps(rng, doc)


def m_out_of_range(rng, name, doc):
    f, bad = rng.choice(RANGE_FIELDS[name])
    doc[f] = rng.choice(bad)
    return _dumps(rng, doc)


def m_markdown_fence(rng, name, doc):
    return "```json\n" + _dumps(rng, doc) + "\n```"


def m_prose_prefix(rng, name, doc):
    return rng.choice(["Here is the JSON:\n", "Sure! ", "I'll create that now.\n\n"]) + _dumps(rng, doc)


def m_python_literals(rng, name, doc):
    text = _dumps(rng, doc)
    for a, b in (("true", "True"), ("false", "False"), ("null", "None")):
        if f": {a}" in text:
            return text.replace(f": {a}", f": {b}", 1)
    return None


def m_trailing_comma(rng, name, doc):
    text = _dumps(rng, doc).rstrip()
    return text[:-1].rstrip() + ",\n}" if text.endswith("}") else None


def m_unescaped_quote(rng, name, doc):
    f = {"create_ticket": "summary", "book_meeting": "subject", "record_invoice": "supplier"}[name]
    doc[f] = (doc.get(f) or "Note") + ' customer said "urgent" twice'
    text = _dumps(rng, doc)
    return text.replace('\\"urgent\\"', '"urgent"', 1)


MODES = {
    "valid": m_valid,
    "enum_drift": m_enum_drift,
    "extra_key": m_extra_key,
    "wrong_type": m_wrong_type,
    "too_long": m_too_long,
    "pattern_mismatch": m_pattern,
    "out_of_range": m_out_of_range,
    "missing_required": m_missing_required,
    "markdown_fence": m_markdown_fence,
    "prose_prefix": m_prose_prefix,
    "python_literals": m_python_literals,
    "trailing_comma": m_trailing_comma,
    "unescaped_quote": m_unescaped_quote,
    "truncated": None,  # built in build(): keeps the untruncated text too
}


def build(seed: int, per_mode: int) -> list[dict]:
    """[{schema, mode, text, full (for truncated: the untruncated text)}]"""
    rng = random.Random(seed)
    names = sorted(GENERATORS)
    out = []
    for mode, fn in MODES.items():
        made, tries = 0, 0
        while made < per_mode and tries < per_mode * 20:
            tries += 1
            name = names[tries % len(names)]
            doc = GENERATORS[name](rng)
            if mode == "truncated":
                full = _dumps(rng, doc)
                cut = rng.randint(int(len(full) * 0.1), int(len(full) * 0.95))
                out.append({"schema": name, "mode": mode, "text": full[:cut], "full": full})
                made += 1
                continue
            text = fn(rng, name, json.loads(json.dumps(doc)))
            if text is None:
                continue
            out.append({"schema": name, "mode": mode, "text": text})
            made += 1
    return out
