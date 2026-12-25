// Browser entry point: renders state from the API. All text goes through
// textContent (never innerHTML), so names cannot inject markup.
import { Api, ApiError, type State } from "./api.js";
import {
  balanceBar, barScale, dayLabel, describeBalance, formatMinutes, groupByDay, plannedLoad, swapCandidates,
  type PlanItem,
} from "./logic.js";

const api = new Api();
let state: State | null = null;

type Child = Node | string | null | undefined | false;

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K, attrs: Record<string, string | boolean> = {}, ...children: Child[]
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === false) continue;
    node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children) if (c) node.append(c);
  return node;
}

function button(label: string, onClick: () => Promise<unknown>, attrs: Record<string, string> = {}) {
  const b = el("button", { type: "button", ...attrs }, label);
  b.addEventListener("click", () => run(onClick));
  return b;
}

function memberSelect(ids: number[], attrs: Record<string, string> = {}, placeholder?: string) {
  const s = el("select", attrs);
  if (placeholder) s.append(el("option", { value: "" }, placeholder));
  for (const id of ids) s.append(el("option", { value: String(id) }, nameOf(id)));
  return s;
}

function nameOf(id: number | null): string {
  return state?.members.find((m) => m.id === id)?.name ?? "nobody";
}

function showError(msg: string) {
  const box = document.getElementById("error")!;
  box.textContent = msg;
  box.hidden = !msg;
}

async function run(action: () => Promise<unknown>) {
  try {
    await action();
    showError("");
  } catch (e) {
    showError(e instanceof ApiError ? e.message : String(e));
  }
  await refresh();
}

async function refresh() {
  try {
    state = await api.state();
  } catch (e) {
    showError(e instanceof Error ? e.message : String(e));
    return;
  }
  render(state);
}

function renderBalances(s: State) {
  const scale = barScale(s.members);
  const load = plannedLoad(s.plan);
  const rows = s.members.filter((m) => m.active).map((m) => {
    const now = balanceBar(m.balance, scale);
    const proj = balanceBar(m.projected, scale);
    return el("div", { class: "member", "data-member": m.name },
      el("div", { class: "who" }, el("strong", {}, m.name),
        m.share !== 1 ? el("span", { class: "tag" }, `share ${m.share}`) : null,
        m.away_today ? el("span", { class: "tag away" }, "away") : null),
      el("div", { class: "bar", title: `now ${m.balance}, after plan ${m.projected}` },
        el("span", { class: `fill ${now.side}`, style: `width:${now.pct}%` }),
        el("span", { class: `ghost ${proj.side}`, style: `width:${proj.pct}%` })),
      el("div", { class: "num balance" }, describeBalance(m.balance)),
      el("div", { class: "num muted" }, `after plan: ${describeBalance(m.projected)}`),
      el("div", { class: "num muted" }, `planned ${formatMinutes(load[m.id] ?? 0)}`));
  });
  const inactive = s.members.filter((m) => !m.active);
  return el("section", { id: "balances" },
    el("h2", {}, "Balances"),
    el("p", { class: "muted" }, "Minutes done minus fair share of the chores each person could have done. " +
      "Solid bar: now. Outline: if the plan below gets done."),
    ...rows,
    inactive.length ? el("p", { class: "muted" }, `Inactive: ${inactive.map((m) => m.name).join(", ")}`) : null);
}

function settleControls(chore_id: number, day: string, assignee: number | null, eligible: number[]) {
  const others = memberSelect(eligible.filter((i) => i !== assignee), { "aria-label": "done by" }, "someone else…");
  others.addEventListener("change", () => {
    if (others.value) run(() => api.done(chore_id, day, Number(others.value)));
  });
  return el("span", { class: "actions" },
    assignee !== null ? button("Done", () => api.done(chore_id, day), { class: "primary" }) : null,
    others,
    button("Skip", () => api.skip(chore_id, day)));
}

function renderToday(s: State) {
  const todays = s.plan.filter((p) => p.day === s.today);
  const allIds = s.members.filter((m) => m.active).map((m) => m.id);
  return el("section", { id: "today" },
    el("h2", {}, "Today"),
    todays.length === 0 && s.done_today.length === 0 ? el("p", { class: "muted" }, "Nothing scheduled.") : null,
    ...todays.map((p) => el("div", { class: "row", "data-chore": p.chore },
      el("span", { class: "chore" }, p.chore), el("span", { class: "muted" }, formatMinutes(p.minutes)),
      el("span", { class: "assignee" }, p.assignee_name ?? "nobody available"),
      settleControls(p.chore_id, p.day, p.assignee, p.eligible))),
    ...s.done_today.map((d) => el("div", { class: "row settled", "data-chore": d.chore },
      el("span", { class: "chore" }, d.chore),
      el("span", {}, d.status === "done" ? `done by ${d.done_by_name}` : "skipped"),
      button("Undo", () => api.undo(d.chore_id, s.today)))),
    s.overdue.length ? el("h3", {}, "Not yet settled (last 7 days)") : null,
    ...s.overdue.map((o) => el("div", { class: "row overdue" },
      el("span", { class: "chore" }, `${o.chore} · ${dayLabel(o.day, s.today)}`),
      el("span", { class: "assignee" }, o.assignee_name ?? "unassigned"),
      settleControls(o.chore_id, o.day, o.assignee, allIds))));
}

