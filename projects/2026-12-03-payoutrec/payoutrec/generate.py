"""Synthetic order / processor / payout / bank data with known ground truth.

The generator models a small online shop that takes card payments through a
Stripe-like processor and receives daily payouts into its bank account. It
injects the problems a finance team actually chases, and records each one in
``truth.json`` so the matcher can be scored:

order side       charge references in 4 formats or missing, partial captures,
                 double charges, charges for orders the shop never saw
processor side   payouts whose amount includes an adjustment missing from the
                 transaction export
bank side        posting 0-1 business days late, references present / truncated
                 / absent, two payouts posted as one deposit, a deposit short by
                 a bank fee, a payout that never arrives, an unexplained
                 processor deposit, same-amount decoy credits from other payers
"""
from __future__ import annotations

import csv
import json
import random
import string
from datetime import date, datetime, timedelta
from pathlib import Path

from .bizdays import Calendar

ORDER_FIELDS = ["order_id", "customer_email", "amount_cents", "created_at"]
TXN_FIELDS = ["txn_id", "type", "reference", "customer_email", "amount_cents",
              "fee_cents", "net_cents", "created_at", "available_on", "payout_id"]
PAYOUT_FIELDS = ["payout_id", "amount_cents", "created_on", "arrival_date"]
BANK_FIELDS = ["line_id", "posted_on", "amount_cents", "description"]

PROCESSOR_PATTERN = r"\bSTRIPE\b"


def _fee(amount: int) -> int:
    return round(amount * 0.029) + 30


def _rand_id(rng: random.Random, n: int = 14) -> str:
    return "".join(rng.choice(string.ascii_letters + string.digits) for _ in range(n))


PROFILES = {
    # A mid-size shop: many distinct amounts, references usually present.
    "standard": {"days": 45, "orders_per_day": 30, "n_customers": 250, "price_menu": None,
                 "p_missing_ref": 0.05, "p_batch": 0.05, "p_late": 0.15, "p_very_late": 0.0,
                 "p_decoy": 0.10, "p_no_bank_ref": 0.25},
    # Deliberately hostile: a tiny shop selling a handful of fixed-price items to
    # repeat customers, so equal amounts are everywhere; references are often
    # missing and some credits post after the matcher's 3-business-day window.
    "stress": {"days": 45, "orders_per_day": 4, "n_customers": 12,
               "price_menu": [1500, 2500, 4000, 5000],
               "p_missing_ref": 0.30, "p_batch": 0.15, "p_late": 0.30, "p_very_late": 0.05,
               "p_decoy": 0.30, "p_no_bank_ref": 0.80},
}


