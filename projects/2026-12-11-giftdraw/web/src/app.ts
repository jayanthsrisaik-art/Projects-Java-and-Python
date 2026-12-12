// Browser entry point. Every piece of user text goes through textContent (no innerHTML).

import { Api, ApiError, type AdminView } from "./api.js";
import {
  adminLink, describeEvent, describeFeasibility, householdGroups, joinLink, parseRoute, personalLink, TokenVault,
} from "./logic.js";

type Child = Node | string | null | undefined | false;

function h(tag: string, attrs: Record<string, string> = {}, ...children: Child[]): HTMLElement {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    el.append(typeof c === "string" ? document.createTextNode(c) : c);
  }
  return el;
}

const api = new Api();
const vault = new TokenVault(window.localStorage);
const app = document.getElementById("app") as HTMLElement;
const origin = window.location.origin;

function show(...nodes: Child[]): void {
  app.replaceChildren(...(nodes.filter(Boolean) as Node[]));
}

function errorBox(err: unknown): HTMLElement {
  const msg = err instanceof ApiError ? err.message : "Could not reach the server.";
  return h("p", { class: "notice bad", role: "alert" }, msg);
}

function copyField(label: string, value: string, testId: string): HTMLElement {
  const input = h("input", { readonly: "", value, "data-testid": testId, "aria-label": label }) as HTMLInputElement;
  const btn = h("button", { type: "button", class: "ghost" }, "Copy");
  btn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(value);
      btn.textContent = "Copied";
    } catch {
      input.select();
    }
  });
  return h("div", { class: "field" }, h("label", {}, label), h("div", { class: "row" }, input, btn));
}

// ------------------------------------------------------------------ home

function home(): void {
  const form = h("form", { class: "card" },
    h("h1", {}, "Start a gift exchange"),
    h("p", { class: "muted" }, "Everyone joins with a link and sees only who they give to. Not even you, the organizer, can see the pairs."),
    h("div", { class: "field" }, h("label", { for: "name" }, "Name of the exchange"),
      h("input", { id: "name", name: "name", required: "", maxlength: "60", placeholder: "Office party 2026" })),
    h("div", { class: "field" }, h("label", { for: "budget" }, "Budget (optional)"),
      h("input", { id: "budget", name: "budget", maxlength: "40", placeholder: "€20" })),
    h("fieldset", {}, h("legend", {}, "Draw style"),
      h("label", { class: "radio" }, h("input", { type: "radio", name: "mode", value: "any", checked: "" }), "Any valid pairing"),
      h("label", { class: "radio" }, h("input", { type: "radio", name: "mode", value: "cycle" }), "One loop (gifts are opened in a chain)")),
    h("button", { type: "submit" }, "Create exchange"),
  ) as HTMLFormElement;
  const status = h("div");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const data = new FormData(form);
    try {
      const res = await api.createExchange(String(data.get("name")), String(data.get("budget") ?? ""), String(data.get("mode")));
      vault.saveOrganizer(res.exchange_id, res.organizer_token);
      window.location.hash = `#/admin/${res.exchange_id}/${res.organizer_token}`;
    } catch (err) {
      status.replaceChildren(errorBox(err));
    }
  });
  show(form, status);
}

// ----------------------------------------------------------------- admin

