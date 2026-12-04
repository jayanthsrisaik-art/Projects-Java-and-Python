import { ApiError, client, splitCandidates } from "./api.js";
import { add, initial, move, ordinal, remove, validate, type BallotState } from "./ranking.js";
import { bars, headline, notes, parseRoute, transferText, type ResultsJson } from "./results.js";

const api = client();
const main = document.getElementById("main") as HTMLElement;

type Child = Node | string;
function h(tag: string, attrs: Record<string, string> = {}, ...kids: Child[]): HTMLElement {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  el.append(...kids);
  return el;
}
function btn(label: string, onClick: () => void, attrs: Record<string, string> = {}): HTMLButtonElement {
  const b = h("button", { type: "button", ...attrs }, label) as HTMLButtonElement;
  b.addEventListener("click", onClick);
  return b;
}
function errorText(e: unknown): string {
  if (e instanceof ApiError) return `${e.message} (HTTP ${e.status})`;
  return "Network error. Check your connection and try again.";
}
const base = () => `${location.origin}${location.pathname}`;

// ---------------------------------------------------------------- new election
function renderNew(): void {
  const msg = h("p", { class: "error", role: "alert" });
  const form = h("form", {},
    h("label", {}, "Question", h("input", { name: "title", required: "", maxlength: "120",
      placeholder: "Where should the team offsite be?" })),
    h("label", {}, "Choices (one per line)", h("textarea", { name: "cands", rows: "5", required: "",
      placeholder: "Lisbon\nKraków\nValencia" })),
    h("label", {}, "Number of voters", h("input", { name: "voters", type: "number", min: "1",
      max: "5000", value: "5", required: "" })),
    h("button", { type: "submit" }, "Create election"), msg) as HTMLFormElement;
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(form);
    try {
      const c = await api.create(String(fd.get("title")), splitCandidates(String(fd.get("cands"))),
        Number(fd.get("voters")));
      const links = c.tokens.map((t) => `${base()}#/vote/${c.id}/${t}`);
      main.replaceChildren(
        h("h2", {}, "Election created"),
        h("p", {}, "Each link below works once. Send one to each voter. They are shown only now."),
        h("textarea", { rows: String(Math.min(10, links.length + 1)), readonly: "", class: "mono" },
          links.join("\n")),
        h("p", {}, "Admin key (needed to close voting): ", h("code", {}, c.admin_key)),
        h("p", {}, h("a", { href: `#/admin/${c.id}` }, "Open the admin page"), " · ",
          h("a", { href: `#/results/${c.id}` }, "Results page (after closing)")),
      );
    } catch (e) {
      msg.textContent = errorText(e);
    }
  });
  main.replaceChildren(h("h2", {}, "New ranked-choice election"), form);
}

// ------------------------------------------------------------------ voting
async function renderVote(id: string, token: string): Promise<void> {
  const info = await api.info(id);
  let state: BallotState = initial(info.candidates);
  const msg = h("p", { class: "error", role: "alert" });
  const rankedList = h("ol", { class: "ranked", "aria-label": "Your ranking" });
  const pool = h("ul", { class: "pool", "aria-label": "Not ranked yet" });
  const submit = btn("Cast ballot", () => void send(), { class: "primary" });

  function draw(): void {
    rankedList.replaceChildren(...state.ranked.map((name, i) =>
      h("li", {}, h("span", { class: "rank" }, ordinal(i + 1)), h("span", { class: "name" }, name),
        btn("↑", () => { state = move(state, name, -1); draw(); }, { "aria-label": `Move ${name} up` }),
        btn("↓", () => { state = move(state, name, 1); draw(); }, { "aria-label": `Move ${name} down` }),
        btn("✕", () => { state = remove(state, name, info.candidates); draw(); },
          { "aria-label": `Remove ${name}` }))));
    if (state.ranked.length === 0) rankedList.append(h("li", { class: "hint" }, "Tap a choice below to rank it."));
    pool.replaceChildren(...state.unranked.map((name) =>
      h("li", {}, btn(`+ ${name}`, () => { state = add(state, name); draw(); }))));
  }

  async function send(): Promise<void> {
    const problem = validate(state);
    if (problem) { msg.textContent = problem; return; }
    submit.disabled = true;
    msg.textContent = "";
    try {
      const r = await api.cast(id, token, state.ranked);
      main.replaceChildren(
        h("h2", {}, r.replayed ? "Your ballot was already recorded" : "Ballot recorded"),
        h("p", {}, "Your receipt: ", h("code", { class: "receipt" }, r.receipt)),
        h("p", {}, "When voting closes every ballot is published with its receipt, so you can check yours was counted as cast."),
        h("ol", {}, ...state.ranked.map((n) => h("li", {}, n))),
        h("p", {}, h("a", { href: `#/results/${id}` }, "Results (after voting closes)")));
    } catch (e) {
      msg.textContent = errorText(e);
      submit.disabled = false;
    }
  }

  draw();
  main.replaceChildren(
    h("h2", {}, info.title),
    info.status === "closed" ? h("p", { class: "error" }, "Voting has closed.") : "",
    h("p", {}, "Rank as many choices as you like, most preferred first. If your top choice is eliminated, your vote moves to your next choice."),
    rankedList, pool, submit, msg);
}

