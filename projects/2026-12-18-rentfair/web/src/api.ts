// Thin typed client for the rentfair JSON API.

export interface Assignment {
  member: number;
  member_name: string;
  room: number;
  room_name: string;
  price_cents: number;
}

export interface ExplanationRow {
  room: number;
  room_name: string;
  occupant: number;
  occupant_name: string;
  your_value_cents: number;
  price_cents: number;
  your_surplus_cents: number;
  yours: boolean;
}

export interface HouseholdView {
  id: string;
  name: string;
  rent_cents: number;
  currency: string;
  status: "open" | "solved";
  rooms: string[];
  members: { name: string; submitted: boolean }[];
  you: {
    role: "admin" | "member";
    member: number | null;
    name?: string;
    bids_cents?: number[] | null;
    explanation?: { rows: ExplanationRow[]; your_surplus_cents: number };
  };
  result: null | {
    assignment: Assignment[];
    prices_cents: number[];
    exact_prices_cents: string[];
    max_envy_cents: number;
    warnings: string[];
  };
}

export interface Created {
  id: string;
  admin_token: string;
  members: { name: string; token: string }[];
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export class Api {
  constructor(private base = "", private fetchFn: Fetch = (i, o) => fetch(i, o)) {}

  private async call<T>(method: string, path: string, token?: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const res = await this.fetchFn(this.base + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = (data as { detail?: unknown }).detail;
      const msg = typeof detail === "string" ? detail : Array.isArray(detail) ? "invalid input" : `HTTP ${res.status}`;
      throw new ApiError(res.status, msg);
    }
    return data as T;
  }

  create(body: { name: string; rent_cents: number; currency: string; rooms: string[]; members: string[] }) {
    return this.call<Created>("POST", "/api/households", undefined, body);
  }
  get(id: string, token: string) {
    return this.call<HouseholdView>("GET", `/api/households/${encodeURIComponent(id)}`, token);
  }
  submitBids(id: string, token: string, bids: number[]) {
    return this.call<HouseholdView>("PUT", `/api/households/${encodeURIComponent(id)}/bids`, token, { bids_cents: bids });
  }
  solve(id: string, token: string) {
    return this.call<HouseholdView>("POST", `/api/households/${encodeURIComponent(id)}/solve`, token);
  }
  reopen(id: string, token: string) {
    return this.call<HouseholdView>("POST", `/api/households/${encodeURIComponent(id)}/reopen`, token);
  }
}