function renderSwaps(s: State) {
  if (s.swaps.length === 0) return null;
  const chore = (id: number) => s.chores.find((c) => c.id === id)?.name ?? "?";
  return el("section", { id: "swaps" }, el("h2", {}, "Swap requests"),
    ...s.swaps.map((w) => el("div", { class: "row" },
      el("span", {}, `${nameOf(w.from_member)} → ${nameOf(w.to_member)}: ${chore(w.chore_id)}, ${dayLabel(w.day, s.today)}`),
      el("span", { class: "actions" },
        button(`Accept as ${nameOf(w.to_member)}`, () => api.acceptSwap(w.id), { class: "primary" }),
        button("Decline", () => api.declineSwap(w.id))))));
}

function planRow(s: State, p: PlanItem) {
  const cands = swapCandidates(p, s.members).map((m) => m.id);
  const pick = memberSelect(cands, { "aria-label": "hand to" }, "hand to…");
  pick.addEventListener("change", () => {
    if (pick.value) run(() => api.proposeSwap(p.chore_id, p.day, Number(pick.value)));
  });
  return el("div", { class: `row${p.changed ? " changed" : ""}`, "data-chore": p.chore, "data-day": p.day },
    el("span", { class: "chore" }, p.chore), el("span", { class: "muted" }, formatMinutes(p.minutes)),
    el("span", { class: "assignee" }, p.assignee_name ?? "nobody available",
      p.pinned ? el("span", { class: "tag" }, "swapped") : null,
      p.changed ? el("span", { class: "tag changed" }, "changed") : null,
      p.note ? el("span", { class: "tag warn" }, p.note) : null),
    p.assignee !== null && cands.length ? pick : null);
}

function renderPlan(s: State) {
  const days = groupByDay(s.plan.filter((p) => p.day > s.today));
  return el("section", { id: "plan" }, el("h2", {}, "Coming up"),
    el("p", { class: "muted" }, `Recomputed on every change. A planned person is kept unless someone else is more ` +
      `than ${s.stickiness} min fairer, so the plan does not reshuffle for small differences.`),
    ...days.map((g) => el("div", { class: "day" },
      el("h3", {}, dayLabel(g.day, s.today)), ...g.items.map((p) => planRow(s, p)))));
}

function renderSetup(s: State) {
  const active = s.members.filter((m) => m.active);
  const mName = el("input", { name: "member-name", placeholder: "name", required: true });
  const mShare = el("input", { name: "member-share", type: "number", min: "0.1", max: "1", step: "0.05", value: "1" });
  const addMember = el("form", { id: "add-member" }, mName, mShare, el("button", {}, "Add person"));
  addMember.addEventListener("submit", (e) => {
    e.preventDefault();
    run(() => api.addMember(mName.value.trim(), Number(mShare.value)));
  });

  const cName = el("input", { name: "chore-name", placeholder: "chore", required: true });
  const cMin = el("input", { name: "chore-minutes", type: "number", min: "1", value: "15" });
  const cEvery = el("input", { name: "chore-every", type: "number", min: "1", value: "7" });
  const excl = active.map((m) => {
    const box = el("input", { type: "checkbox", value: String(m.id) });
    return { box, label: el("label", {}, box, ` not ${m.name}`) };
  });
  const addChore = el("form", { id: "add-chore" }, cName, cMin, " min every ", cEvery, " days ",
    ...excl.map((x) => x.label), el("button", {}, "Add chore"));
  addChore.addEventListener("submit", (e) => {
    e.preventDefault();
    run(() => api.addChore({ name: cName.value.trim(), minutes: Number(cMin.value), every_days: Number(cEvery.value),
      excluded: excl.filter((x) => x.box.checked).map((x) => Number(x.box.value)) }));
  });

  const aWho = memberSelect(active.map((m) => m.id), { name: "away-member" });
  const aStart = el("input", { name: "away-start", type: "date", value: s.today, required: true });
  const aEnd = el("input", { name: "away-end", type: "date", value: s.today, required: true });
  const addAway = el("form", { id: "add-away" }, aWho, " away from ", aStart, " to ", aEnd, el("button", {}, "Add trip"));
  addAway.addEventListener("submit", (e) => {
    e.preventDefault();
    run(() => api.addAway(Number(aWho.value), aStart.value, aEnd.value));
  });

  return el("section", { id: "setup" }, el("h2", {}, "Household"),
    addMember, addChore, addAway,
    ...s.aways.filter((a) => a.end >= s.today).map((a) => el("div", { class: "row" },
      el("span", {}, `${nameOf(a.member_id)} away ${a.start} – ${a.end}`),
      button("Remove", () => api.deleteAway(a.id)))),
    el("h3", {}, "Chores"),
    ...s.chores.map((c) => el("div", { class: "row muted" },
      `${c.name}: ${formatMinutes(c.minutes)} every ${c.every_days === 1 ? "day" : `${c.every_days} days`}` +
      (c.excluded.length ? ` (not ${c.excluded.map(nameOf).join(", ")})` : ""))),
    el("h3", {}, "People"),
    ...s.members.map((m) => el("div", { class: "row" }, el("span", {}, m.name),
      button(m.active ? "Mark inactive" : "Reactivate", () => api.setActive(m.id, !m.active)))));
}

function render(s: State) {
  document.getElementById("today-label")!.textContent = dayLabel(s.today, s.today) + " · " + s.today;
  const main = document.getElementById("app")!;
  main.replaceChildren(...[renderBalances(s), renderToday(s), renderSwaps(s), renderPlan(s), renderSetup(s)]
    .filter((x): x is HTMLElement => x !== null));
}

refresh();
