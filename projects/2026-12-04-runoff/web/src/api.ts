import type { ResultsJson } from "./results.js";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export interface ElectionInfo {
  id: string;
  title: string;
  candidates: string[];
  status: "open" | "closed";
  voters: number;
  ballots_cast: number;
  tiebreak_seed: string;
}

export interface Created {
  id: string;
  admin_key: string;
  tokens: string[];
}

type Fetch = typeof fetch;

async function call<T>(f: Fetch, url: string, init?: RequestInit): Promise<T> {
  const res = await f(url, init);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = (body as { detail?: unknown }).detail;
    const msg = typeof d === "string" ? d : Array.isArray(d) ? "invalid input" : res.statusText;
    throw new ApiError(res.status, msg);
  }
  return body as T;
}

const json = (body: unknown, headers: Record<string, string> = {}): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json", ...headers },
  body: JSON.stringify(body),
});

export function client(f: Fetch = fetch.bind(globalThis)) {
  return {
    create: (title: string, candidates: string[], voters: number) =>
      call<Created>(f, "/api/elections", json({ title, candidates, voters })),
    info: (id: string) => call<ElectionInfo>(f, `/api/elections/${encodeURIComponent(id)}`),
    results: (id: string) => call<ResultsJson>(f, `/api/elections/${encodeURIComponent(id)}/results`),
    ballots: (id: string) =>
      call<{ receipt: string; ranking: string[] }[]>(f, `/api/elections/${encodeURIComponent(id)}/ballots`),
    close: (id: string, adminKey: string) =>
      call<ElectionInfo>(f, `/api/elections/${encodeURIComponent(id)}/close`, json({}, { "X-Admin-Key": adminKey })),
    /** Cast a ballot. Network failures are retried with the same body: the
     *  server answers an identical retry with the original receipt. */
    async cast(id: string, token: string, ranking: string[], attempts = 3) {
      let last: unknown;
      for (let i = 0; i < attempts; i++) {
        try {
          return await call<{ receipt: string; replayed: boolean }>(
            f,
            `/api/elections/${encodeURIComponent(id)}/ballots`,
            json({ ranking }, { Authorization: `Bearer ${token}` }),
          );
        } catch (e) {
          if (e instanceof ApiError) throw e; // the server answered: do not retry
          last = e;
        }
      }
      throw last;
    },
  };
}

export function splitCandidates(text: string): string[] {
  return text
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0);
}
