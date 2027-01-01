"""Sync simulator: several phones edit one shopping list while going on- and offline.

Every strategy runs the same schedule (action times, offline windows, lost
responses, clock skews, all from the seed). Only the sync design changes:

* ``cartsync``     ops + HLC + server clock correction + counter quantity (this project)
* ``hlc_nocorr``   ablation: same, but no clock correction / no clock_ahead rejection
* ``wallclock``    per-field last-writer-wins by each phone's wall clock, quantity a plain field
* ``whole_item``   typical REST client: PUT the whole item, server keeps the last arrival

Ground truth. Each user action is a *write* that records which earlier writes
its phone had seen. Metrics are measured against that, not against any
strategy's own rules:

* overwritten edits: a field ends on a value whose writer had been *seen* by
  someone who later wrote that field (a newer edit was lost to an older one),
  or a field's edits vanished entirely;
* quantity error: |shown quantity - max(0, sum of every +/- tap)| on visible items;
* stale wins: two edits to a field were concurrent (neither saw the other) and
  the one made more than 5 s later in real time lost;
* converged: after a final sync round every phone shows what the server shows.
"""
from __future__ import annotations

import copy
import heapq
import random
import statistics
from dataclasses import dataclass, field

from .merge import HLC, OpError, format_hlc, hlc_key, materialize, validate_op
from .protocol import MemoryBackend, handle_sync

LIST = "L"
BASE_MS = 1_767_225_600_000  # 2026-01-01T00:00Z; simulated time starts here
NAMES = ["milk", "eggs", "bread", "apples", "coffee", "rice", "tomatoes", "cheese", "yogurt",
         "onions", "pasta", "butter", "bananas", "tea", "oats", "lemons"]
FIELDS = ("name", "note", "checked", "deleted")
STRATEGIES = ("cartsync", "hlc_nocorr", "wallclock", "whole_item")
SCENARIOS = {
    "synced clocks": lambda rng, n: [0] * n,
    "typical skew (sd 15 s)": lambda rng, n: [int(rng.gauss(0, 15_000)) for _ in range(n)],
    "one phone 3 min behind": lambda rng, n: [-180_000] + [0] * (n - 1),
    "one phone 3 min ahead": lambda rng, n: [180_000] + [0] * (n - 1),
}


@dataclass
class Config:
    phones: int = 4
    duration_ms: int = 20 * 60_000
    mean_action_gap_ms: int = 20_000
    mean_online_ms: int = 120_000
    mean_offline_ms: int = 90_000
    sync_every_ms: int = 5_000
    response_loss: float = 0.10
    stale_margin_ms: int = 5_000


@dataclass
class Write:
    wid: str
    author: int
    t: int
    item: str
    field: str  # name/note/checked/deleted/qty
    delta: int = 0
    seen: frozenset = field(default_factory=frozenset)


# ------------------------------------------------------------------ schedule
def make_schedule(seed: int, cfg: Config):
    rng = random.Random(seed)
    events = []  # (t, order, phone, kind)
    windows = []
    for p in range(cfg.phones):
        t, online, spans = 0, True, []
        while t < cfg.duration_ms:
            d = int(rng.expovariate(1 / (cfg.mean_online_ms if online else cfg.mean_offline_ms)))
            spans.append((t, min(t + d, cfg.duration_ms), online))
            t += d
            online = not online
        windows.append(spans)
        t = int(rng.expovariate(1 / cfg.mean_action_gap_ms))
        while t < cfg.duration_ms:
            events.append((t, "act", p, rng.random()))
            t += int(rng.expovariate(1 / cfg.mean_action_gap_ms)) + 1
        t = rng.randrange(cfg.sync_every_ms)
        while t < cfg.duration_ms:
            events.append((t, "sync", p, rng.random()))
            t += cfg.sync_every_ms
    events.sort(key=lambda e: (e[0], e[2], e[1]))

    def online(p, t):
        for a, b, on in windows[p]:
            if a <= t < b:
                return on
        return True

    return events, online


# ------------------------------------------------------------------ op-based clients
def register_winners(ops):
    win = {}
    for op in ops:
        if op["kind"] != "set":
            continue
        k = (op["item"], op["field"])
        if k not in win or hlc_key(op["hlc"]) > hlc_key(win[k]["hlc"]):
            win[k] = op
    return win


def lww_view(ops):
    """wallclock baseline: every field (qty included) is a plain LWW register."""
    win = register_winners(ops)
    items = {}
    for (item, f), op in win.items():
        items.setdefault(item, {})[f] = op["value"]
    out = []
    for item, regs in sorted(items.items()):
        if "name" in regs and not regs.get("deleted", False):
            out.append({"id": item, "name": regs["name"], "note": regs.get("note", ""),
                        "qty": max(0, regs.get("qty", 0)), "checked": regs.get("checked", False)})
    return out


