"""Three-way reconciliation: orders <-> processor charges, payout integrity,
payouts <-> bank deposits.

Every decision is recorded with the method that made it, and anything the
matcher cannot settle becomes an exception with a reason instead of a guess.
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import combinations

from .bizdays import Calendar

REF_RE = re.compile(r"^(?:ord(?:er)?[-_ ]?|#)?0*(\d+)$", re.IGNORECASE)
FULL_PAYOUT_RE = re.compile(r"\bpo_[A-Za-z0-9]{14}\b")
PARTIAL_PAYOUT_RE = re.compile(r"\bpo_[A-Za-z0-9]{1,13}\b")

MAX_COMPONENT = 12   # payouts per ambiguity component searched exhaustively
MAX_BATCH = 3        # payouts the bank may combine into one credit


def normalize_ref(ref: str) -> int | None:
    """'ORD-000123', 'ord000123', '000123', '#123' -> 123; anything else -> None."""
    m = REF_RE.match(ref.strip())
    return int(m.group(1)) if m else None


@dataclass
class Result:
    order_links: list = field(default_factory=list)    # (order_id, txn_id, method)
    deposit_links: list = field(default_factory=list)  # (payout_id, line_id, method)
    exceptions: list = field(default_factory=list)     # (type, key, detail, amount_cents)
    payout_status: dict = field(default_factory=dict)  # payout_id -> status

    def exc(self, typ: str, key: str, detail: str, amount: int = 0) -> None:
        self.exceptions.append((typ, key, detail, amount))


# --------------------------------------------------------------------------- orders
def match_orders(conn: sqlite3.Connection, cfg: dict, res: Result) -> None:
    window = cfg.get("fallback_window_minutes", 15) * 60
    orders = {r[0]: r for r in conn.execute(
        "SELECT order_id, customer_email, amount_cents, created_at FROM orders")}
    by_number = {}
    for oid in orders:
        n = normalize_ref(oid)
        if n is not None:
            by_number[n] = oid
    charges = conn.execute(
        "SELECT txn_id, reference, customer_email, amount_cents, created_at FROM txns "
        "WHERE type = 'charge' ORDER BY created_at, txn_id").fetchall()

    linked: dict[str, list] = defaultdict(list)  # order_id -> [(created, txn_id, amount, method)]
    unresolved = []
    for txn_id, ref, cust, amount, created in charges:
        n = normalize_ref(ref) if ref else None
        if n is not None and n in by_number:
            linked[by_number[n]].append((created, txn_id, amount, "reference"))
        else:
            unresolved.append((txn_id, ref, cust, amount, created))

    # Fallback for charges whose reference is missing or unknown: same customer,
    # created shortly after the order, and the order has no charge yet.
    by_customer = defaultdict(list)
    for oid, cust, amount, created in orders.values():
        by_customer[cust].append((oid, amount, datetime.fromisoformat(created)))
    for txn_id, ref, cust, amount, created in unresolved:
        t = datetime.fromisoformat(created)
        near = [(oid, oamt) for oid, oamt, ot in by_customer.get(cust, [])
                if 0 <= (t - ot).total_seconds() <= window]
        cands = [c for c in near if c[0] not in linked]
        if not cands:
            # every nearby order already has a charge: a same-amount one is a repeat charge
            cands = [c for c in near if c[1] == amount]
        if len(cands) > 1:  # amount breaks the tie only if it is decisive
            exact = [c for c in cands if c[1] == amount]
            cands = exact if len(exact) == 1 else cands
        if len(cands) == 1:
            linked[cands[0][0]].append((created, txn_id, amount, "customer_time"))
        elif len(cands) > 1:
            res.exc("ambiguous_charge", txn_id,
                    f"{len(cands)} candidate orders for {cust}: "
                    + ", ".join(c[0] for c in cands), amount)
        else:
            res.exc("charge_without_order", txn_id,
                    f"reference {ref!r} matches no order and no customer/time candidate", amount)

    for oid, (_, _, oamt, _) in sorted(orders.items()):
        got = linked.get(oid)
        if not got:
            res.exc("order_without_charge", oid, "no processor charge found", oamt)
            continue
        got = sorted(got)  # earliest charge is the primary one
        _, txn_id, amount, method = got[0]
        res.order_links.append((oid, txn_id, method))
        if len(got) > 1:
            extra = sum(g[2] for g in got[1:])
            res.exc("duplicate_charge", oid,
                    f"charged {len(got)} times: " + ", ".join(g[1] for g in got), extra)
        if amount != oamt:
            res.exc("amount_mismatch", oid,
                    f"order {oamt} vs charge {amount} ({txn_id})", amount - oamt)


# --------------------------------------------------------------------------- payouts
def check_payout_totals(conn: sqlite3.Connection, res: Result) -> None:
    rows = conn.execute("""
        SELECT p.payout_id, p.amount_cents, COALESCE(SUM(t.net_cents), 0), COUNT(t.txn_id)
        FROM payouts p LEFT JOIN txns t ON t.payout_id = p.payout_id
        GROUP BY p.payout_id ORDER BY p.payout_id""").fetchall()
    for pid, amount, net, n in rows:
        if amount != net:
            res.exc("payout_total_mismatch", pid,
                    f"payout {amount} vs {n} exported txns netting {net}", amount - net)


def _optimal_matchings(payouts, edges):
    """All max-cardinality, min-cost matchings of one component.

    payouts: list of payout ids; edges: payout -> [(deposit, cost)].
    Returns (list of matchings as frozenset of (payout, deposit)).
    """
    best = [(-1, 0)]
    sols: list = []

    def rec(i, used, chosen, cost):
        if i == len(payouts):
            key = (len(chosen), -cost)
            if key > best[0]:
                best[0] = key
                sols.clear()
            if key == best[0]:
                sols.append(frozenset(chosen))
            return
        # bound: even matching every remaining payout cannot beat best
        if len(chosen) + (len(payouts) - i) < best[0][0]:
            return
        p = payouts[i]
        for dep, c in edges[p]:
            if dep not in used:
                used.add(dep)
                chosen.append((p, dep))
                rec(i + 1, used, chosen, cost + c)
                chosen.pop()
                used.discard(dep)
        rec(i + 1, used, chosen, cost)

    rec(0, set(), [], 0)
    return list(set(sols))


def match_deposits(conn: sqlite3.Connection, cfg: dict, cal: Calendar, res: Result) -> None:
    as_of = date.fromisoformat(cfg["as_of"])
    lag = cfg.get("max_posting_lag_bdays", 3)
    proc = re.compile(cfg.get("processor_pattern", r"\bSTRIPE\b"), re.IGNORECASE)

    payouts = {pid: (amt, date.fromisoformat(arr)) for pid, amt, arr in conn.execute(
        "SELECT payout_id, amount_cents, arrival_date FROM payouts ORDER BY arrival_date, payout_id")}
    deposits = {lid: (amt, date.fromisoformat(d), desc) for lid, d, amt, desc in conn.execute(
        "SELECT line_id, posted_on, amount_cents, description FROM bank "
        "WHERE amount_cents > 0 ORDER BY posted_on, line_id") if proc.search(desc)}

    done_p: set[str] = set()
    done_d: set[str] = set()

    def link(pid, lid, method):
        res.deposit_links.append((pid, lid, method))
        res.payout_status[pid] = "deposited"
        done_p.add(pid)
        done_d.add(lid)

    # 1) full payout id in the bank description: authoritative, amount checked after
    for lid, (amt, posted, desc) in deposits.items():
        ids = [i for i in FULL_PAYOUT_RE.findall(desc) if i in payouts]
        if len(ids) != 1:
            continue
        pid = ids[0]
        if pid in done_p:
            res.exc("duplicate_deposit", lid, f"{pid} already matched to another credit", amt)
            done_d.add(lid)
            continue
        link(pid, lid, "reference")
        if amt != payouts[pid][0]:
            res.exc("deposit_amount_mismatch", pid,
                    f"payout {payouts[pid][0]} vs bank {amt} on {lid}", amt - payouts[pid][0])

    # 2) exact amount inside the posting window, solved as an assignment problem
    def in_window(arrival: date, posted: date) -> int | None:
        k = cal.diff(arrival, posted)
        return k if 0 <= k <= lag else None

    edges: dict[str, list] = defaultdict(list)
    for pid, (pamt, arr) in payouts.items():
        if pid in done_p:
            continue
        for lid, (damt, posted, desc) in deposits.items():
            if lid in done_d or damt != pamt:
                continue
            k = in_window(arr, posted)
            if k is None:
                continue
            hints = PARTIAL_PAYOUT_RE.findall(desc)
            if hints and not any(pid.startswith(h) for h in hints):
                continue  # truncated reference points at a different payout
            edges[pid].append((lid, k * 10 + (0 if hints else 5)))

    # connected components over shared deposits
    parent: dict[str, str] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for pid, es in edges.items():
        for lid, _ in es:
            parent[find("P" + pid)] = find("D" + lid)
    comps = defaultdict(list)
    for pid in edges:
        comps[find("P" + pid)].append(pid)

    for comp in comps.values():
        if len(comp) > MAX_COMPONENT:
            for pid in comp:
                res.exc("ambiguous_match", pid, f"component of {len(comp)} payouts too large", payouts[pid][0])
            continue
        sols = _optimal_matchings(sorted(comp), edges)
        agreed = frozenset.intersection(*sols) if sols else frozenset()
        for pid, lid in sorted(agreed):
            link(pid, lid, "amount_window")
        if len(sols) > 1:
            unsure = {p for s in sols for p, _ in s} - {p for p, _ in agreed}
            for pid in sorted(unsure):
                opts = sorted({d for s in sols for p, d in s if p == pid})
                res.exc("ambiguous_match", pid,
                        "equally good deposits: " + ", ".join(opts), payouts[pid][0])
                done_p.add(pid)
                res.payout_status[pid] = "ambiguous"
            for s in sols:
                for p, d in s:
                    if p in unsure:
                        done_d.add(d)

    # 3) one credit covering several payouts (bank batching)
    for lid, (damt, posted, desc) in deposits.items():
        if lid in done_d:
            continue
        pool = [p for p, (pamt, arr) in payouts.items()
                if p not in done_p and in_window(arr, posted) is not None and 0 < pamt < damt]
        found = []
        for size in range(2, MAX_BATCH + 1):
            for combo in combinations(pool, size):
                if sum(payouts[p][0] for p in combo) == damt:
                    found.append(combo)
            if found:
                break
        if len(found) == 1:
            for pid in found[0]:
                link(pid, lid, "batched")
        elif len(found) > 1:
            res.exc("ambiguous_batch", lid,
                    f"{len(found)} payout combinations sum to {damt}", damt)
            done_d.add(lid)

    # 4) leftovers
    for pid, (pamt, arr) in payouts.items():
        if pid in done_p or pid in res.payout_status:
            continue
        if cal.add(arr, lag) <= as_of:
            res.payout_status[pid] = "missing"
            res.exc("payout_not_deposited", pid,
                    f"expected {arr} (+{lag} business days), no matching credit by {as_of}", pamt)
        else:
            res.payout_status[pid] = "in_transit"
    for lid, (damt, posted, desc) in deposits.items():
        if lid not in done_d:
            res.exc("unexplained_deposit", lid, f"processor credit {desc!r} matches no payout", damt)


def reconcile(conn: sqlite3.Connection, cfg: dict, cal: Calendar | None = None) -> Result:
    cal = cal or Calendar()
    res = Result()
    match_orders(conn, cfg, res)
    check_payout_totals(conn, res)
    match_deposits(conn, cfg, cal, res)
    res.exceptions.sort(key=lambda e: (e[0], e[1]))
    return res
