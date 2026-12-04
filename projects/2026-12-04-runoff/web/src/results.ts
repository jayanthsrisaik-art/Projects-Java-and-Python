// Turn the /results JSON into display rows (no DOM).

export interface Tiebreak {
  method: "previous_round" | "lot";
  tied: string[];
  decided_by_round?: number;
  lot_among?: string[];
  seed?: string;
}

export interface RoundJson {
  round: number;
  tallies: Record<string, number>;
  continuing_ballots: number;
  threshold: number;
  exhausted: Record<string, number>;
  eliminated: string | null;
  tiebreak: Tiebreak | null;
  transfers: Record<string, number>;
}

export interface ResultsJson {
  candidates: string[];
  winner: string;
  ballots_total: number;
  undervotes: number;
  rounds: RoundJson[];
  plurality_winner: string | null;
  condorcet_winner: string | null;
  pairwise: Record<string, Record<string, number>>;
  election: { title: string; voters: number; ballots_cast: number; tiebreak_seed: string };
}

export interface Bar {
  name: string;
  votes: number;
  pct: number; // share of continuing ballots, 0-100
  status: "continuing" | "eliminated-now" | "winner" | "out";
}

const REASON_LABEL: Record<string, string> = {
  overvote: "exhausted (overvote)",
  skipped: "exhausted (skipped ranks)",
  no_more_rankings: "exhausted (no more choices)",
};

export function pct(part: number, whole: number): number {
  return whole === 0 ? 0 : Math.round((1000 * part) / whole) / 10;
}

export function bars(r: RoundJson, winner: string, isLast: boolean, candidates: string[]): Bar[] {
  return candidates
    .map((name): Bar => {
      if (!(name in r.tallies)) return { name, votes: 0, pct: 0, status: "out" };
      const votes = r.tallies[name];
      let status: Bar["status"] = "continuing";
      if (r.eliminated === name) status = "eliminated-now";
      else if (isLast && name === winner) status = "winner";
      return { name, votes, pct: pct(votes, r.continuing_ballots), status };
    })
    .sort((a, b) => b.votes - a.votes || a.name.localeCompare(b.name));
}

export function transferText(r: RoundJson): string {
  if (!r.eliminated) return "";
  const parts = Object.entries(r.transfers)
    .sort((a, b) => b[1] - a[1])
    .map(([to, n]) => `${n} → ${REASON_LABEL[to] ?? to}`);
  let why = "";
  if (r.tiebreak) {
    why =
      r.tiebreak.method === "previous_round"
        ? ` (tied with ${r.tiebreak.tied.filter((c) => c !== r.eliminated).join(", ")}; fewer votes in round ${r.tiebreak.decided_by_round})`
        : ` (tied with ${r.tiebreak.tied.filter((c) => c !== r.eliminated).join(", ")}; decided by lot)`;
  }
  return `${r.eliminated} eliminated${why}. Ballots moved: ${parts.join(", ") || "none"}.`;
}

export function headline(res: ResultsJson): string {
  const last = res.rounds[res.rounds.length - 1];
  const v = last.tallies[res.winner] ?? 0;
  const n = res.rounds.length;
  return `${res.winner} wins in round ${n} with ${v} of ${last.continuing_ballots} continuing ballots (${pct(v, last.continuing_ballots)}%).`;
}

export function notes(res: ResultsJson): string[] {
  const out: string[] = [];
  if (res.plurality_winner && res.plurality_winner !== res.winner)
    out.push(`${res.plurality_winner} had the most first choices but did not win after transfers.`);
  if (res.condorcet_winner && res.condorcet_winner !== res.winner)
    out.push(`${res.condorcet_winner} beats every other choice head-to-head but was eliminated.`);
  if (!res.condorcet_winner && res.candidates.length > 1)
    out.push("No choice beats every other head-to-head (a cycle or a tie).");
  const exhausted = Object.values(res.rounds[res.rounds.length - 1].exhausted).reduce((a, b) => a + b, 0);
  if (exhausted > 0) out.push(`${exhausted} ballot(s) ran out of continuing choices before the final round.`);
  return out;
}

export type Route =
  | { page: "new" }
  | { page: "vote"; id: string; token: string }
  | { page: "admin"; id: string }
  | { page: "results"; id: string };

export function parseRoute(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "vote" && parts.length === 3) return { page: "vote", id: parts[1], token: parts[2] };
  if (parts[0] === "admin" && parts.length === 2) return { page: "admin", id: parts[1] };
  if (parts[0] === "results" && parts.length === 2) return { page: "results", id: parts[1] };
  return { page: "new" };
}
