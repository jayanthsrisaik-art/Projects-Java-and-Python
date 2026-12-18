// rentfair UI: create a household, share links, bid, and see the split.
import { Api, ApiError, type Created, type HouseholdView } from "./api.js";
import { bidSummary, formatMoney, householdLink, parseMoney, parseNames, parseRoute, scaleToTotal } from "./logic.js";

const api = new Api();
const app = document.getElementById("app")!;
let lastCreated: Created | null = null;

function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  ...children: (Node | string)[]
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  for (const c of children) el.append(c);
  return el;
}

function errorBox(e: unknown): HTMLElement {
  const msg = e instanceof ApiError ? e.message : String(e);
  return h("p", { class: "error", role: "alert" }, msg);
}

// ------------------------------------------------------------------ create
function renderCreate(): void {
  const form = h("form", { id: "create" },
    h("label", {}, "Household name", h("input", { name: "name", required: "", value: "Maple St flat" })),
    h("label", {}, "Monthly rent", h("input", { name: "rent", required: "", inputmode: "decimal", value: "3000" })),
    h("label", {}, "Currency", h("input", { name: "currency", value: "USD", maxlength: "8" })),
    h("div", { class: "cols" },
      h("label", {}, "Rooms (one per line)", h("textarea", { name: "rooms", rows: "5" }, "Big room\nMiddle room\nSmall room")),
      h("label", {}, "Housemates (one per line)", h("textarea", { name: "members", rows: "5" }, "Ana\nBo\nCy")),
    ),
    h("button", { type: "submit" }, "Create household"),
  );
  const out = h("div");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(form);
    const rent = parseMoney(String(fd.get("rent")));
    out.replaceChildren();
    if (rent === null || rent <= 0) {
      out.append(errorBox("Rent must be an amount like 3000 or 2450.50"));
      return;
    }
    const rooms = parseNames(String(fd.get("rooms")));
    const members = parseNames(String(fd.get("members")));
    if (rooms.length !== members.length) {
      out.append(errorBox(`You listed ${rooms.length} rooms and ${members.length} housemates; they must match.`));
      return;
    }
    try {
      lastCreated = await api.create({
        name: String(fd.get("name")), rent_cents: rent, currency: String(fd.get("currency") || "USD"), rooms, members,
      });
      location.hash = `#/created/${lastCreated.id}`;
    } catch (e) {
      out.append(errorBox(e));
    }
  });
  app.replaceChildren(
    h("h1", {}, "Split the rent so nobody envies anybody"),
    h("p", { class: "muted" },
      "Everyone privately says what each room is worth to them (their numbers must add up to the rent). " +
      "rentfair assigns rooms and sets prices so no one would rather swap, and makes the worst-off person as well off as possible."),
    form, out,
  );
}

function renderCreated(id: string): void {
  if (!lastCreated || lastCreated.id !== id) {
    app.replaceChildren(h("p", {}, "These links were only shown once. Create a new household if you lost them."));
    return;
  }
  const origin = location.origin;
  const list = h("ul", { class: "links" });
  for (const m of lastCreated.members) {
    const url = householdLink(origin, id, m.token);
    list.append(h("li", {}, h("strong", {}, m.name + ": "), h("a", { href: url, "data-member": m.name }, url)));
  }
  const adminUrl = householdLink(origin, id, lastCreated.admin_token);
  app.replaceChildren(
    h("h1", {}, "Share these links"),
    h("p", {}, "Send each housemate their own link. Links are shown once and stored only as hashes."),
    list,
    h("p", {}, h("strong", {}, "Organizer link (keep it): "), h("a", { href: adminUrl, id: "admin-link" }, adminUrl)),
  );
}

// ------------------------------------------------------------------ household
async function renderHousehold(id: string, token: string): Promise<void> {
  app.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  try {
    const view = await api.get(id, token);
    drawHousehold(view, token);
  } catch (e) {
    app.replaceChildren(errorBox(e));
  }
}

function drawHousehold(view: HouseholdView, token: string): void {
  const cur = view.currency;
  const parts: Node[] = [
    h("h1", {}, view.name),
    h("p", { class: "muted" }, `Rent ${formatMoney(view.rent_cents)} ${cur} · ${view.rooms.length} rooms · ` +
      (view.you.role === "admin" ? "organizer view" : `you are ${view.you.name}`)),
  ];
  const status = h("ul", { class: "status" });
  for (const m of view.members) {
    status.append(h("li", { class: m.submitted ? "done" : "wait" }, `${m.name}: ${m.submitted ? "submitted" : "waiting"}`));
  }
  parts.push(h("h2", {}, "Who has bid"), status);

  if (view.you.role === "member" && view.status === "open") parts.push(bidForm(view, token));
  if (view.you.role === "admin") parts.push(adminControls(view, token));
  if (view.result) parts.push(resultSection(view));
  app.replaceChildren(...parts);
}

