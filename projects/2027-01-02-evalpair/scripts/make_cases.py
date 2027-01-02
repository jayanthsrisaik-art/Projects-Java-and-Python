"""Generate samples/cases.jsonl: 80 templated tasks with computed answers (seeded, reproducible).

Tasks are real enough for a live model to attempt: arithmetic word problems, invoice field
extraction, support-ticket routing, date normalisation and list extraction.
"""

from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def math_case(i: int, rng: random.Random) -> dict:
    boxes, per, broken = rng.randint(3, 40), rng.choice([6, 12, 18, 24]), rng.randint(0, 9)
    price = rng.choice([2, 3, 5, 7])
    ans = (boxes * per - broken) * price
    return {"id": f"math-{i:02d}", "tags": ["math"],
            "input": (f"A shop receives {boxes} boxes of {per} eggs. {broken} eggs are broken and thrown away. "
                      f"Each remaining egg sells for {price} cents. How many cents does the shop make if it "
                      f"sells every remaining egg? Reply with the number only."),
            "expected": ans, "grader": {"type": "numeric", "abs_tol": 0.5}}


def extract_case(i: int, rng: random.Random) -> dict:
    vendor = rng.choice(["Acme Ltd", "Nordwind GmbH", "Blue Heron Co", "Kestrel Supplies", "Orbit Foods"])
    num = f"INV-{rng.randint(1000, 9999)}"
    d = date(2026, 1, 1) + timedelta(days=rng.randint(0, 360))
    total = round(rng.uniform(50, 9000), 2)
    cur = rng.choice(["EUR", "USD", "GBP"])
    text = (f"Please find attached invoice {num} from {vendor}, issued on {d.day} {MONTHS[d.month - 1]} {d.year}. "
            f"Amount due: {total:,.2f} {cur}. Payment within 30 days.")
    return {"id": f"extract-{i:02d}", "tags": ["extraction"],
            "input": f"Extract JSON with keys invoice_number, vendor, total, currency from:\n{text}",
            "expected": {"invoice_number": num, "vendor": vendor, "total": total, "currency": cur},
            "grader": {"type": "json_fields"}}


TICKETS = {
    "billing": ["I was charged twice for my subscription this month.", "My invoice shows the wrong VAT number.",
                "Why did my card get billed after I cancelled?", "Can I get a refund for the annual plan?"],
    "bug": ["The export button crashes the app on Android.", "Search returns nothing since the last update.",
            "Dark mode makes the chart labels invisible.", "Uploading a PNG over 5 MB shows a blank page."],
    "account": ["I can't reset my password, the email never arrives.", "How do I change the owner of our workspace?",
                "Please delete my account and all my data.", "Two-factor codes are rejected on my new phone."],
}


def classify_case(i: int, rng: random.Random) -> dict:
    label = rng.choice(sorted(TICKETS))
    text = rng.choice(TICKETS[label])
    return {"id": f"route-{i:02d}", "tags": ["classification"],
            "input": f"Route this support ticket to one queue: billing, bug or account.\nTicket: {text}",
            "expected": label, "grader": {"type": "choice", "choices": ["billing", "bug", "account"]}}


def date_case(i: int, rng: random.Random) -> dict:
    d = date(2025, 1, 1) + timedelta(days=rng.randint(0, 900))
    fmt = rng.choice(["{m} {d}, {y}", "{d} {m} {y}", "{dd}/{mm}/{y} (day first)", "the {d}th of {m} {y}"])
    shown = fmt.format(m=MONTHS[d.month - 1], d=d.day, y=d.year, dd=f"{d.day:02d}", mm=f"{d.month:02d}")
    return {"id": f"date-{i:02d}", "tags": ["dates"],
            "input": f"Convert this date to ISO 8601 (YYYY-MM-DD). Reply with the date only: {shown}",
            "expected": d.isoformat(), "grader": {"type": "exact"}}


COLORS = ["crimson", "teal", "ochre", "violet", "amber", "slate", "olive", "coral"]


def list_case(i: int, rng: random.Random) -> dict:
    picked = rng.sample(COLORS, rng.randint(2, 4))
    filler = rng.sample(["chairs", "a lamp", "two rugs", "curtains", "a shelf"], len(picked))
    parts = [f"{f} in {c}" for f, c in zip(filler, picked)]
    return {"id": f"list-{i:02d}", "tags": ["lists"],
            "input": f"List every colour mentioned: The room has {', '.join(parts)}.",
            "expected": picked, "grader": {"type": "contains_all"}}


def main(out: str) -> None:
    rng = random.Random(20270102)
    makers = [math_case, extract_case, classify_case, date_case, list_case]
    rows = [m(i, rng) for m in makers for i in range(16)]
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"wrote {len(rows)} cases to {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "samples/cases.jsonl")
