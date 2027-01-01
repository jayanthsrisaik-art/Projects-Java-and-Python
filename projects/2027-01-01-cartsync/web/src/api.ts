import type { SyncRequest, SyncResponse, Transport } from "./replica.js";

export const httpTransport =
  (base = ""): Transport =>
  async (listId: string, req: SyncRequest): Promise<SyncResponse> => {
    const r = await fetch(`${base}/api/lists/${encodeURIComponent(listId)}/sync`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(req),
    });
    if (!r.ok) throw new Error(`sync failed: HTTP ${r.status}`);
    return (await r.json()) as SyncResponse;
  };

export async function createList(title: string, base = ""): Promise<{ id: string; title: string }> {
  const r = await fetch(`${base}/api/lists`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!r.ok) throw new Error(`could not create list: HTTP ${r.status}`);
  return r.json();
}

export async function fetchList(listId: string, base = ""): Promise<{ id: string; title: string } | null> {
  const r = await fetch(`${base}/api/lists/${encodeURIComponent(listId)}`);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const j = await r.json();
  return { id: j.id, title: j.title };
}