async function admin(exchangeId: string, tokenFromUrl?: string): Promise<void> {
  if (tokenFromUrl) vault.saveOrganizer(exchangeId, tokenFromUrl);
  const token = tokenFromUrl ?? vault.organizer(exchangeId);
  if (!token) {
    show(h("p", { class: "notice bad" }, "This browser does not hold the organizer key for this exchange. Open your organizer link."));
    return;
  }
  let view: AdminView;
  try {
    view = await api.admin(exchangeId, token);
  } catch (err) {
    show(errorBox(err));
    return;
  }
  const reload = () => void admin(exchangeId, token);
  const run = async (fn: () => Promise<unknown>, out: HTMLElement) => {
    try {
      await fn();
      reload();
    } catch (err) {
      out.replaceChildren(errorBox(err));
    }
  };
  const ex = view.exchange;
  const open = ex.status === "open";
  const byId = new Map(view.participants.map((p) => [p.id, p.name]));
  const feedback = h("div", { "aria-live": "polite" });

  const people = h("ul", { class: "people", "data-testid": "people" }, ...view.participants.map((p) => {
    const hh = h("input", { value: p.household, placeholder: "household", "aria-label": `Household of ${p.name}`, maxlength: "60" }) as HTMLInputElement;
    if (!open) hh.setAttribute("disabled", "");
    hh.addEventListener("change", () => void run(() => api.setHousehold(exchangeId, token, p.id, hh.value), feedback));
    const remove = h("button", { type: "button", class: "ghost danger" }, open ? "Remove" : "Withdraw");
    remove.addEventListener("click", () => {
      const msg = open ? `Remove ${p.name}?` : `Withdraw ${p.name}? Their giver gets a new recipient; nobody else sees who.`;
      if (window.confirm(msg)) void run(() => api.withdraw(exchangeId, token, p.id), feedback);
    });
    return h("li", {},
      h("span", { class: "who" }, p.name),
      hh,
      h("span", { class: "tags" },
        p.has_wishlist ? h("span", { class: "tag" }, "wishlist") : null,
        !open ? h("span", { class: p.viewed ? "tag ok" : "tag" }, p.viewed ? "has looked" : "not looked yet") : null),
      remove);
  }));

  const exclusionList = h("ul", { class: "exclusions" }, ...view.exclusions.map((e) => {
    const del = h("button", { type: "button", class: "ghost" }, "×");
    del.setAttribute("aria-label", "Remove rule");
    del.addEventListener("click", () => void run(() => api.removeExclusion(exchangeId, token, e.giver_id, e.receiver_id), feedback));
    return h("li", {}, `${byId.get(e.giver_id) ?? "?"} must not give to ${byId.get(e.receiver_id) ?? "?"} `, open ? del : null);
  }));

  let exclusionForm: HTMLElement | null = null;
  if (open && view.participants.length >= 2) {
    const opts = () => view.participants.map((p) => h("option", { value: String(p.id) }, p.name));
    const giver = h("select", { "aria-label": "Giver" }, ...opts()) as HTMLSelectElement;
    const receiver = h("select", { "aria-label": "Recipient" }, ...opts()) as HTMLSelectElement;
    receiver.selectedIndex = 1;
    const both = h("input", { type: "checkbox", checked: "" }) as HTMLInputElement;
    const add = h("button", { type: "button" }, "Add rule");
    add.addEventListener("click", () =>
      void run(() => api.addExclusion(exchangeId, token, Number(giver.value), Number(receiver.value), both.checked), feedback));
    exclusionForm = h("div", { class: "row wrap" }, giver, h("span", {}, "must not give to"), receiver,
      h("label", { class: "radio" }, both, "both ways"), add);
  }

  const groups = householdGroups(view.participants);
  const feas = describeFeasibility(view.feasibility, view.participants.length);
  const drawBtn = h("button", { type: "button", class: "primary", "data-testid": "draw" }, "Draw names");
  if (!view.feasibility.feasible) drawBtn.setAttribute("disabled", "");
  drawBtn.addEventListener("click", () => {
    if (window.confirm("Draw now? Households, rules and the draw style are locked afterwards.")) {
      void run(() => api.draw(exchangeId, token), feedback);
    }
  });

  let modeSelect: HTMLElement | null = null;
  if (open) {
    const sel = h("select", { "aria-label": "Draw style" },
      h("option", { value: "any" }, "Any valid pairing"),
      h("option", { value: "cycle" }, "One loop")) as HTMLSelectElement;
    sel.value = ex.mode;
    sel.addEventListener("change", () => void run(() => api.setMode(exchangeId, token, sel.value), feedback));
    modeSelect = h("div", { class: "field" }, h("label", {}, "Draw style"), sel);
  }

  show(
    h("section", { class: "card" },
      h("h1", {}, ex.name),
      h("p", { class: "muted" }, `${ex.budget ? `Budget ${ex.budget} · ` : ""}${ex.mode === "cycle" ? "one loop" : "any valid pairing"} · ${open ? "open for joining" : "names drawn"}`),
      copyField("Share this join link with everyone (including yourself)", joinLink(origin, view.join_code), "join-link"),
      copyField("Your organizer link — keep it private", adminLink(origin, exchangeId, token), "admin-link"),
    ),
    h("section", { class: "card" },
      h("h2", {}, `People (${view.participants.length})`),
      view.participants.length ? people : h("p", { class: "muted" }, "Nobody has joined yet."),
      groups.length ? h("p", { class: "muted" }, `Households (never draw each other): ${groups.join("; ")}`) : null,
    ),
    h("section", { class: "card" },
      h("h2", {}, "Rules"),
      view.exclusions.length ? exclusionList : h("p", { class: "muted" }, "No extra rules."),
      exclusionForm,
    ),
    h("section", { class: "card" },
      h("h2", {}, open ? "Draw" : "Status"),
      modeSelect,
      open ? h("p", { class: `notice ${feas.tone}`, "data-testid": "feasibility" }, feas.text) : null,
      open ? drawBtn : h("p", { class: "notice ok" }, "Names are drawn. Each person sees their recipient on their own page."),
      feedback,
      h("h3", {}, "History"),
      h("ol", { class: "events" }, ...view.events.map((e) =>
        h("li", {}, h("time", {}, new Date(e.at * 1000).toLocaleString()), " ", describeEvent(e)))),
    ),
  );
}