def generate(seed: int = 1, start: date = date(2026, 9, 1), profile: str = "standard",
             cal: Calendar | None = None, **overrides) -> dict:
    cfg = {**PROFILES[profile], **overrides}
    days, orders_per_day = cfg["days"], cfg["orders_per_day"]
    cal = cal or Calendar()
    rng = random.Random(seed)
    end = start + timedelta(days=days - 1)
    customers = [f"cust{i:04d}@example.com" for i in range(cfg["n_customers"])]

    orders, txns, truth_exc = [], [], []
    order_charge = {}  # order_id -> primary charge txn_id
    txn_no = 0

    def new_txn(**kw) -> dict:
        nonlocal txn_no
        txn_no += 1
        created: datetime = kw["created_at"]
        row = {"txn_id": f"txn_{txn_no:06d}", "reference": "", "customer_email": "",
               "fee_cents": 0, "payout_id": "", **kw}
        row["net_cents"] = row["amount_cents"] - row["fee_cents"]
        row["available_on"] = cal.add(created.date(), 2)
        txns.append(row)
        return row

    order_no = 0
    for day in range(days):
        d0 = datetime.combine(start + timedelta(days=day), datetime.min.time())
        for _ in range(rng.randint(int(orders_per_day * 0.7), int(orders_per_day * 1.3))):
            order_no += 1
            oid = f"ORD-{order_no:06d}"
            created = d0 + timedelta(seconds=rng.randint(0, 23 * 3600))
            amount = (rng.choice(cfg["price_menu"]) * rng.randint(1, 3) if cfg["price_menu"]
                      else rng.randint(500, 30000))
            cust = rng.choice(customers)
            orders.append({"order_id": oid, "customer_email": cust,
                           "amount_cents": amount, "created_at": created})
            if rng.random() < 0.01:
                truth_exc.append(("order_without_charge", oid))
                continue
            u = rng.random()
            if u < cfg["p_missing_ref"]:
                ref = ""  # metadata lost: only customer + time can link it
            else:
                ref = rng.choices([oid, f"ord{order_no:06d}", f"{order_no:06d}", f"#{order_no}"],
                                  weights=[60, 15, 10, 10])[0]
            charged = amount
            if rng.random() < 0.005:
                charged = amount - rng.randint(100, min(1000, amount - 100))
                truth_exc.append(("amount_mismatch", oid))
            ch_time = created + timedelta(seconds=rng.randint(1, 300))
            ch = new_txn(type="charge", reference=ref, customer_email=cust,
                         amount_cents=charged, fee_cents=_fee(charged), created_at=ch_time)
            order_charge[oid] = ch["txn_id"]
            if rng.random() < 0.004:
                new_txn(type="charge", reference=ref or oid, customer_email=cust,
                        amount_cents=charged, fee_cents=_fee(charged),
                        created_at=ch_time + timedelta(seconds=rng.randint(60, 600)))
                truth_exc.append(("duplicate_charge", oid))
            # later refund / dispute against this charge
            if rng.random() < 0.03:
                when = ch_time + timedelta(days=rng.randint(1, 20), seconds=rng.randint(0, 3600))
                if when.date() <= end:
                    r = charged if rng.random() < 0.6 else rng.randint(100, charged)
                    new_txn(type="refund", reference=ch["txn_id"], amount_cents=-r, created_at=when)
            elif rng.random() < 0.003:
                when = ch_time + timedelta(days=rng.randint(10, 30))
                if when.date() <= end:
                    new_txn(type="dispute", reference=ch["txn_id"], amount_cents=-charged,
                            fee_cents=1500, created_at=when)

    # charges for orders that do not exist in the shop database
    for i in range(2):
        when = datetime.combine(start + timedelta(days=rng.randint(0, days - 5)),
                                datetime.min.time()) + timedelta(hours=rng.randint(1, 22))
        amt = rng.choice(cfg["price_menu"]) if cfg["price_menu"] else rng.randint(500, 30000)
        row = new_txn(type="charge", reference=f"ORD-{900000 + rng.randint(0, 99999):06d}",
                      customer_email=f"walkin{i}@example.com", amount_cents=amt,
                      fee_cents=_fee(amt), created_at=when)
        truth_exc.append(("charge_without_order", row["txn_id"]))

    txns.sort(key=lambda t: t["created_at"])

    # ---- daily automatic payouts -------------------------------------------------
    payouts, payout_members = [], {}
    d = start
    while d <= end:
        if cal.is_bday(d):
            members = [t for t in txns if not t["payout_id"] and t["available_on"] <= d]
            total = sum(t["net_cents"] for t in members)
            if members and total > 0:
                pid = "po_" + _rand_id(rng)
                hidden = 0
                if rng.random() < 0.04:
                    hidden = rng.choice([-1, 1]) * rng.randint(100, 2500)
                    truth_exc.append(("payout_total_mismatch", pid))
                for t in members:
                    t["payout_id"] = pid
                payouts.append({"payout_id": pid, "amount_cents": total + hidden,
                                "created_on": d, "arrival_date": cal.add(d, 1)})
                payout_members[pid] = [t["txn_id"] for t in members]
        d += timedelta(days=1)

    # ---- bank statement --------------------------------------------------------------
    bank, links = [], {}
    line_no = 0

    def bank_line(posted: date, amount: int, desc: str) -> str:
        nonlocal line_no
        line_no += 1
        lid = f"BL{line_no:05d}"
        bank.append({"line_id": lid, "posted_on": posted, "amount_cents": amount,
                     "description": desc})
        return lid

    settled = [p for p in payouts if cal.add(p["arrival_date"], 3) <= end]
    missing = {rng.choice(settled[5:])["payout_id"]} if len(settled) > 6 else set()
    in_transit, truth_late = [], []
    i = 0
    while i < len(payouts):
        p = payouts[i]
        pid = p["payout_id"]
        if pid in missing:
            truth_exc.append(("payout_not_deposited", pid))
            i += 1
            continue
        v = rng.random()
        lag = 4 if v < cfg["p_very_late"] else 1 if v < cfg["p_very_late"] + cfg["p_late"] else 0
        posted = cal.add(p["arrival_date"], lag)
        if lag > 3 and posted <= end:
            # outside the matcher's posting window: it cannot be found by design
            truth_late.append(pid)
        nxt = payouts[i + 1] if i + 1 < len(payouts) else None
        if (nxt and nxt["payout_id"] not in missing and rng.random() < cfg["p_batch"]
                and cal.add(nxt["arrival_date"], 0) <= end):
            # the bank combines this payout with the next one into a single credit
            posted = nxt["arrival_date"]
            lid = bank_line(posted, p["amount_cents"] + nxt["amount_cents"], "STRIPE TRANSFER")
            links[pid] = lid
            links[nxt["payout_id"]] = lid
            i += 2
            continue
        if posted > end:
            in_transit.append(pid)
            i += 1
            continue
        amount = p["amount_cents"]
        u = rng.random()
        if rng.random() < 0.03:
            amount -= 1500  # receiving-bank fee taken out of the credit
            desc = f"STRIPE TRANSFER ST-{_rand_id(rng, 8).upper()} ID:{pid}"
            truth_exc.append(("deposit_amount_mismatch", pid))
        elif u < 0.90 * (1 - cfg["p_no_bank_ref"]):
            desc = f"STRIPE TRANSFER ST-{_rand_id(rng, 8).upper()} ID:{pid}"
        elif u < 0.90:
            desc = "STRIPE TRANSFER"
        else:
            desc = f"STRIPE TRNSFR {pid[:8]}"  # reference truncated by the bank
        links[pid] = bank_line(posted, amount, desc)
        if rng.random() < cfg["p_decoy"]:
            # unrelated credit with exactly the same amount, near the same date
            bank_line(cal.add(posted, rng.choice([0, 1])), p["amount_cents"],
                      f"ACH CREDIT {rng.choice(['ACME SUPPLY REFUND', 'INSURANCE CLAIM', 'TAX REFUND'])}")
        i += 1

    # an unexplained processor credit (e.g. another merchant account)
    lid = bank_line(start + timedelta(days=rng.randint(5, days - 5)), rng.randint(5000, 90000),
                    f"STRIPE TRANSFER ST-{_rand_id(rng, 8).upper()}")
    truth_exc.append(("unexplained_deposit", lid))

    # ordinary business noise
    d = start
    while d <= end:
        if cal.is_bday(d):
            if d.day in (1, 15):
                bank_line(d, -rng.randint(800000, 1200000), "PAYROLL GUSTO")
            if rng.random() < 0.3:
                bank_line(d, -rng.randint(2000, 90000), f"CARD PURCHASE {rng.choice(['AWS', 'OFFICE DEPOT', 'UPS'])}")
            if rng.random() < 0.1:
                bank_line(d, rng.randint(1000, 50000), "MOBILE DEPOSIT")
        d += timedelta(days=1)
    bank.sort(key=lambda b: (b["posted_on"], b["line_id"]))

    truth = {
        "seed": seed,
        "as_of": end.isoformat(),
        "order_charge": order_charge,
        "payout_deposit": links,
        "in_transit": sorted(in_transit),
        "posted_after_window": sorted(truth_late),
        "profile": profile,
        "exceptions": sorted(set(truth_exc)),
    }
    config = {"as_of": end.isoformat(), "processor_pattern": PROCESSOR_PATTERN,
              "max_posting_lag_bdays": 3, "fallback_window_minutes": 15}
    return {"orders": orders, "txns": txns, "payouts": payouts, "bank": bank,
            "truth": truth, "config": config}


def _fmt(v):
    if isinstance(v, datetime):
        return v.isoformat(timespec="seconds")
    if isinstance(v, date):
        return v.isoformat()
    return v


def _write_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: _fmt(r.get(k, "")) for k in fields})


def write_dataset(data: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    _write_csv(out / "orders.csv", ORDER_FIELDS, data["orders"])
    _write_csv(out / "processor_txns.csv", TXN_FIELDS, data["txns"])
    _write_csv(out / "payouts.csv", PAYOUT_FIELDS, data["payouts"])
    _write_csv(out / "bank_statement.csv", BANK_FIELDS, data["bank"])
    (out / "config.json").write_text(json.dumps(data["config"], indent=2) + "\n")
    (out / "truth.json").write_text(json.dumps(data["truth"], indent=2) + "\n")
