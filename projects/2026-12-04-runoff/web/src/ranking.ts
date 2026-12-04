// Pure ballot-editing helpers (no DOM) so they can be unit-tested.

export interface BallotState {
  ranked: string[];
  unranked: string[];
}

export function initial(candidates: readonly string[]): BallotState {
  return { ranked: [], unranked: [...candidates] };
}

export function add(s: BallotState, name: string): BallotState {
  if (!s.unranked.includes(name)) return s;
  return { ranked: [...s.ranked, name], unranked: s.unranked.filter((c) => c !== name) };
}

export function remove(s: BallotState, name: string, order: readonly string[]): BallotState {
  if (!s.ranked.includes(name)) return s;
  const unranked = order.filter((c) => c === name || s.unranked.includes(c));
  return { ranked: s.ranked.filter((c) => c !== name), unranked };
}

export function move(s: BallotState, name: string, delta: -1 | 1): BallotState {
  const i = s.ranked.indexOf(name);
  const j = i + delta;
  if (i < 0 || j < 0 || j >= s.ranked.length) return s;
  const ranked = [...s.ranked];
  [ranked[i], ranked[j]] = [ranked[j], ranked[i]];
  return { ...s, ranked };
}

export function ordinal(n: number): string {
  const v = n % 100;
  if (v >= 11 && v <= 13) return `${n}th`;
  return `${n}${["th", "st", "nd", "rd"][n % 10] ?? "th"}`;
}

export function validate(s: BallotState): string | null {
  if (s.ranked.length === 0) return "Rank at least one choice.";
  if (new Set(s.ranked).size !== s.ranked.length) return "A choice is ranked twice.";
  return null;
}