class OpClient:
    def __init__(self, idx, mode, skew, world):
        self.idx, self.mode, self.skew, self.world = idx, mode, skew, world
        self.node = f"p{idx}"
        self.now_t = 0
        self.hlc = HLC(self.node, lambda: self.now_t + self.skew)
        self.ops: dict[str, dict] = {}
        self.pending: list[str] = []
        self.cursor = 0
        self.n = 0
        self.items_n = 0
        self.max_remote = None
        self._view = None

    def view(self):
        if self._view is None:
            vals = self.ops.values()
            self._view = lww_view(vals) if self.mode == "wallclock" else materialize(vals)
        return self._view

    def _stamp(self):
        if self.mode == "wallclock":
            self.n += 1  # counter only disambiguates this phone's own ops
            return format_hlc(self.now_t + self.skew, self.n % 100000, self.node)
        return self.hlc.now()

    def _emit(self, item, write, **body):
        self.n += 0 if self.mode == "wallclock" else 1
        oid = f"{self.node}:{len(self.ops) + 1}"
        while oid in self.ops:
            oid = oid + "0"
        op = {"id": oid, "item": item, "hlc": self._stamp(), **body}
        self.ops[oid] = op
        self.pending.append(oid)
        self.world.op_write[oid] = write.wid
        self._view = None

    def new_item(self, name, wname, wqty):
        self.items_n += 1
        item = f"{self.node}:{self.items_n}"
        wname.item = wqty.item = item
        self._emit(item, wname, kind="set", field="name", value=name)
        if self.mode == "wallclock":
            self._emit(item, wqty, kind="set", field="qty", value=1)
        else:
            self._emit(item, wqty, kind="add", delta=1)
        return item

    def set_field(self, item, f, value, w):
        self._emit(item, w, kind="set", field=f, value=value)

    def add_qty(self, item, delta, current, w):
        if self.mode == "wallclock":
            self._emit(item, w, kind="set", field="qty", value=current + delta)
        else:
            self._emit(item, w, kind="add", delta=delta)

    def sync(self, server, lost):
        req = {"client": self.node, "since": self.cursor, "ops": [self.ops[i] for i in self.pending]}
        while True:
            resp = server.sync(req, self.now_t)
            if lost:
                return
            acc = set(resp["accepted"])
            retry = [r["id"] for r in resp["rejected"] if r["retry"]]
            self.pending = [i for i in self.pending if i not in acc and (i in retry)]
            if self.mode == "cartsync":
                self.hlc.offset_ms = resp["server_time"] - (self.now_t + self.skew)
            for op in resp["ops"]:
                if op["id"] not in self.ops:
                    self.ops[op["id"]] = op
                    self._view = None
                if self.mode != "wallclock":
                    if self.max_remote is None or hlc_key(op["hlc"]) > hlc_key(self.max_remote):
                        self.max_remote = op["hlc"]
                    self.hlc.observe(op["hlc"])
            if retry:  # clock was ahead: restart the clock from what others stamped, re-stamp
                self.hlc.pt, self.hlc.c = 0, 0
                if self.max_remote:
                    self.hlc.observe(self.max_remote)
                for i in self.pending:
                    self.ops[i] = {**self.ops[i], "hlc": self.hlc.now()}
                self._view = None
            self.cursor = resp["cursor"]
            if not resp["more"]:
                return
            req = {"client": self.node, "since": self.cursor, "ops": []}

    def observed_wids(self):
        return {self.world.op_write[i] for i in self.ops}

    # final state, for scoring
    def final(self):
        vals = list(self.ops.values())
        win = register_winners(vals)
        prov = {k: self.world.op_write[op["id"]] for k, op in win.items() if k[1] in FIELDS}
        return self.view(), prov


def _validate_wallclock(op):
    """wallclock baseline stores quantity as an absolute register value."""
    if op.get("kind") == "set" and op.get("field") == "qty":
        if not isinstance(op.get("value"), int):
            raise OpError("qty must be an integer")
        return dict(op)
    return validate_op(op)


class OpServer:
    def __init__(self, mode):
        self.backend = MemoryBackend()
        self.max_ahead = 60_000 if mode == "cartsync" else float("inf")
        self.validate = _validate_wallclock if mode == "wallclock" else validate_op

    def sync(self, req, t):
        resp = handle_sync(self.backend, LIST, req, t, self.max_ahead, validate=self.validate)
        assert not [r for r in resp["rejected"] if not r["retry"]], resp["rejected"]
        return resp


