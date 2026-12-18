// Pure helpers used by the UI (unit-tested with node --test).

/** Parse "1,234.56", "$1200", "1200.5" into integer cents. Null if invalid. */
export function parseMoney(input: string): number | null {
  const s = input.trim().replace(/^[$€£]/, "").replace(/,/g, "");
  if (!/^\d+(\.\d{0,2})?$/.test(s)) return null;
  const [whole, frac = ""] = s.split(".");
  const cents = Number(whole) * 100 + Number((frac + "00").slice(0, 2));
  return Number.isSafeInteger(cents) ? cents : null;
}

/** 123456 -> "1,234.56"; negative values keep a leading minus. */
export function formatMoney(cents: number): string {
  const sign = cents < 0 ? "-" : "";
  const abs = Math.abs(cents);
  const whole = Math.floor(abs / 100).toLocaleString("en-US");
  return `${sign}${whole}.${String(abs % 100).padStart(2, "0")}`;
}

/**
 * Scale non-negative values so they sum exactly to `total` (largest remainder,
 * ties to the earlier room). All zeros -> equal split.
 */
export function scaleToTotal(values: number[], total: number): number[] {
  const n = values.length;
  if (n === 0) return [];
  const sum = values.reduce((a, b) => a + Math.max(0, b), 0);
  const weights = sum > 0 ? values.map((v) => Math.max(0, v)) : values.map(() => 1);
  const wsum = sum > 0 ? sum : n;
  // BigInt keeps w * total exact even for large cent amounts.
  const T = BigInt(total);
  const W = BigInt(wsum);
  const base = weights.map((w) => Number((BigInt(w) * T) / W));
  const rem = weights.map((w) => (BigInt(w) * T) % W);
  let left = total - base.reduce((a, b) => a + b, 0);
  const order = weights.map((_, j) => j).sort((a, b) => (rem[b] > rem[a] ? 1 : rem[b] < rem[a] ? -1 : a - b));
  for (const j of order) {
    if (left <= 0) break;
    base[j] += 1;
    left -= 1;
  }
  return base;
}

export interface BidSummary {
  sum: number;
  diff: number; // positive: still to assign; negative: over the rent
  ok: boolean;
}

export function bidSummary(bids: (number | null)[], total: number): BidSummary {
  const valid = bids.every((b) => b !== null && b >= 0);
  const sum = bids.reduce<number>((a, b) => a + (b ?? 0), 0);
  return { sum, diff: total - sum, ok: valid && sum === total };
}

export type Route =
  | { page: "create" }
  | { page: "created"; id: string }
  | { page: "household"; id: string; token: string };

/** Tokens live in the URL fragment so they are never sent to the server in a request line. */
export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts[0] === "h" && parts.length === 3) return { page: "household", id: parts[1], token: parts[2] };
  if (parts[0] === "created" && parts.length === 2) return { page: "created", id: parts[1] };
  return { page: "create" };
}

export function householdLink(origin: string, id: string, token: string): string {
  return `${origin}/#/h/${encodeURIComponent(id)}/${encodeURIComponent(token)}`;
}

/** Split a textarea of names into trimmed, non-empty lines. */
export function parseNames(text: string): string[] {
  return text.split(/\r?\n/).map((s) => s.trim()).filter((s) => s.length > 0);
}
