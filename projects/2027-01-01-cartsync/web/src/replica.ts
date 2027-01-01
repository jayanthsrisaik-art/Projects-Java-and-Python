// One phone's copy of a list: local ops, a persisted queue of unsent ops, and sync.
import { HLC, Item, Op, SetField, compareHlc, materialize } from "./core.js";

export interface KV {
  get(key: string): string | null;
  set(key: string, value: string): void;
}

export type SyncRequest = { client: string; since: number; ops: Op[] };
export type Rejection = { id: string | null; reason: string; retry: boolean };
export type SyncResponse = {
  server_time: number;
  cursor: number;
  more: boolean;
  accepted: string[];
  rejected: Rejection[];
  ops: Op[];
};
export type Transport = (listId: string, req: SyncRequest) => Promise<SyncResponse>;

type Saved = {
  ops: Op[];
  pending: string[];
  cursor: number;
  offset: number;
  next: number;
  pt: number;
  c: number;
  maxRemote: string | null;
};

export const MAX_PUSH = 500;

export class Replica {
  private ops = new Map<string, Op>();
  private pending: string[] = [];
  private cursor = 0;
  private next = 1;
  private maxRemote: string | null = null;
  private hlc: HLC;
  private cached: Item[] | null = null;
  /** Local changes the server refused for good (e.g. invalid); shown to the user. */
  dropped: Rejection[] = [];

  constructor(readonly listId: string, readonly client: string, private kv: KV, private clock: () => number = () => Date.now()) {
    this.hlc = new HLC(client, clock);
    this.load();
  }

  /**
   * Re-read state from storage. Called before every change and after every
   * network round trip, so two tabs of the same browser (same client id,
   * same storage) never overwrite each other's ops or reuse an op id.
   */
  load(): void {
    const raw = this.kv.get(this.key());
    if (raw) {
      const s = JSON.parse(raw) as Saved;
      this.ops = new Map();
      for (const op of s.ops) this.ops.set(op.id, op);
      this.pending = s.pending;
      this.cursor = s.cursor;
      this.next = s.next;
      this.maxRemote = s.maxRemote;
      this.hlc.offsetMs = s.offset;
      this.hlc.pt = s.pt;
      this.hlc.c = s.c;
      this.cached = null;
    }
  }

  private key(): string {
    return `cartsync:list:${this.listId}:${this.client}`;
  }

  private save(): void {
    const s: Saved = {
      ops: [...this.ops.values()],
      pending: this.pending,
      cursor: this.cursor,
      offset: this.hlc.offsetMs,
      next: this.next,
      pt: this.hlc.pt,
      c: this.hlc.c,
      maxRemote: this.maxRemote,
    };
    this.kv.set(this.key(), JSON.stringify(s));
  }

  get pendingCount(): number {
    return this.pending.length;
  }

  get clockOffsetMs(): number {
    return this.hlc.offsetMs;
  }

  view(): Item[] {
    if (!this.cached) this.cached = materialize(this.ops.values());
    return this.cached;
  }

  private newId(): string {
    // callers run load() first (emit/addItem), so `next` is the latest across tabs
    return `${this.client}:${this.next++}`;
  }

  private emit(item: string, body: { kind: "set"; field: SetField; value: string | boolean } | { kind: "add"; delta: number }): void {
    this.load();
    const op = { id: this.newId(), item, hlc: this.hlc.now(), ...body } as Op;
    this.ops.set(op.id, op);
    this.pending.push(op.id);
    this.cached = null;
    this.save();
  }

  addItem(name: string, qty = 1): string {
    const clean = name.trim();
    if (!clean || clean.length > 200) throw new Error("name must be 1-200 characters");
    this.load();
    const item = this.newId();
    this.save();
    this.emit(item, { kind: "set", field: "name", value: clean });
    if (qty !== 0) this.emit(item, { kind: "add", delta: qty });
    return item;
  }

  rename(item: string, name: string): void {
    const clean = name.trim();
    if (!clean || clean.length > 200) throw new Error("name must be 1-200 characters");
    this.emit(item, { kind: "set", field: "name", value: clean });
  }

  setNote(item: string, note: string): void {
    if (note.length > 500) throw new Error("note must be at most 500 characters");
    this.emit(item, { kind: "set", field: "note", value: note });
  }

  setChecked(item: string, checked: boolean): void {
    this.emit(item, { kind: "set", field: "checked", value: checked });
  }

  bump(item: string, delta: number): void {
    if (!Number.isInteger(delta) || delta === 0 || Math.abs(delta) > 99) throw new Error("bad delta");
    this.emit(item, { kind: "add", delta });
  }

  remove(item: string): void {
    this.emit(item, { kind: "set", field: "deleted", value: true });
  }

  clearChecked(): number {
    const done = this.view().filter((i) => i.checked);
    for (const i of done) this.remove(i.id);
    return done.length;
  }

  /** Push pending ops and pull new ones. Throws if the transport fails; state is then unchanged. */
  async sync(transport: Transport): Promise<{ pushed: number; pulled: number }> {
    let pushed = 0;
    let pulled = 0;
    for (let round = 0; round < 20; round++) {
      const batch = this.pending.slice(0, MAX_PUSH);
      const req: SyncRequest = { client: this.client, since: this.cursor, ops: batch.map((id) => this.ops.get(id)!) };
      const t0 = this.clock();
      const resp = await transport(this.listId, req);
      const t1 = this.clock();
      this.load(); // another tab may have changed things while we waited
      // Learn the server clock (midpoint of the round trip) so new stamps use server-aligned time.
      this.hlc.offsetMs = Math.round(resp.server_time - (t0 + t1) / 2);
      const accepted = new Set(resp.accepted);
      const retry = new Set<string>();
      const drop = new Set<string>();
      for (const r of resp.rejected) {
        if (r.id === null) continue;
        if (r.retry) retry.add(r.id);
        else {
          drop.add(r.id);
          this.dropped.push(r);
        }
      }
      pushed += accepted.size;
      this.pending = this.pending.filter((id) => !accepted.has(id) && !drop.has(id));
      for (const id of drop) this.ops.delete(id);
      for (const op of resp.ops) {
        if (!this.ops.has(op.id)) {
          this.ops.set(op.id, op);
          pulled++;
        }
        if (!this.maxRemote || compareHlc(op.hlc, this.maxRemote) > 0) this.maxRemote = op.hlc;
        this.hlc.observe(op.hlc);
      }
      if (retry.size > 0) {
        // Our clock ran ahead of the server. Pending ops were never stored anywhere,
        // so re-stamping them with the corrected clock cannot make replicas diverge.
        this.hlc.pt = 0;
        this.hlc.c = 0;
        if (this.maxRemote) this.hlc.observe(this.maxRemote);
        for (const id of this.pending) {
          const op = this.ops.get(id)!;
          this.ops.set(id, { ...op, hlc: this.hlc.now() });
        }
      }
      this.cursor = resp.cursor;
      this.cached = null;
      this.save();
      const morePending = this.pending.length > 0 && (retry.size > 0 || batch.length === MAX_PUSH);
      if (!resp.more && !morePending) break;
    }
    return { pushed, pulled };
  }
}
