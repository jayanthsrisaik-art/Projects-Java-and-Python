// Pure view logic, unit-tested with node --test.

export interface Member {
  id: number;
  name: string;
  share: number;
  active: boolean;
  credit: number;
  balance: number;
  projected: number;
  away_today: boolean;
}

export interface PlanItem {
  chore_id: number;
  chore: string;
  day: string;
  minutes: number;
  assignee: number | null;
  assignee_name: string | null;
  pinned: boolean;
  note: string;
  changed: boolean;
  eligible: number[];
}

export interface DayGroup {
  day: string;
  items: PlanItem[];
  minutesByMember: Record<number, number>;
}

export function formatMinutes(total: number): string {
  const m = Math.round(Math.abs(total));
  const h = Math.floor(m / 60);
  const rest = m % 60;
  if (h === 0) return `${rest} min`;
  return rest === 0 ? `${h} h` : `${h} h ${rest} min`;
}

/** "even" within half a minute, otherwise who is ahead or behind. */
export function describeBalance(balance: number): string {
  if (Math.abs(balance) < 0.5) return "even";
  return balance > 0 ? `ahead ${formatMinutes(balance)}` : `owes ${formatMinutes(balance)}`;
}

/** Width (0-50%) and side of a centred balance bar. */
export function balanceBar(balance: number, scale: number): { side: "ahead" | "owes" | "even"; pct: number } {
  if (Math.abs(balance) < 0.5 || scale <= 0) return { side: "even", pct: 0 };
  const pct = Math.min(50, (Math.abs(balance) / scale) * 50);
  return { side: balance > 0 ? "ahead" : "owes", pct: Math.round(pct * 10) / 10 };
}

export function barScale(members: Member[]): number {
  const m = Math.max(0, ...members.flatMap((x) => [Math.abs(x.balance), Math.abs(x.projected)]));
  return Math.max(60, m);
}

export function groupByDay(plan: PlanItem[]): DayGroup[] {
  const groups: DayGroup[] = [];
  for (const item of plan) {
    let g = groups[groups.length - 1];
    if (!g || g.day !== item.day) {
      g = { day: item.day, items: [], minutesByMember: {} };
      groups.push(g);
    }
    g.items.push(item);
    if (item.assignee !== null) {
      g.minutesByMember[item.assignee] = (g.minutesByMember[item.assignee] ?? 0) + item.minutes;
    }
  }
  return groups;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function parseDay(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

export function dayLabel(iso: string, todayIso: string): string {
  const diff = Math.round((parseDay(iso).getTime() - parseDay(todayIso).getTime()) / 86_400_000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Tomorrow";
  if (diff === -1) return "Yesterday";
  const d = parseDay(iso);
  return `${WEEKDAYS[d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
}

/** Members a planned chore could be handed to (eligible, active, not the current assignee). */
export function swapCandidates(item: PlanItem, members: Member[]): Member[] {
  return members.filter((m) => m.active && m.id !== item.assignee && item.eligible.includes(m.id));
}

/** Total planned minutes per member over the visible plan. */
export function plannedLoad(plan: PlanItem[]): Record<number, number> {
  const out: Record<number, number> = {};
  for (const p of plan) if (p.assignee !== null) out[p.assignee] = (out[p.assignee] ?? 0) + p.minutes;
  return out;
}
