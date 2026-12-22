"""Synthetic trace generator with exact ground truth.

A small checkout service graph is simulated in true time (integer
microseconds). Because the simulator knows which call each span was waiting
for, it records the true critical-path time per span *independently* of the
extraction algorithm. Each service then writes its timestamps with its own
clock offset, which is what an analysis tool actually sees.

The random draws happen in a fixed order regardless of ``speedup``, so the
same seed with a sped-up operation replays the same request with only that
operation's own work changed. This gives ground-truth "what if we made X
faster" answers.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from .model import Span

Dist = Callable[[random.Random], float]  # milliseconds


def U(a: float, b: float) -> Dist:
    return lambda r: r.uniform(a, b)


def mix(p: float, a: Dist, b: Dist) -> Dist:
    def draw(r: random.Random) -> float:
        u, x, y = r.random(), a(r), b(r)  # always consume the same draws
        return x if u < p else y
    return draw


@dataclass
class Node:
    service: str
    name: str
    pre: Dist
    post: Dist = field(default=U(0.0, 0.0))
    stages: list[list["Call"]] = field(default_factory=list)

    @property
    def op(self) -> str:
        return f"{self.service}:{self.name}"


@dataclass
class Call:
    node: Node
    mode: str = "rpc"  # rpc | bare | internal | async  (bare = RPC whose caller records no client span)
    repeat: int = 1


def checkout_topology(bare: tuple[str, ...] = ()) -> Node:
    """Checkout request graph. Services named in ``bare`` are called without a client span."""
    def rpc(node: Node, repeat: int = 1) -> Call:
        return Call(node, "bare" if node.service in bare else "rpc", repeat)

    db = Node("cartdb", "query", U(4, 9))
    cart = Node("cart", "get", U(0.5, 1.5), U(0.3, 0.8), [[rpc(db)]])
    tax = Node("tax", "calc", mix(0.7, U(6, 12), U(35, 70)))
    pricing = Node("pricing", "quote", U(1, 3), U(0.5, 1), [[rpc(tax)]])
    inventory = Node("inventory", "check", U(10, 20))
    recs = Node("recs", "suggest", U(14, 26))
    auth = Node("auth", "verify", U(2, 6))
    render = Node("gateway", "render", U(5, 9))
    email = Node("email", "send", U(60, 140))
    return Node("gateway", "GET /checkout", U(1, 3), U(0.5, 1.5), [
        [rpc(auth)],
        [rpc(cart), rpc(pricing), rpc(inventory, repeat=6), rpc(recs)],
        [Call(render, "internal"), Call(email, "async")],
    ])


PARTIAL = ("inventory", "recs", "tax")  # the benchmark's uninstrumented callers


def server_ops(root: Node) -> list[str]:
    seen: list[str] = []
    stack = [root]
    while stack:
        n = stack.pop()
        if n.op not in seen:
            seen.append(n.op)
        for stage in n.stages:
            stack.extend(c.node for c in stage)
    return sorted(seen)


def services(root: Node) -> list[str]:
    return sorted({op.split(":", 1)[0] for op in server_ops(root)})


def _us(ms: float) -> int:
    return max(0, round(ms * 1000))


class _Sim:
    def __init__(self, rng, trace_id, offsets, speedup, net_ms):
        self.rng, self.trace_id = rng, trace_id
        self.offsets, self.speedup, self.net_ms = offsets, speedup, net_ms
        self.spans: list[Span] = []
        self.n = 0

    def new_id(self) -> str:
        self.n += 1
        return f"{self.n:06x}"

    def net(self) -> int:
        lo, mean_extra = self.net_ms
        return _us(lo + self.rng.expovariate(1.0 / mean_extra))

    def emit(self, sid, parent, service, name, kind, t0, t1) -> None:
        off = self.offsets.get(service, 0)
        self.spans.append(Span(self.trace_id, sid, parent, service, name, kind, t0 + off, t1 + off))

    def run(self, node: Node, kind: str, parent: str | None, t: int) -> tuple[int, dict[str, int]]:
        sid = self.new_id()
        factor = self.speedup.get(node.op, 1.0)
        pre_raw, post_raw = node.pre(self.rng), node.post(self.rng)
        pre, post = _us(pre_raw * factor), _us(post_raw * factor)
        cp = {sid: pre + post}
        cur = t + pre
        for stage in node.stages:
            results: list[tuple[int, dict[str, int]]] = []
            for call in stage:
                for _ in range(call.repeat):
                    if call.mode == "internal":
                        results.append(self.run(call.node, "internal", sid, cur))
                    elif call.mode == "rpc":
                        cid = self.new_id()
                        n1 = self.net()
                        end_s, sub = self.run(call.node, "server", cid, cur + n1)
                        end = end_s + self.net()
                        self.emit(cid, sid, node.service, f"call {call.node.service}", "client", cur, end)
                        sub = dict(sub)
                        sub[cid] = (end - cur) - (end_s - cur - n1)
                        results.append((end, sub))
                    elif call.mode == "bare":
                        n1 = self.net()
                        end_s, sub = self.run(call.node, "server", sid, cur + n1)
                        end = end_s + self.net()
                        sub = dict(sub)
                        sub[sid] = sub.get(sid, 0) + (end - end_s) + n1  # network time stays with the caller
                        results.append((end, sub))
                    elif call.mode == "async":
                        pid = self.new_id()
                        pub = _us(self.rng.uniform(0.2, 0.5))
                        queue = _us(self.rng.uniform(2, 50))
                        self.emit(pid, sid, node.service, f"publish {call.node.service}", "producer", cur, cur + pub)
                        self.run(call.node, "consumer", pid, cur + queue)  # never blocks the request
                        results.append((cur + pub, {pid: pub}))
                    else:
                        raise ValueError(call.mode)
            stage_end = max(e for e, _ in results)
            critical = [sub for e, sub in results if e == stage_end][-1]
            for k, v in critical.items():
                cp[k] = cp.get(k, 0) + v
            cur = stage_end
        end = cur + post
        self.emit(sid, parent, node.service, node.name, kind, t, end)
        return end, cp


@dataclass
class SynthTrace:
    trace_id: str
    spans: list[Span]
    truth: dict[str, int]  # true critical-path microseconds per span id
    latency: int


def simulate(root: Node, n: int, seed: int, offsets: dict[str, int] | None = None,
             speedup: dict[str, float] | None = None, net_ms=(0.2, 0.8)) -> list[SynthTrace]:
    rng = random.Random(seed)
    offsets, speedup = offsets or {}, speedup or {}
    out = []
    t0 = 1_766_400_000_000_000  # 2025-12-22T00:00:00Z in us; any epoch works
    for i in range(n):
        tid = f"t{seed:03d}-{i:05d}"
        sim = _Sim(rng, tid, offsets, speedup, net_ms)
        start = t0 + i * 1_000_000
        end, cp = sim.run(root, "server", None, start)
        cp = {k: v for k, v in cp.items() if v}
        spans = sorted(sim.spans, key=lambda s: (s.start, s.span_id))
        out.append(SynthTrace(tid, spans, cp, end - start))
    return out


def random_offsets(root: Node, max_skew_ms: float, seed: int) -> dict[str, int]:
    rng = random.Random(seed * 7919 + 1)
    return {svc: _us(0) if max_skew_ms == 0 else round(rng.uniform(-max_skew_ms, max_skew_ms) * 1000)
            for svc in services(root)}
