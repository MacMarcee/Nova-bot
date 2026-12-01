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
  : { kind: "bot", text: m.text, time: time(m.created_at), id: m.id, sender: m.sender };

export interface Group { id: string; name: string; members: string[]; last: string; updated_at: number }
export const groupTime = (g: Group) => time(g.updated_at);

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
  setApps: (id: string, apps_off: string[]) => req(`/bots/${id}`, { method: "PATCH", body: JSON.stringify({ apps_off }) }),
  apps: () => req<AppInfo[]>("/apps"),
  settings: () => req<Settings>("/settings"),
  saveSettings: (s: Settings) => req<Settings>("/settings", { method: "PATCH", body: JSON.stringify(s) }),
  groups: () => req<Group[]>("/groups"),
  createGroup: (g: Partial<Group>) => req<Group>("/groups", { method: "POST", body: JSON.stringify(g) }),
  updateGroup: (id: string, g: Partial<Group>) => req<Group>(`/groups/${id}`, { method: "PATCH", body: JSON.stringify(g) }),
  deleteGroup: (id: string) => req(`/groups/${id}`, { method: "DELETE" }),
  groupMessages: (id: string) => req<ServerMessage[]>(`/groups/${id}/messages`).then((ms) => ms.map(toMessage)),
  sendGroup: (id: string, text: string) => req(`/groups/${id}/messages`, { method: "POST", body: JSON.stringify({ text }) }),
  routines: () => req<Routine[]>("/routines"),
  createRoutine: (r: Partial<Routine>) => req<Routine>("/routines", { method: "POST", body: JSON.stringify(r) }),
  updateRoutine: (id: number, r: Partial<Routine>) => req<Routine>(`/routines/${id}`, { method: "PATCH", body: JSON.stringify(r) }),
  deleteRoutine: (id: number) => req(`/routines/${id}`, { method: "DELETE" }),
  runRoutine: (id: number) => req<Routine>(`/routines/${id}/run`, { method: "POST" }),
};

export interface AppInfo { id: string; label: string; about: string; tools: string[] }
export interface Settings { default_model?: string; about_you?: string; theme?: string }
export interface Routine {
  id: number; bot_id: string; name: string; prompt: string;
  kind: "daily" | "interval" | "webhook"; time: string; days: string; every_hours: number;
  token: string; paused: boolean; last_run: number | null; next_run: number | null;
}

export type ServerEvent =
  | { type: "bot"; bot: Bot & { updated_at: number } }
  | { type: "message"; message: ServerMessage }
  | { type: "deleted"; id: string }
  | { type: "routine"; routine: Routine }
  | { type: "routine_deleted"; id: number }
  | { type: "group"; group: Group }
  | { type: "group_deleted"; id: string };