# ------------------------------------------------------------------ whole-item baseline
class ItemServer:
    def __init__(self):
        self.items = {}
        self.received = set()

    def put(self, puts):
        for item, snap, wids in puts:
            self.items[item] = copy.deepcopy(snap)
            self.received |= wids


class ItemClient:
    """Keeps a local copy; each action queues a PUT of the whole item."""

    def __init__(self, idx, world):
        self.idx, self.world = idx, world
        self.node = f"p{idx}"
        self.items = {}  # id -> {field: (value, wid)}
        self.pending = []
        self.items_n = 0
        self.seen = set()
        self.now_t = 0

    def view(self):
        out = []
        for item, f in sorted(self.items.items()):
            if not f["deleted"][0]:
                out.append({"id": item, "name": f["name"][0], "note": f["note"][0],
                            "qty": max(0, f["qty"][0]), "checked": f["checked"][0]})
        return out

    def _queue(self, item, wids):
        self.pending.append((item, copy.deepcopy(self.items[item]), frozenset(wids)))

    def new_item(self, name, wname, wqty):
        self.items_n += 1
        item = f"{self.node}:{self.items_n}"
        wname.item = wqty.item = item
        self.items[item] = {"name": (name, wname.wid), "note": ("", None), "checked": (False, None),
                            "deleted": (False, None), "qty": (1, wqty.wid)}
        self._queue(item, {wname.wid, wqty.wid})
        return item

    def set_field(self, item, f, value, w):
        self.items[item][f] = (value, w.wid)
        self._queue(item, {w.wid})

    def add_qty(self, item, delta, current, w):
        self.items[item]["qty"] = (self.items[item]["qty"][0] + delta, w.wid)
        self._queue(item, {w.wid})

    def sync(self, server, lost):
        server.put(self.pending)
        if lost:
            return  # keep pending: the next sync re-sends these (now stale) PUTs
        self.pending = []
        self.items = copy.deepcopy(server.items)
        self.seen |= server.received

    def observed_wids(self):
        own = {w for _, _, ws in self.pending for w in ws}
        return self.seen | own

    def final(self):
        prov = {}
        for item, f in self.items.items():
            for k in FIELDS:
                if f[k][1] is not None:
                    prov[(item, k)] = f[k][1]
        return self.view(), prov


# ------------------------------------------------------------------ run one
class World:
    def __init__(self):
        self.op_write = {}
        self.writes: dict[str, Write] = {}


def run_one(seed: int, strategy: str, skews: list[int], cfg: Config = Config()) -> dict:
    events, online = make_schedule(seed, cfg)
    world = World()
    rng = random.Random(seed * 7919 + 1)
    if strategy == "whole_item":
        server = ItemServer()
        phones = [ItemClient(i, world) for i in range(cfg.phones)]
    else:
        server = OpServer(strategy)
        phones = [OpClient(i, strategy, skews[i], world) for i in range(cfg.phones)]
    wcount = [0]
    seen_cache = {}

    def new_write(p, t, item, f, delta=0):
        wcount[0] += 1
        wid = f"w{wcount[0]}"
        w = Write(wid, p, t, item, f, delta, frozenset(phones[p].observed_wids()))
        world.writes[wid] = w
        return w

    def do_sync(p, t, lost):
        phones[p].now_t = BASE_MS + t
        phones[p].sync(server, lost)

    for t, kind, p, u in events:
        ph = phones[p]
        ph.now_t = BASE_MS + t
        if kind == "sync":
            if online(p, t):
                do_sync(p, t, u < cfg.response_loss)
            continue
        view = ph.view()
        r = rng.random()
        if not view or r < 0.15:
            name = rng.choice(NAMES)
            wn, wq = new_write(p, t, None, "name"), new_write(p, t, None, "qty", 1)
            ph.new_item(name, wn, wq)
        else:
            it = rng.choice(view)
            r = rng.random()
            if r < 0.35:
                ph.add_qty(it["id"], 1, it["qty"], new_write(p, t, it["id"], "qty", 1))
            elif r < 0.45 and it["qty"] > 1:
                ph.add_qty(it["id"], -1, it["qty"], new_write(p, t, it["id"], "qty", -1))
            elif r < 0.55:
                ph.set_field(it["id"], "name", f"{it['name'].split(' ')[0]} {rng.choice(['(big)', '(2)', '(organic)', '(x6)'])}",
                             new_write(p, t, it["id"], "name"))
            elif r < 0.65:
                ph.set_field(it["id"], "note", rng.choice(["brand X", "on offer", "ask Sam", "any", "cold aisle"]),
                             new_write(p, t, it["id"], "note"))
            elif r < 0.92:
                ph.set_field(it["id"], "checked", not it["checked"], new_write(p, t, it["id"], "checked"))
            else:
                ph.set_field(it["id"], "deleted", True, new_write(p, t, it["id"], "deleted"))
        if online(p, t):
            do_sync(p, t, rng.random() < cfg.response_loss)

    # final: everyone online, no losses, three rounds
    t_end = cfg.duration_ms + 1000
    for rnd in range(3):
        for p in range(cfg.phones):
            do_sync(p, t_end + rnd * 10 + p, False)
    return score(world, phones, cfg)


