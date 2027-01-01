// Browser UI. All edits go to the local Replica first; sync runs in the background.
import { createList, fetchList, httpTransport } from "./api.js";
import { Replica } from "./replica.js";
import type { Item } from "./core.js";

const $ = <T extends HTMLElement>(sel: string) => document.querySelector(sel) as T;
const transport = httpTransport();
const storage = { get: (k: string) => localStorage.getItem(k), set: (k: string, v: string) => localStorage.setItem(k, v) };

function clientId(): string {
  let id = localStorage.getItem("cartsync:client");
  if (!id) {
    id = "c" + Math.random().toString(36).slice(2, 10);
    localStorage.setItem("cartsync:client", id);
  }
  return id;
}

let replica: Replica | null = null;
let workOffline = localStorage.getItem("cartsync:offline") === "1";
let syncing = false;
let lastSync: Date | null = null;
let lastError = "";

function online(): boolean {
  return !workOffline && navigator.onLine;
}

async function syncNow(): Promise<void> {
  if (!replica || syncing || !online()) return render();
  syncing = true;
  try {
    await replica.sync(transport);
    lastSync = new Date();
    lastError = "";
  } catch (e) {
    lastError = (e as Error).message;
  } finally {
    syncing = false;
    render();
  }
}

function change(fn: (r: Replica) => void): void {
  if (!replica) return;
  try {
    fn(replica);
  } catch (e) {
    alert((e as Error).message);
  }
  render();
  void syncNow();
}

function row(it: Item): HTMLLIElement {
  const li = document.createElement("li");
  li.className = it.checked ? "item done" : "item";
  li.dataset.id = it.id;
  li.innerHTML = `
    <input type="checkbox" class="tick" aria-label="bought">
    <div class="main"><span class="name"></span><input class="note" placeholder="note" maxlength="500"></div>
    <div class="qty"><button class="dec" aria-label="less">−</button><span class="count"></span><button class="inc" aria-label="more">+</button></div>
    <button class="rename" title="Rename">✎</button><button class="del" title="Remove">×</button>`;
  (li.querySelector(".tick") as HTMLInputElement).checked = it.checked;
  li.querySelector(".name")!.textContent = it.name;
  (li.querySelector(".note") as HTMLInputElement).value = it.note;
  li.querySelector(".count")!.textContent = String(it.qty);
  (li.querySelector(".dec") as HTMLButtonElement).disabled = it.qty <= 1;
  li.querySelector(".tick")!.addEventListener("change", (e) => change((r) => r.setChecked(it.id, (e.target as HTMLInputElement).checked)));
  li.querySelector(".inc")!.addEventListener("click", () => change((r) => r.bump(it.id, 1)));
  li.querySelector(".dec")!.addEventListener("click", () => change((r) => r.bump(it.id, -1)));
  li.querySelector(".del")!.addEventListener("click", () => change((r) => r.remove(it.id)));
  li.querySelector(".note")!.addEventListener("change", (e) => change((r) => r.setNote(it.id, (e.target as HTMLInputElement).value)));
  li.querySelector(".rename")!.addEventListener("click", () => {
    const name = prompt("Rename item", it.name);
    if (name !== null && name.trim() && name.trim() !== it.name) change((r) => r.rename(it.id, name));
  });
  return li;
}

function render(): void {
  if (!replica) return;
  const list = $<HTMLUListElement>("#items");
  const active = document.activeElement as HTMLInputElement | null;
  const editing = active?.classList.contains("note") ? active.closest("li")?.dataset.id : undefined;
  const items = replica.view();
  list.replaceChildren(...items.map(row));
  if (editing) (list.querySelector(`li[data-id="${CSS.escape(editing)}"] .note`) as HTMLInputElement | null)?.focus();
  $("#empty").hidden = items.length > 0;
  const n = replica.pendingCount;
  $("#pending").textContent = n === 0 ? "all changes synced" : `${n} change${n === 1 ? "" : "s"} waiting to sync`;
  $("#pending").dataset.count = String(n);
  $("#net").textContent = online() ? (lastError ? `online, last sync failed (${lastError})` : "online") : "offline";
  $("#net").className = online() && !lastError ? "on" : "off";
  $("#offline").textContent = workOffline ? "Go online" : "Work offline";
  $("#last").textContent = lastSync ? `synced ${lastSync.toLocaleTimeString()}` : "";
  $("#dropped").hidden = replica.dropped.length === 0;
  $("#dropped").textContent = replica.dropped.map((d) => `Server refused a change: ${d.reason}`).join(" · ");
}

async function openList(listId: string): Promise<void> {
  $("#setup").hidden = true;
  $("#app").hidden = false;
  replica = new Replica(listId, clientId(), storage);
  $("#share").textContent = location.href;
  $("#title").textContent = localStorage.getItem(`cartsync:title:${listId}`) ?? "Shopping list";
  render();
  if (online()) {
    try {
      const meta = await fetchList(listId);
      if (!meta) {
        $("#title").textContent = "List not found";
        return;
      }
      localStorage.setItem(`cartsync:title:${listId}`, meta.title);
      $("#title").textContent = meta.title;
    } catch {
      /* offline: keep the cached title */
    }
  }
  await syncNow();
}

function boot(): void {
  $("#add").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $<HTMLInputElement>("#new-name");
    const name = input.value;
    if (!name.trim()) return;
    input.value = "";
    change((r) => r.addItem(name));
  });
  $("#offline").addEventListener("click", () => {
    workOffline = !workOffline;
    localStorage.setItem("cartsync:offline", workOffline ? "1" : "0");
    render();
    void syncNow();
  });
  $("#clear").addEventListener("click", () => change((r) => r.clearChecked()));
  $("#create").addEventListener("submit", async (e) => {
    e.preventDefault();
    const lst = await createList($<HTMLInputElement>("#list-title").value || "Shopping list");
    location.hash = lst.id;
  });
  window.addEventListener("online", () => void syncNow());
  window.addEventListener("offline", render);
  window.addEventListener("storage", () => {
    replica?.load();
    render();
  });
  window.addEventListener("hashchange", () => location.reload());
  setInterval(() => void syncNow(), 3000);
  const id = location.hash.slice(1);
  if (id) void openList(id);
  else {
    $("#setup").hidden = false;
    $("#app").hidden = true;
  }
}

boot();
