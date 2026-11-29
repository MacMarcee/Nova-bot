// Full-page views opened from the sidebar footer: Routines, Apps, Settings.
import { useEffect, useState } from "react";
import { api, type AppInfo, type Routine, type Settings } from "./api";
import type { Bot } from "./data";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const when = (ms: number | null) =>
  ms == null ? "—" : new Date(ms).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

export function schedule(r: Routine) {
  if (r.kind === "interval") return `Every ${r.every_hours} hour${r.every_hours === 1 ? "" : "s"}`;
  if (r.kind === "webhook") return "Only by webhook or Run now";
  const days = r.days ? r.days.split(",").map((d) => DAYS[Number(d) - 1]).join(", ") : "Every day";
  return `${days} at ${r.time}`;
}

function Page({ title, children, onClose }: { title: string; children: React.ReactNode; onClose: () => void }) {
  return (
    <main className="page">
      <header><h2>{title}</h2><button className="icon" title="Back to chat" onClick={onClose}>×</button></header>
      <div className="page-body">{children}</div>
    </main>
  );
}

export function RoutinesPage({ bots, routines, onClose, onOpenBot }: {
  bots: Bot[]; routines: Routine[]; onClose: () => void; onOpenBot: (id: string) => void;
}) {
  const [editing, setEditing] = useState<Partial<Routine> | null>(null);
  const [err, setErr] = useState("");
  const name = (id: string) => bots.find((b) => b.id === id)?.name ?? id;
  const act = (p: Promise<unknown>) => p.catch((e) => alert(String(e)));
  const hook = (r: Routine) => `${location.origin}/api/hooks/${r.token}`;

  const save = async () => {
    if (!editing) return;
    setErr("");
    try {
      if (editing.id) await api.updateRoutine(editing.id, editing);
      else await api.createRoutine(editing);
      setEditing(null);
    } catch (e) { setErr(String(e).replace(/^Error: /, "")); }
  };

  return (
    <Page title="Routines" onClose={onClose}>
      <p className="hint">A routine sends a bot a message on a schedule, or when another program calls its webhook. It only runs while nova-bot is open. One missed while your PC was off runs once when you start it again.</p>
      <button className="primary" onClick={() => setEditing({ bot_id: bots[0]?.id, kind: "daily", time: "08:00", days: "", every_hours: 4, name: "", prompt: "" })}>New routine</button>
      {!routines.length && <p className="hint">No routines yet.</p>}
      <div className="list">
        {routines.map((r) => (
          <div key={r.id} className={`list-row ${r.paused ? "paused" : ""}`}>
            <div className="grow">
              <div><b>{r.name}</b> · <button className="link" onClick={() => onOpenBot(r.bot_id)}>{name(r.bot_id)}</button></div>
              <small>{schedule(r)} · {r.paused ? "Paused" : `next ${when(r.next_run)}`} · last {when(r.last_run)}</small>
              <small className="mono" title="POST any text here to run it">Webhook: {hook(r)} <button className="link" onClick={() => navigator.clipboard.writeText(hook(r))}>copy</button></small>
            </div>
            <button onClick={() => act(api.runRoutine(r.id))}>Run now</button>
            <button onClick={() => act(api.updateRoutine(r.id, { paused: !r.paused }))}>{r.paused ? "Resume" : "Pause"}</button>
            <button onClick={() => setEditing(r)}>Edit</button>
            <button className="danger-text" onClick={() => confirm(`Delete routine "${r.name}"?`) && act(api.deleteRoutine(r.id))}>Delete</button>
          </div>
        ))}
      </div>

      {editing && (
        <div className="overlay" onClick={() => setEditing(null)}>
          <div className="dialog" onClick={(e) => e.stopPropagation()}>
            <h3>{editing.id ? "Edit routine" : "New routine"}</h3>
            <label>Bot
              <select value={editing.bot_id} onChange={(e) => setEditing({ ...editing, bot_id: e.target.value })}>
                {bots.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
              </select>
            </label>
            <label>Name<input autoFocus value={editing.name} placeholder="e.g. Morning Moodle check" onChange={(e) => setEditing({ ...editing, name: e.target.value })} /></label>
            <label>Message to the bot
              <textarea rows={3} value={editing.prompt} placeholder="e.g. Check Moodle for new tasks and summarise them." onChange={(e) => setEditing({ ...editing, prompt: e.target.value })} />
            </label>
            <label>When
              <select value={editing.kind} onChange={(e) => setEditing({ ...editing, kind: e.target.value as Routine["kind"] })}>
                <option value="daily">At a time of day</option>
                <option value="interval">Every few hours</option>
                <option value="webhook">Only by webhook</option>
              </select>
            </label>
            {editing.kind === "daily" && <>
              <label>Time<input type="time" value={editing.time} onChange={(e) => setEditing({ ...editing, time: e.target.value })} /></label>
              <div className="days">
                {DAYS.map((d, i) => {
                  const set = new Set((editing.days ?? "").split(",").filter(Boolean));
                  const on = set.has(String(i + 1));
                  return <button key={d} className={on ? "on" : ""} onClick={() => {
                    on ? set.delete(String(i + 1)) : set.add(String(i + 1));
                    setEditing({ ...editing, days: [...set].sort().join(",") });
                  }}>{d}</button>;
                })}
                <small>{editing.days ? "" : "No days picked = every day"}</small>
              </div>
            </>}
            {editing.kind === "interval" && (
              <label>Every how many hours?<input type="number" min={1} max={168} value={editing.every_hours} onChange={(e) => setEditing({ ...editing, every_hours: Number(e.target.value) })} /></label>
            )}
            {editing.kind === "webhook" && <small className="hint">After saving, copy its webhook URL. Programs on this PC can POST to it; the request body is passed to the bot.</small>}
            {err && <div className="err">{err}</div>}
            <div className="card-actions">
              <button onClick={() => setEditing(null)}>Cancel</button>
              <button className="primary" onClick={save}>Save</button>
            </div>
          </div>
        </div>
      )}
    </Page>
  );
}

export function AppsPage({ bots, activeId, onClose }: { bots: Bot[]; activeId: string; onClose: () => void }) {
  const [apps, setApps] = useState<AppInfo[]>([]);
  const [botId, setBotId] = useState(activeId);
  useEffect(() => { api.apps().then(setApps).catch(() => {}); }, []);
  const bot = bots.find((b) => b.id === botId) ?? bots[0];
  if (!bot) return <Page title="Apps" onClose={onClose}><p className="hint">No bots yet.</p></Page>;
  const off = bot.apps_off ?? [];
  const toggle = (id: string) =>
    api.setApps(bot.id, off.includes(id) ? off.filter((x) => x !== id) : [...off, id]).catch((e) => alert(String(e)));

  return (
    <Page title="Apps" onClose={onClose}>
      <p className="hint">Choose what each bot is allowed to use. Changes apply from the bot's next message.</p>
      <label className="inline">Bot
        <select value={bot.id} onChange={(e) => setBotId(e.target.value)}>
          {bots.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
        </select>
      </label>
      <div className="list">
        {apps.map((a) => (
          <label key={a.id} className="list-row switch-row">
            <div className="grow"><b>{a.label}</b><small>{a.about}</small></div>
            <input type="checkbox" className="switch" checked={!off.includes(a.id)} onChange={() => toggle(a.id)} />
          </label>
        ))}
      </div>
    </Page>
  );
}

export function SettingsPage({ settings, models, onSave, onClose }: {
  settings: Settings; models: string[]; onSave: (s: Settings) => Promise<void>; onClose: () => void;
}) {
  const [about, setAbout] = useState(settings.about_you ?? "");
  const [saved, setSaved] = useState(false);
  useEffect(() => setAbout(settings.about_you ?? ""), [settings.about_you]);
  const save = async (s: Settings) => { await onSave(s); setSaved(true); setTimeout(() => setSaved(false), 1500); };

  return (
    <Page title="Settings" onClose={onClose}>
      <section>
        <h4>Default model for new bots</h4>
        <select value={settings.default_model || models[0]} onChange={(e) => save({ default_model: e.target.value })}>
          {models.map((m) => <option key={m}>{m}</option>)}
        </select>
      </section>
      <section>
        <h4>About you</h4>
        <p className="hint">Every bot reads this. Don't put passwords here.</p>
        <textarea rows={5} value={about} placeholder="e.g. My name is Alex. I'm a student. Answer in English." onChange={(e) => setAbout(e.target.value)} />
        <div><button className="primary" disabled={about === (settings.about_you ?? "")} onClick={() => save({ about_you: about })}>Save</button></div>
      </section>
      <section>
        <h4>Theme</h4>
        <div className="seg">
          {[["system", "System"], ["light", "Light"], ["dark", "Dark"]].map(([v, l]) => (
            <button key={v} className={(settings.theme || "system") === v ? "on" : ""} onClick={() => save({ theme: v })}>{l}</button>
          ))}
        </div>
      </section>
      {saved && <div className="toast">Saved</div>}
    </Page>
  );
}
