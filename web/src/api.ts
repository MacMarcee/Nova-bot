// Talks to nova-server. If it isn't running, the UI falls back to demo data.
import type { Bot, Message } from "./data";

interface ServerMessage { id: number; bot_id: string; kind: string; text: string; tool: string | null; sender: string | null; created_at: number }
export interface Harness { id: string; label: string; models: string[] }

const time = (ms: number) => {
  const d = new Date(ms);
  return d.toDateString() === new Date().toDateString()
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { weekday: "short" });
};

export const toBot = (b: Bot & { updated_at: number }): Bot => ({
  ...b, activity: b.status === "working" ? "Working…" : b.status === "error" ? "Hit an error" : "Idle", time: time(b.updated_at),
});

export const toMessage = (m: ServerMessage): Message =>
  m.kind === "step" ? { kind: "step", tool: m.tool ?? "tool", detail: m.text, id: m.id }
  : m.kind === "error" ? { kind: "error", text: m.text, id: m.id }
  : m.kind === "user" ? { kind: "user", text: m.text, time: time(m.created_at), id: m.id, sender: m.sender }
  : { kind: "bot", text: m.text, time: time(m.created_at), id: m.id };

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch("/api" + path, { ...init, headers: { "content-type": "application/json" } });
  if (!r.ok) throw new Error(await r.text());
  return r.status === 204 ? (undefined as T) : r.json();
}

export const api = {
  bots: () => req<(Bot & { updated_at: number })[]>("/bots").then((bs) => bs.map(toBot)),
  harnesses: () => req<Harness[]>("/harnesses"),
  messages: (id: string) => req<ServerMessage[]>(`/bots/${id}/messages`).then((ms) => ms.map(toMessage)),
  send: (id: string, text: string) => req(`/bots/${id}/messages`, { method: "POST", body: JSON.stringify({ text }) }),
  create: (b: Partial<Bot>) => req<Bot & { updated_at: number }>("/bots", { method: "POST", body: JSON.stringify(b) }).then(toBot),
  update: (id: string, patch: Partial<Bot>) => req(`/bots/${id}`, { method: "PATCH", body: JSON.stringify(patch) }),
  remove: (id: string) => req(`/bots/${id}`, { method: "DELETE" }),
};

export type ServerEvent =
  | { type: "bot"; bot: Bot & { updated_at: number } }
  | { type: "message"; message: ServerMessage }
  | { type: "deleted"; id: string };
