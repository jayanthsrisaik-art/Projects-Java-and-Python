// Thin typed client for the giftdraw JSON API.

import type { EventRow, Feasibility } from "./logic.js";

export type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;

export interface Exchange {
  id: string;
  name: string;
  budget: string;
  mode: "any" | "cycle";
  status: "open" | "drawn";
  draw_method: string | null;
  drawn_at: number | null;
}

export interface AdminView {
  exchange: Exchange;
  join_code: string;
  participants: { id: number; name: string; household: string; has_wishlist: boolean; viewed: boolean }[];
  exclusions: { giver_id: number; receiver_id: number }[];
  feasibility: Feasibility;
  events: EventRow[];
}

export interface MeView {
  exchange: Exchange;
  me: { id: number; name: string; household: string; wishlist: string };
  recipient: { name: string; wishlist: string; changed: boolean; updated_at: number } | null;
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public detail: Record<string, unknown>) {
    super(message);
  }
}

export class Api {
  private readonly fetchImpl: FetchLike;

  constructor(private readonly base = "", fetchImpl?: FetchLike) {
    this.fetchImpl = fetchImpl ?? ((u, i) => fetch(u, i));
  }

  private async call<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
    const init: RequestInit = { method, headers: { ...headers } };
    if (body !== undefined) {
      (init.headers as Record<string, string>)["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const res = await this.fetchImpl(this.base + path, init);
    let data: unknown = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    if (!res.ok) {
      const d = (data ?? {}) as { error?: string; message?: string; detail?: unknown };
      let message = d.message ?? `Request failed (${res.status})`;
      if (Array.isArray(d.detail)) message = "Please check the form: " + d.detail.map((x: { msg?: string }) => x.msg).join("; ");
      const detail = d.detail && !Array.isArray(d.detail) ? (d.detail as Record<string, unknown>) : {};
      throw new ApiError(res.status, d.error ?? "http_error", message, detail);
    }
    return data as T;
  }

  createExchange(name: string, budget: string, mode: string) {
    return this.call<{ exchange_id: string; join_code: string; organizer_token: string }>(
      "POST", "/api/exchanges", { name, budget, mode });
  }

  admin(id: string, token: string) {
    return this.call<AdminView>("GET", `/api/exchanges/${id}/admin`, undefined, { "X-Organizer-Token": token });
  }

  setMode(id: string, token: string, mode: string) {
    return this.call("PUT", `/api/exchanges/${id}/mode`, { mode }, { "X-Organizer-Token": token });
  }

  setHousehold(id: string, token: string, pid: number, household: string) {
    return this.call("PUT", `/api/exchanges/${id}/participants/${pid}/household`, { household }, { "X-Organizer-Token": token });
  }

  addExclusion(id: string, token: string, giverId: number, receiverId: number, bothWays: boolean) {
    return this.call<{ added: number; feasibility: Feasibility }>("POST", `/api/exchanges/${id}/exclusions`,
      { giver_id: giverId, receiver_id: receiverId, both_ways: bothWays }, { "X-Organizer-Token": token });
  }

  removeExclusion(id: string, token: string, giverId: number, receiverId: number) {
    return this.call("DELETE", `/api/exchanges/${id}/exclusions/${giverId}/${receiverId}`, undefined, { "X-Organizer-Token": token });
  }

  draw(id: string, token: string) {
    return this.call<{ status: string; method: string; participants: number }>(
      "POST", `/api/exchanges/${id}/draw`, undefined, { "X-Organizer-Token": token });
  }

  withdraw(id: string, token: string, pid: number) {
    return this.call<{ status: string; changed: number; method: string | null }>(
      "POST", `/api/exchanges/${id}/participants/${pid}/withdraw`, undefined, { "X-Organizer-Token": token });
  }

  joinInfo(code: string) {
    return this.call<{ exchange: Exchange; participants: number }>("GET", `/api/join/${code}`);
  }

  join(code: string, name: string, household: string) {
    return this.call<{ participant_id: number; token: string; exchange_id: string; late_join_method: string | null }>(
      "POST", `/api/join/${code}`, { name, household });
  }

  me(token: string) {
    return this.call<MeView>("GET", "/api/me", undefined, { "X-Participant-Token": token });
  }

  setWishlist(token: string, wishlist: string) {
    return this.call<{ wishlist: string }>("PUT", "/api/me/wishlist", { wishlist }, { "X-Participant-Token": token });
  }

  leave(token: string) {
    return this.call("DELETE", "/api/me", undefined, { "X-Participant-Token": token });
  }
}
