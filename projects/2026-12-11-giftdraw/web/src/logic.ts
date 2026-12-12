// Pure helpers for the UI: routing, token storage and human-readable summaries.
// Tokens live in the URL fragment (never sent to the server) and localStorage.

export type Route =
  | { page: "home" }
  | { page: "admin"; exchangeId: string; token?: string }
  | { page: "join"; code: string }
  | { page: "me"; exchangeId: string; token?: string }
  | { page: "notfound" };

const SAFE = /^[A-Za-z0-9_-]{1,64}$/;

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter((p) => p.length > 0);
  if (parts.length === 0) return { page: "home" };
  if (!parts.slice(1).every((p) => SAFE.test(p))) return { page: "notfound" };
  const [head, id, token] = parts;
  if (head === "admin" && id && parts.length <= 3) return { page: "admin", exchangeId: id, ...(token ? { token } : {}) };
  if (head === "join" && id && parts.length === 2) return { page: "join", code: id };
  if (head === "me" && id && parts.length <= 3) return { page: "me", exchangeId: id, ...(token ? { token } : {}) };
  return { page: "notfound" };
}

export function adminLink(origin: string, exchangeId: string, token: string): string {
  return `${origin}/#/admin/${exchangeId}/${token}`;
}

export function joinLink(origin: string, code: string): string {
  return `${origin}/#/join/${code}`;
}

export function personalLink(origin: string, exchangeId: string, token: string): string {
  return `${origin}/#/me/${exchangeId}/${token}`;
}

export interface KeyValueStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export class TokenVault {
  constructor(private readonly store: KeyValueStore) {}

  private get(key: string): string | null {
    try {
      return this.store.getItem(key);
    } catch {
      return null;
    }
  }

  private set(key: string, value: string): void {
    try {
      this.store.setItem(key, value);
    } catch {
      /* storage blocked: the link in the URL still works */
    }
  }

  organizer(exchangeId: string): string | null {
    return this.get(`giftdraw:org:${exchangeId}`);
  }

  saveOrganizer(exchangeId: string, token: string): void {
    this.set(`giftdraw:org:${exchangeId}`, token);
  }

  participant(exchangeId: string): string | null {
    return this.get(`giftdraw:me:${exchangeId}`);
  }

  saveParticipant(exchangeId: string, token: string): void {
    this.set(`giftdraw:me:${exchangeId}`, token);
  }

  forgetParticipant(exchangeId: string): void {
    try {
      this.store.removeItem(`giftdraw:me:${exchangeId}`);
    } catch {
      /* ignore */
    }
  }
}

export interface Feasibility {
  feasible: boolean;
  reason: string | null;
  message: string;
  count?: number | null;
  givers: string[];
  receivers: string[];
}

export function describeFeasibility(f: Feasibility, n: number): { tone: "ok" | "bad"; text: string } {
  if (f.feasible) {
    const count = typeof f.count === "number" ? ` — ${f.count.toLocaleString("en-US")} possible draws` : "";
    return { tone: "ok", text: `Ready to draw ${n} people${count}.` };
  }
  return { tone: "bad", text: f.message };
}

export interface EventRow {
  at: number;
  kind: string;
  method: string | null;
  changed: number;
}

const METHOD_TEXT: Record<string, string> = {
  rejection: "uniformly at random",
  exact: "uniformly at random (exact sampler)",
  approximate: "randomly (not guaranteed uniform)",
  splice: "spliced into one existing pair",
  min_change: "with the fewest possible changes",
  redraw: "by redrawing the loop",
};

export function describeEvent(e: EventRow): string {
  const how = e.method ? ` ${METHOD_TEXT[e.method] ?? e.method}` : "";
  const people = (k: number) => `${k} ${k === 1 ? "person's" : "people's"} recipient changed`;
  switch (e.kind) {
    case "created":
      return "Exchange created";
    case "joined":
      return "Someone joined";
    case "left":
      return "Someone left";
    case "drawn":
      return `Names drawn${how}`;
    case "withdrawn":
      return e.method ? `A participant was withdrawn; repaired${how}: ${people(e.changed)}` : "A participant was removed";
    case "late_join":
      return `Late joiner added${how}: ${people(e.changed)}`;
    default:
      return e.kind;
  }
}

export function householdGroups(people: { name: string; household: string }[]): string[] {
  const groups = new Map<string, string[]>();
  for (const p of people) {
    const key = p.household.trim().toLowerCase();
    if (!key) continue;
    const list = groups.get(key) ?? [];
    list.push(p.name);
    groups.set(key, list);
  }
  return [...groups.values()].filter((g) => g.length > 1).map((g) => g.join(" · "));
}