// ------------------------------------------------------------------ admin
async function renderAdmin(id: string): Promise<void> {
  const info = await api.info(id);
  const msg = h("p", { class: "error", role: "alert" });
  const key = h("input", { type: "password", placeholder: "admin key", "aria-label": "Admin key" }) as HTMLInputElement;
  main.replaceChildren(
    h("h2", {}, info.title),
    h("p", {}, `Status: ${info.status}. Ballots cast: ${info.ballots_cast} of ${info.voters}.`),
    h("p", {}, "Results stay hidden until voting is closed, so early tallies cannot sway late voters."),
    info.status === "open"
      ? h("div", { class: "row" }, key, btn("Close voting", async () => {
          try { await api.close(id, key.value); location.hash = `#/results/${id}`; }
          catch (e) { msg.textContent = errorText(e); }
        }, { class: "primary" }))
      : h("p", {}, h("a", { href: `#/results/${id}` }, "View results")),
    msg);
}

// ----------------------------------------------------------------- results
function roundView(res: ResultsJson): HTMLElement {
  const wrap = h("div", { class: "rounds" });
  res.rounds.forEach((r, i) => {
    const isLast = i === res.rounds.length - 1;
    const rows = bars(r, res.winner, isLast, res.candidates).filter((b) => b.status !== "out");
    wrap.append(h("section", { class: "round" },
      h("h3", {}, `Round ${r.round}`, h("span", { class: "muted" },
        ` · ${r.continuing_ballots} continuing ballots, ${r.threshold} needed to win`)),
      ...rows.map((b) => h("div", { class: `bar ${b.status}` },
        h("span", { class: "label" }, b.name),
        h("span", { class: "track" }, h("span", { class: "fill", style: `width:${b.pct}%` })),
        h("span", { class: "num" }, `${b.votes} · ${b.pct}%`))),
      r.eliminated ? h("p", { class: "transfer" }, transferText(r)) : ""));
  });
  return wrap;
}

function pairwiseView(res: ResultsJson): HTMLElement {
  const c = res.candidates;
  return h("table", { class: "pairwise" },
    h("caption", {}, "Head-to-head: ballots preferring row over column"),
    h("tr", {}, h("th", {}), ...c.map((x) => h("th", { scope: "col" }, x))),
    ...c.map((a) => h("tr", {}, h("th", { scope: "row" }, a), ...c.map((b) => {
      if (a === b) return h("td", { class: "muted" }, "–");
      const w = res.pairwise[a][b], l = res.pairwise[b][a];
      return h("td", { class: w > l ? "win" : w < l ? "loss" : "" }, String(w));
    }))));
}

async function renderResults(id: string): Promise<void> {
  const info = await api.info(id);
  if (info.status !== "closed") {
    main.replaceChildren(h("h2", {}, info.title),
      h("p", {}, `Voting is still open (${info.ballots_cast} of ${info.voters} ballots cast). Results appear after it closes.`));
    return;
  }
  const [res, published] = await Promise.all([api.results(id), api.ballots(id)]);
  const find = h("input", { placeholder: "your receipt, e.g. 1a2b-3c4d-…", "aria-label": "Receipt" }) as HTMLInputElement;
  const found = h("p", { role: "status" });
  find.addEventListener("input", () => {
    const q = find.value.trim().toLowerCase();
    const hit = published.find((b) => b.receipt === q);
    found.textContent = !q ? "" : hit ? `Counted as: ${hit.ranking.join(" > ")}` : "No ballot with that receipt.";
  });
  main.replaceChildren(
    h("h2", {}, info.title),
    h("p", { class: "headline" }, headline(res)),
    h("ul", { class: "notes" }, ...notes(res).map((n) => h("li", {}, n))),
    roundView(res),
    pairwiseView(res),
    h("h3", {}, "Check your ballot"), find, found,
    h("p", { class: "muted" },
      `${published.length} ballots published · tie-break seed ${info.tiebreak_seed} · `,
      h("a", { href: `/api/elections/${id}/ballots` }, "download ballots (JSON)")));
}

// ------------------------------------------------------------------ router
async function route(): Promise<void> {
  const r = parseRoute(location.hash);
  try {
    if (r.page === "vote") await renderVote(r.id, r.token);
    else if (r.page === "admin") await renderAdmin(r.id);
    else if (r.page === "results") await renderResults(r.id);
    else renderNew();
  } catch (e) {
    main.replaceChildren(h("p", { class: "error" }, errorText(e)), h("a", { href: "#/" }, "Start over"));
  }
}
window.addEventListener("hashchange", () => void route());
void route();
