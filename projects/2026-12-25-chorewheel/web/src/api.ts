// Thin typed client for the chorewheel API. fetch is injectable for tests.
import type { Member, PlanItem } from "./logic.js";

export interface Swap {
  id: number;
  chore_id: number;
  day: string;
  from_member: number;
  to_member: number;
  status: string;
}

export interface Overdue {
  chore_id: number;
  chore: string;
  day: string;
  minutes: number;
  assignee: number | null;
  assignee_name: string | null;
}

export interface Chore {
  id: number;
  name: string;
  minutes: number;
  every_days: number;
  start: string;
  excluded: number[];
}

export interface State {
  today: string;
  stickiness: number;
  members: Member[];
  chores: Chore[];
  aways: { id: number; member_id: number; start: string; end: string }[];
  plan: PlanItem[];
  done_today: { chore_id: number; chore: string; status: string; done_by: number | null; done_by_name: string | null }[];
  overdue: Overdue[];
  swaps: Swap[];
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export class Api {
  constructor(private base = "", private fetchFn: Fetch = (i, o) => fetch(i, o)) {}

  private async call<T>(method: string, path: string, body?: unknown): Promise<T> {
    const res = await this.fetchFn(this.base + path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : {};
    if (!res.ok) {
      const detail = data?.detail;
      const msg = typeof detail === "string" ? detail
        : Array.isArray(detail) ? detail.map((d: { msg?: string }) => d.msg ?? "invalid").join("; ")
        : `HTTP ${res.status}`;
      throw new ApiError(res.status, msg);
    }
    return data as T;
  }

  state(): Promise<State> { return this.call("GET", "/api/state"); }
  addMember(name: string, share: number) { return this.call<{ id: number }>("POST", "/api/members", { name, share }); }
  setActive(id: number, active: boolean) { return this.call("PATCH", `/api/members/${id}`, { active }); }
  addChore(c: { name: string; minutes: number; every_days: number; excluded: number[] }) {
    return this.call<{ id: number }>("POST", "/api/chores", c);
  }
  addAway(member_id: number, start: string, end: string) {
    return this.call<{ id: number }>("POST", "/api/aways", { member_id, start, end });
  }
  deleteAway(id: number) { return this.call("DELETE", `/api/aways/${id}`); }
  done(chore_id: number, day: string, done_by?: number) {
    return this.call<{ done_by: number }>("POST", "/api/done", { chore_id, day, done_by });
  }
  skip(chore_id: number, day: string) { return this.call("POST", "/api/skip", { chore_id, day }); }
  undo(chore_id: number, day: string) { return this.call("DELETE", `/api/records/${chore_id}/${day}`); }
  proposeSwap(chore_id: number, day: string, to_member: number) {
    return this.call<{ id: number }>("POST", "/api/swaps", { chore_id, day, to_member });
  }
  acceptSwap(id: number) { return this.call("POST", `/api/swaps/${id}/accept`); }
  declineSwap(id: number) { return this.call("POST", `/api/swaps/${id}/decline`); }
}