// ------------------------------------------------------------------ join

async function join(code: string): Promise<void> {
  let info;
  try {
    info = await api.joinInfo(code);
  } catch (err) {
    show(errorBox(err));
    return;
  }
  const existing = vault.participant(info.exchange.id);
  if (existing) {
    window.location.hash = `#/me/${info.exchange.id}`;
    return;
  }
  const form = h("form", { class: "card" },
    h("h1", {}, `Join “${info.exchange.name}”`),
    h("p", { class: "muted" }, `${info.participants} joined so far${info.exchange.budget ? ` · budget ${info.exchange.budget}` : ""}`
      + (info.exchange.status === "drawn" ? " · names were already drawn; you will be added to the circle" : "")),
    h("div", { class: "field" }, h("label", { for: "jname" }, "Your name"),
      h("input", { id: "jname", name: "name", required: "", maxlength: "60" })),
    h("div", { class: "field" }, h("label", { for: "jhh" }, "Household (optional) — people with the same household never draw each other"),
      h("input", { id: "jhh", name: "household", maxlength: "60", placeholder: "e.g. Rao family" })),
    h("button", { type: "submit" }, "Join"),
  ) as HTMLFormElement;
  const status = h("div");
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const data = new FormData(form);
    try {
      const res = await api.join(code, String(data.get("name")), String(data.get("household") ?? ""));
      vault.saveParticipant(res.exchange_id, res.token);
      window.location.hash = `#/me/${res.exchange_id}/${res.token}`;
    } catch (err) {
      status.replaceChildren(errorBox(err));
    }
  });
  show(form, status);
}

// -------------------------------------------------------------------- me

async function me(exchangeId: string, tokenFromUrl?: string): Promise<void> {
  if (tokenFromUrl) vault.saveParticipant(exchangeId, tokenFromUrl);
  const token = tokenFromUrl ?? vault.participant(exchangeId);
  if (!token) {
    show(h("p", { class: "notice bad" }, "This browser has not joined this exchange. Use the join link or your personal link."));
    return;
  }
  let view;
  try {
    view = await api.me(token);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) vault.forgetParticipant(exchangeId);
    show(errorBox(err));
    return;
  }
  const wish = h("textarea", { rows: "4", maxlength: "2000", "aria-label": "Your wishlist", "data-testid": "wishlist" }) as HTMLTextAreaElement;
  wish.value = view.me.wishlist;
  const saved = h("span", { class: "muted", "aria-live": "polite" });
  const save = h("button", { type: "button" }, "Save wishlist");
  save.addEventListener("click", async () => {
    try {
      await api.setWishlist(token, wish.value);
      saved.textContent = " Saved.";
    } catch (err) {
      saved.replaceChildren(errorBox(err));
    }
  });

  const r = view.recipient;
  const target = r
    ? h("section", { class: "card reveal", "data-testid": "recipient" },
        h("p", { class: "muted" }, "You are giving a gift to"),
        h("p", { class: "big" }, r.name),
        r.changed ? h("p", { class: "notice" }, "Your recipient changed because someone left or joined after the draw.") : null,
        h("h3", {}, `${r.name}'s wishlist`),
        r.wishlist ? h("p", { class: "wish" }, r.wishlist) : h("p", { class: "muted" }, "No wishlist yet — check back later."))
    : h("section", { class: "card" }, h("p", { class: "notice" }, "Names have not been drawn yet. Come back to this page after the organizer draws."));

  let leave: HTMLElement | null = null;
  if (view.exchange.status === "open") {
    leave = h("button", { type: "button", class: "ghost danger" }, "Leave this exchange");
    leave.addEventListener("click", async () => {
      if (!window.confirm("Leave the exchange?")) return;
      await api.leave(token);
      vault.forgetParticipant(exchangeId);
      show(h("p", { class: "notice" }, "You left the exchange."));
    });
  }

  show(
    h("section", { class: "card" },
      h("h1", {}, `Hi ${view.me.name}`),
      h("p", { class: "muted" }, `${view.exchange.name}${view.exchange.budget ? ` · budget ${view.exchange.budget}` : ""}`),
      copyField("Your personal link — open it on another device; don't share it", personalLink(origin, exchangeId, token), "personal-link")),
    target,
    h("section", { class: "card" }, h("h2", {}, "Your wishlist"), wish, h("div", { class: "row" }, save, saved), leave),
  );
}

function route(): void {
  const r = parseRoute(window.location.hash);
  switch (r.page) {
    case "home": return home();
    case "admin": void admin(r.exchangeId, r.token); return;
    case "join": void join(r.code); return;
    case "me": void me(r.exchangeId, r.token); return;
    default: show(h("p", { class: "notice bad" }, "Page not found."), h("a", { href: "#/" }, "Start a new exchange"));
  }
}

window.addEventListener("hashchange", route);
route();