function bidForm(view: HouseholdView, token: string): HTMLElement {
  const n = view.rooms.length;
  const start = view.you.bids_cents ?? scaleToTotal(new Array(n).fill(1), view.rent_cents);
  const inputs = view.rooms.map((room, j) =>
    h("input", { "aria-label": `Value of ${room}`, "data-room": String(j), inputmode: "decimal", value: formatMoney(start[j]).replace(/,/g, "") }));
  const summary = h("p", { class: "summary", "aria-live": "polite" });
  const out = h("div");
  const current = () => inputs.map((i) => parseMoney(i.value));
  const refresh = () => {
    const s = bidSummary(current(), view.rent_cents);
    summary.textContent = s.ok
      ? `Adds up to the rent (${formatMoney(s.sum)}).`
      : s.diff > 0 ? `${formatMoney(s.diff)} left to assign.` : `${formatMoney(-s.diff)} over the rent.`;
    summary.className = s.ok ? "summary ok" : "summary bad";
  };
  inputs.forEach((i) => i.addEventListener("input", refresh));
  const scale = h("button", { type: "button", class: "secondary" }, "Scale to rent");
  scale.addEventListener("click", () => {
    const vals = current().map((v) => v ?? 0);
    scaleToTotal(vals, view.rent_cents).forEach((v, j) => (inputs[j].value = formatMoney(v).replace(/,/g, "")));
    refresh();
  });
  const form = h("form", { id: "bids" },
    h("h2", {}, view.you.bids_cents ? "Your bid (submitted; you can change it)" : "Your bid"),
    h("p", { class: "muted" }, "How much would each room be worth to you, if the whole place cost the rent? Only you and the solver see these numbers."),
    h("table", {}, ...view.rooms.map((room, j) => h("tr", {}, h("th", {}, room), h("td", {}, inputs[j])))),
    summary, scale, h("button", { type: "submit" }, "Submit bid"), out,
  );
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    out.replaceChildren();
    const vals = current();
    const s = bidSummary(vals, view.rent_cents);
    if (!s.ok) {
      out.append(errorBox("Your values must be amounts that add up exactly to the rent."));
      return;
    }
    try {
      drawHousehold(await api.submitBids(view.id, token, vals as number[]), token);
    } catch (e) {
      out.append(errorBox(e));
    }
  });
  refresh();
  return form;
}

function adminControls(view: HouseholdView, token: string): HTMLElement {
  const out = h("div");
  const box = h("div", { class: "controls" });
  const act = async (fn: () => Promise<HouseholdView>) => {
    out.replaceChildren();
    try {
      drawHousehold(await fn(), token);
    } catch (e) {
      out.append(errorBox(e));
    }
  };
  if (view.status === "open") {
    const ready = view.members.every((m) => m.submitted);
    const b = h("button", { id: "solve" }, ready ? "Compute the split" : "Compute the split (waiting for bids)");
    b.addEventListener("click", () => act(() => api.solve(view.id, token)));
    box.append(b);
  } else {
    const b = h("button", { id: "reopen", class: "secondary" }, "Reopen bidding");
    b.addEventListener("click", () => act(() => api.reopen(view.id, token)));
    box.append(b);
  }
  box.append(out);
  return box;
}

function resultSection(view: HouseholdView): HTMLElement {
  const r = view.result!;
  const table = h("table", { id: "result" },
    h("tr", {}, h("th", {}, "Housemate"), h("th", {}, "Room"), h("th", {}, `Price (${view.currency})`)),
    ...r.assignment.map((a) => h("tr", {}, h("td", {}, a.member_name), h("td", {}, a.room_name), h("td", { class: "num" }, formatMoney(a.price_cents)))),
  );
  const sec = h("section", {}, h("h2", {}, "The split"), table);
  for (const w of r.warnings) sec.append(h("p", { class: "warn" }, w));
  const ex = view.you.explanation;
  if (ex) {
    const t = h("table", { id: "why" },
      h("tr", {}, h("th", {}, "Room"), h("th", {}, "Your value"), h("th", {}, "Price"), h("th", {}, "Your surplus")),
      ...ex.rows.map((row) => h("tr", { class: row.yours ? "yours" : "" },
        h("td", {}, row.room_name + (row.yours ? " (yours)" : ` (${row.occupant_name})`)),
        h("td", { class: "num" }, formatMoney(row.your_value_cents)),
        h("td", { class: "num" }, formatMoney(row.price_cents)),
        h("td", { class: "num" }, formatMoney(row.your_surplus_cents)))),
    );
    sec.append(h("h3", {}, "Why you shouldn't want to swap"),
      h("p", { class: "muted" }, "Surplus = what a room is worth to you minus its price. Yours is at least as high as any other room's (within a cent of rounding)."), t);
  }
  return sec;
}

// ------------------------------------------------------------------ router
function route(): void {
  const r = parseRoute(location.hash);
  if (r.page === "household") void renderHousehold(r.id, r.token);
  else if (r.page === "created") renderCreated(r.id);
  else renderCreate();
}
window.addEventListener("hashchange", route);
route();