def score(world, phones, cfg):
    ref_view, prov = phones[0].final()
    converged = all(ph.final()[0] == ref_view for ph in phones)
    by_field = {}
    for w in world.writes.values():
        by_field.setdefault((w.item, w.field), []).append(w)
    overwritten = conflict_fields = stale = concurrent_fields = 0
    for (item, f), ws in by_field.items():
        if f == "qty":
            continue
        maximal = [w for w in ws if not any(w.wid in o.seen for o in ws if o is not w)]
        winner = prov.get((item, f))
        if len(ws) >= 2:
            conflict_fields += 1
        lost = winner is None or winner not in {w.wid for w in maximal}
        if lost:
            overwritten += 1
        if len(maximal) >= 2:
            concurrent_fields += 1
            if not lost:
                wt = world.writes[winner].t
                if max(w.t for w in maximal) - wt > cfg.stale_margin_ms:
                    stale += 1
    intended = {}
    for w in world.writes.values():
        if w.field == "qty":
            intended[w.item] = intended.get(w.item, 0) + w.delta
    qty_err = sum(abs(it["qty"] - max(0, intended.get(it["id"], 0))) for it in ref_view)
    qty_wrong = sum(1 for it in ref_view if it["qty"] != max(0, intended.get(it["id"], 0)))
    return {
        "writes": len(world.writes),
        "fields_edited": sum(1 for (i, f) in by_field if f != "qty"),
        "conflict_fields": conflict_fields,
        "overwritten": overwritten,
        "concurrent_fields": concurrent_fields,
        "stale_wins": stale,
        "visible_items": len(ref_view),
        "qty_error": qty_err,
        "qty_wrong_items": qty_wrong,
        "converged": converged,
    }


def run_all(seeds: int = 20, cfg: Config = Config()) -> dict:
    results = {}
    for scen, make in SCENARIOS.items():
        for s in range(seeds):
            skews = make(random.Random(10_000 + s), cfg.phones)
            for strat in STRATEGIES:
                results.setdefault((scen, strat), []).append(run_one(s, strat, skews, cfg))
    return results


def _fmt(vals):
    m = statistics.mean(vals)
    return f"{m:.1f} [{min(vals)}–{max(vals)}]"


def report(results: dict, seeds: int) -> str:
    cfg = Config()
    lines = [
        "# cartsync benchmark",
        "",
        f"{cfg.phones} phones, {cfg.duration_ms // 60000} simulated minutes, an action every ~{cfg.mean_action_gap_ms // 1000} s per phone,"
        f" offline windows (mean {cfg.mean_offline_ms // 1000} s off / {cfg.mean_online_ms // 1000} s on),"
        f" {int(cfg.response_loss * 100)}% of sync responses lost, {seeds} seeds per scenario."
        " Same schedule for every strategy. Cells: mean [min–max] per run.",
        "",
        "Overwritten = fields that ended on an edit someone had already seen and replaced (or whose edits vanished). "
        "Qty error = sum over visible items of |shown − intended| where intended is the sum of every tap. "
        "Stale wins = concurrent edits where the one made >5 s later in real time lost.",
        "",
    ]
    for scen in SCENARIOS:
        lines += [f"## {scen}", "",
                  "| strategy | writes | fields with ≥2 edits | overwritten | qty error | items with wrong qty | stale wins / concurrent | converged |",
                  "|---|---|---|---|---|---|---|---|"]
        for strat in STRATEGIES:
            rs = results[(scen, strat)]
            g = lambda k: [r[k] for r in rs]
            lines.append(
                f"| {strat} | {statistics.mean(g('writes')):.0f} | {statistics.mean(g('conflict_fields')):.1f} | "
                f"{_fmt(g('overwritten'))} | {_fmt(g('qty_error'))} | {_fmt(g('qty_wrong_items'))} | "
                f"{sum(g('stale_wins'))} / {sum(g('concurrent_fields'))} | {sum(g('converged'))}/{len(rs)} |"
            )
        lines.append("")
    return "\n".join(lines)
