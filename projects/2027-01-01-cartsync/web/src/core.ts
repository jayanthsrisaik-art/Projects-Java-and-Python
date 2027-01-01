// Merge rules shared with cartsync/merge.py. Both are checked against samples/vectors.json.

export type SetField = "name" | "note" | "checked" | "deleted";
export type SetOp = { id: string; item: string; hlc: string; kind: "set"; field: SetField; value: string | boolean };
export type AddOp = { id: string; item: string; hlc: string; kind: "add"; delta: number };
export type Op = SetOp | AddOp;
export type Item = { id: string; name: string; note: string; qty: number; checked: boolean };

export const PT_WIDTH = 15;
export const COUNTER_WIDTH = 5;
const MAX_COUNTER = 10 ** COUNTER_WIDTH - 1;
export const NODE_RE = /^[A-Za-z0-9_]{1,32}$/;
const HLC_RE = /^([0-9]{15})-([0-9]{5})-([A-Za-z0-9_]{1,32})$/;
const REVIVING = new Set(["name", "note"]);

export type Stamp = [number, number, string];

export function formatHlc(pt: number, c: number, node: string): string {
  return `${String(pt).padStart(PT_WIDTH, "0")}-${String(c).padStart(COUNTER_WIDTH, "0")}-${node}`;
}

export function parseHlc(s: string): Stamp {
  const m = HLC_RE.exec(s);
  if (!m) throw new Error(`bad hlc ${s}`);
  return [Number(m[1]), Number(m[2]), m[3]];
}

export function compareStamps(a: Stamp, b: Stamp): number {
  if (a[0] !== b[0]) return a[0] < b[0] ? -1 : 1;
  if (a[1] !== b[1]) return a[1] < b[1] ? -1 : 1;
  return a[2] === b[2] ? 0 : a[2] < b[2] ? -1 : 1;
}

export function compareHlc(a: string, b: string): number {
  return compareStamps(parseHlc(a), parseHlc(b));
}

/** Hybrid logical clock; see cartsync/merge.py for the rules. */
export class HLC {
  pt = 0;
  c = 0;
  constructor(readonly node: string, private clock: () => number, public offsetMs = 0) {
    if (!NODE_RE.test(node)) throw new Error(`bad node id ${node}`);
  }
  private phys(): number {
    return Math.floor(this.clock()) + this.offsetMs;
  }
  now(): string {
    const p = this.phys();
    if (p > this.pt) {
      this.pt = p;
      this.c = 0;
    } else {
      this.c += 1;
      if (this.c > MAX_COUNTER) {
        this.pt += 1;
        this.c = 0;
      }
    }
    return formatHlc(this.pt, this.c, this.node);
  }
  observe(stamp: string): void {
    const [rpt, rc] = parseHlc(stamp);
    const p = this.phys();
    const newPt = Math.max(this.pt, rpt, p);
    if (newPt === this.pt && newPt === rpt) this.c = Math.max(this.c, rc);
    else if (newPt === rpt) this.c = rc;
    else if (newPt !== this.pt) this.c = 0;
    this.pt = newPt;
  }
}

/** JSON with sorted keys and no spaces, matching Python's json.dumps(sort_keys=True, separators=(",", ":")). */
export function canonical(op: Op): string {
  const o = op as unknown as Record<string, unknown>;
  return "{" + Object.keys(o).sort().map((k) => JSON.stringify(k) + ":" + JSON.stringify(o[k])).join(",") + "}";
}

type Acc = { first: Stamp; regs: Map<string, [Stamp, string | boolean]>; qty: number; revive: Stamp | null };

export function materialize(ops: Iterable<Op>): Item[] {
  const unique = new Map<string, Op>();
  for (const op of ops) {
    const prev = unique.get(op.id);
    if (!prev || canonical(op) < canonical(prev)) unique.set(op.id, op);
  }
  const items = new Map<string, Acc>();
  for (const op of unique.values()) {
    const k = parseHlc(op.hlc);
    let it = items.get(op.item);
    if (!it) {
      it = { first: k, regs: new Map(), qty: 0, revive: null };
      items.set(op.item, it);
    } else if (compareStamps(k, it.first) < 0) it.first = k;
    let reviving: boolean;
    if (op.kind === "add") {
      it.qty += op.delta;
      reviving = true;
    } else {
      const cur = it.regs.get(op.field);
      if (!cur || compareStamps(k, cur[0]) > 0) it.regs.set(op.field, [k, op.value]);
      reviving = REVIVING.has(op.field);
    }
    if (reviving && (!it.revive || compareStamps(k, it.revive) > 0)) it.revive = k;
  }
  const rows = [...items.entries()].sort((a, b) => compareStamps(a[1].first, b[1].first) || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  const out: Item[] = [];
  for (const [id, it] of rows) {
    const name = it.regs.get("name");
    if (!name) continue;
    const del = it.regs.get("deleted");
    if (del && del[1] === true && !(it.revive && compareStamps(it.revive, del[0]) > 0)) continue;
    out.push({
      id,
      name: name[1] as string,
      note: (it.regs.get("note")?.[1] as string | undefined) ?? "",
      qty: Math.max(0, it.qty),
      checked: it.regs.get("checked")?.[1] === true,
    });
  }
  return out;
}
