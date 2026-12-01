import { useEffect, useState, type ReactNode } from "react";
import { api, groupTime, toBot, toMessage, type Group, type Routine, type ServerEvent, type Settings } from "./api";
import { Avatar } from "./Avatar";
import { AppsPage, RoutinesPage, SettingsPage, schedule } from "./Pages";
import * as seed from "./data";
import type { Bot, Message, Shape } from "./data";

const COLORS = ["#5b5bd6", "#12a594", "#e54d2e", "#ffb224", "#d6409f", "#0090ff"];
const SHAPES: Shape[] = ["round", "square", "tall", "wide"];

// Tiny markdown: **bold** and "- " lists. Enough for bot replies.
function Md({ text }: { text: string }) {
  const inline = (s: string) =>
    s.split(/(\*\*[^*]+\*\*)/g).map((p, i) => (p.startsWith("**") ? <b key={i}>{p.slice(2, -2)}</b> : p));
  const out: ReactNode[] = [];
  let list: string[] = [];
  const flush = () => {
    if (list.length) out.push(<ul key={out.length}>{list.map((l, i) => <li key={i}>{inline(l)}</li>)}</ul>);
    list = [];
  };
  for (const line of text.split("\n")) {
    if (line.startsWith("- ")) list.push(line.slice(2));
    else {
      flush();
      if (line.trim()) out.push(<p key={out.length}>{inline(line)}</p>);
    }
  }
  flush();
  return <>{out}</>;
}

// A group's face: its first members' avatars, overlapping.
function Stack({ bots, size = 36 }: { bots: Bot[]; size?: number }) {
  const shown = bots.slice(0, 3);
  const s = Math.round(size * 0.62);
  return (
    <div className="stack" style={{ width: size, height: size }}>
      {shown.map((b, i) => (
        <span key={b.id} style={{ left: (i * (size - s)) / Math.max(shown.length - 1, 1), top: i % 2 ? size - s : 0 }}>
          <Avatar color={b.color} shape={b.shape} size={s} />
        </span>
      ))}
    </div>
  );
}

function StatusDot({ status }: { status: Bot["status"] }) {
  return <span className={`dot ${status}`} title={status} />;
}

export default function App() {
  const [bots, setBots] = useState<Bot[]>(seed.bots);
  const [chats, setChats] = useState<Record<string, Message[]>>(seed.chats);
  const [activeId, setActiveId] = useState(seed.bots[0].id);
  const [panel, setPanel] = useState(true);
  const [draft, setDraft] = useState("");
  const [creating, setCreating] = useState(false);
  const [query, setQuery] = useState("");
  const [live, setLive] = useState(false); // true when nova-server answers
  const [models, setModels] = useState<Record<string, string[]>>(seed.MODELS);
  const [view, setView] = useState<"chat" | "routines" | "apps" | "settings">("chat");
  const [routines, setRoutines] = useState<Routine[]>([]);
  const [settings, setSettings] = useState<Settings>({});
  const [groups, setGroups] = useState<Group[]>([]);
  const [editingGroup, setEditingGroup] = useState<Partial<Group> | null>(null);
  const [closed, setClosed] = useState<string[]>(() => JSON.parse(localStorage.getItem("closedGroups") ?? "[]"));

  // Load real bots; keep the demo data if the server isn't running.
  useEffect(() => {
    api.bots().then((bs) => {
      setLive(true); setBots(bs); setChats({}); if (bs[0]) setActiveId(bs[0].id);
      api.harnesses().then((hs) => setModels(Object.fromEntries(hs.map((h) => [h.id, h.models]))));
      api.routines().then(setRoutines);
      api.settings().then(setSettings);
      api.groups().then(setGroups);
    }).catch(() => {});
  }, []);

  // Theme: "system" follows Windows; light/dark override it.
  useEffect(() => {
    const mq = matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const t = settings.theme || "system";
      document.documentElement.dataset.theme = t === "system" ? (mq.matches ? "dark" : "light") : t;
    };
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [settings.theme]);

  // Live updates from the server.
  useEffect(() => {
    if (!live) return;
    const es = new EventSource("/api/events");
    es.onmessage = (e) => {
      const ev: ServerEvent = JSON.parse(e.data);
      if (ev.type === "bot") {
        const b = toBot(ev.bot);
        setBots((bs) => (bs.some((x) => x.id === b.id) ? bs.map((x) => (x.id === b.id ? b : x)) : [...bs, b]));
      } else if (ev.type === "deleted") {
        setBots((bs) => bs.filter((x) => x.id !== ev.id));
        setRoutines((rs) => rs.filter((r) => r.bot_id !== ev.id));
      } else if (ev.type === "routine") {
        const r = ev.routine;
        setRoutines((rs) => (rs.some((x) => x.id === r.id) ? rs.map((x) => (x.id === r.id ? r : x)) : [...rs, r]));
      } else if (ev.type === "routine_deleted") {
        setRoutines((rs) => rs.filter((r) => r.id !== ev.id));
      } else if (ev.type === "group") {
        const g = ev.group;
        setGroups((gs) => (gs.some((x) => x.id === g.id) ? gs.map((x) => (x.id === g.id ? g : x)) : [g, ...gs]));
      } else if (ev.type === "group_deleted") {
        setGroups((gs) => gs.filter((g) => g.id !== ev.id));
      } else {
        const m = toMessage(ev.message);
        setChats((c) => {
          const list = c[ev.message.bot_id];
          if (!list || list.some((x) => x.id === m.id)) return c; // not loaded yet, or a duplicate
          return { ...c, [ev.message.bot_id]: [...list, m] };
        });
      }
    };
    return () => es.close();
  }, [live]);

  // Load a chat the first time you open it. Group chats use the key "g:<id>".
  useEffect(() => {
    if (!live || !activeId || chats[activeId]) return;
    const load = activeId.startsWith("g:") ? api.groupMessages(activeId.slice(2)) : api.messages(activeId);
    load.then((ms) => setChats((c) => ({ ...c, [activeId]: ms })));
  }, [live, activeId]);

  const newBotDialog = creating && <NewBot defaultModel={settings.default_model} onClose={() => setCreating(false)} onCreate={async (b) => {
    const made = live ? await api.create(b) : b;
    setBots((bs) => (bs.some((x) => x.id === made.id) ? bs : [...bs, made]));
    setChats((c) => ({ ...c, [made.id]: [] })); setActiveId(made.id); setCreating(false);
  }} />;

  const group = groups.find((g) => "g:" + g.id === activeId);
  const bot = bots.find((b) => b.id === activeId) ?? bots[0];
  if (!bot) return (
    <div className="empty">
      <p>No bots yet.</p>
      <button className="primary" onClick={() => setCreating(true)}>New bot</button>
      {newBotDialog}
    </div>
  );
  const chatKey = group ? activeId : bot.id;
  const msgs = chats[chatKey] ?? [];
  const byId = (id?: string | null) => bots.find((b) => b.id === id);
  const members = group ? group.members.map(byId).filter((b): b is Bot => !!b) : [];
  const busy = members.filter((b) => b.status === "working");

  const remove = async () => {
    if (!confirm(`Delete ${bot.name} and its whole chat history? This can't be undone.`)) return;
    try { if (live) await api.remove(bot.id); }
    catch (e) { alert(`Couldn't delete ${bot.name}: ${e}`); return; }
    setBots((bs) => bs.filter((b) => b.id !== bot.id));
    setChats(({ [bot.id]: _gone, ...rest }) => rest);
    setActiveId(bots.find((b) => b.id !== bot.id)?.id ?? "");
  };
  const setBot = (patch: Partial<Bot>) => {
    setBots((bs) => bs.map((b) => (b.id === bot.id ? { ...b, ...patch } : b)));
    if (live) api.update(bot.id, patch);
  };
  const push = (m: Message) => setChats((c) => ({ ...c, [bot.id]: [...(c[bot.id] ?? []), m] }));

  const send = () => {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    if (group) { api.sendGroup(group.id, text).catch((e) => alert(String(e))); return; }
    if (live) { api.send(bot.id, text); return; }
    const time = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    push({ kind: "user", text, time });
    push({ kind: "bot", text: "Demo mode: start nova-server to talk to real bots.", time });
  };

  const decide = (ok: boolean) => {
    setChats((c) => ({
      ...c,
      [bot.id]: c[bot.id].map((m) =>
        m.kind === "approval" ? { kind: "step", tool: ok ? "approved" : "declined", detail: m.action + " · " + m.detail } : m,
      ),
    }));
    setBot({ status: "idle", activity: "Idle" });
  };

  const removeGroup = async (g: Group) => {
    if (!confirm(`Delete the group "${g.name}" and its chat? The bots stay.`)) return;
    try { await api.deleteGroup(g.id); } catch (e) { alert(String(e)); return; }
    setGroups((gs) => gs.filter((x) => x.id !== g.id));
    setActiveId(bots[0]?.id ?? "");
  };
  const saveGroup = async (g: Partial<Group>) => {
    const saved = g.id ? await api.updateGroup(g.id, g) : await api.createGroup(g);
    setGroups((gs) => (gs.some((x) => x.id === saved.id) ? gs.map((x) => (x.id === saved.id ? saved : x)) : [saved, ...gs]));
    setActiveId("g:" + saved.id); setView("chat"); setEditingGroup(null);
  };

  // Sidebar: each group is a folder with its bots under it. A bot in two groups shows in both.
  const q = query.toLowerCase();
  const shown = bots.filter((b) => (b.name + b.role).toLowerCase().includes(q));
  const shownGroups = groups
    .map((g) => {
      const all = g.members.map(byId).filter((b): b is Bot => !!b);
      return { g, list: g.name.toLowerCase().includes(q) ? all : all.filter((b) => shown.includes(b)) };
    })
    .filter(({ g, list }) => list.length || g.name.toLowerCase().includes(q));
  const loose = shown.filter((b) => !groups.some((g) => g.members.includes(b.id)));
  const toggleFolder = (id: string) => {
    const next = closed.includes(id) ? closed.filter((x) => x !== id) : [...closed, id];
    setClosed(next); localStorage.setItem("closedGroups", JSON.stringify(next));
  };
  const botRow = (b: Bot, nested: boolean) => (
    <button key={b.id} className={`row ${nested ? "nested" : ""} ${b.id === activeId ? "active" : ""}`} onClick={() => { setActiveId(b.id); setView("chat"); }}>
      <div className="av"><Avatar color={b.color} shape={b.shape} size={nested ? 28 : 36} /><StatusDot status={b.status} /></div>
      <div className="meta">
        <div className="top"><b>{b.name}</b><time>{b.time}</time></div>
        <div className="last">{b.last}</div>
      </div>
    </button>
  );
  const needsYou = bots.filter((b) => b.status === "needs-you").length;

  return (
    <div className={`app ${panel && view === "chat" ? "with-panel" : ""}`}>
      <aside className="sidebar">
        <div className="brand">
          <svg width="22" height="22" viewBox="0 0 32 32"><rect width="32" height="32" rx="9" fill="#5b5bd6" /><path d="M16 6l2.6 7.4L26 16l-7.4 2.6L16 26l-2.6-7.4L6 16l7.4-2.6z" fill="#fff" /></svg>
          <span>nova-bot</span>
        </div>
        <input className="search" placeholder="Search bots and groups" value={query} onChange={(e) => setQuery(e.target.value)} />
        {!live && <div className="demo">Demo data · server not running</div>}
        {needsYou > 0 && <div className="inbox">{needsYou} waiting for you</div>}
        <nav className="roster">
        {live && <div className="section">
          <span>Groups</span>
          <button className="icon" title="New group" onClick={() => setEditingGroup({ name: "", members: [] })}>+</button>
        </div>}
        {shownGroups.map(({ g, list }) => {
          const open = !closed.includes(g.id) || !!query;
          const all = g.members.map(byId).filter((b): b is Bot => !!b);
          return (
            <div key={g.id} className="folder">
              <div className="folder-head">
                <button className="chev" title={open ? "Hide bots" : "Show bots"} onClick={() => toggleFolder(g.id)}>{open ? "▾" : "▸"}</button>
                <button className={`row ${"g:" + g.id === activeId ? "active" : ""}`} onClick={() => { setActiveId("g:" + g.id); setView("chat"); }}>
                  <div className="av"><Stack bots={all} />{all.some((b) => b.status === "working") && <span className="dot working" />}</div>
                  <div className="meta">
                    <div className="top"><b>{g.name}</b><time>{groupTime(g)}</time></div>
                    <div className="last">{open ? g.last : `${all.length} bots · ${g.last}`}</div>
                  </div>
                </button>
              </div>
              {open && <div className="folder-bots">{list.map((b) => botRow(b, true))}</div>}
            </div>
          );
        })}
        <div className="section">
          <span>{groups.length ? "Bots without a group" : "Bots"}</span>
          <button className="icon" title="New bot" onClick={() => setCreating(true)}>+</button>
        </div>
          {loose.map((b) => botRow(b, false))}
        </nav>
        <div className="foot">
          {(["routines", "apps", "settings"] as const).map((v) => (
            <a key={v} className={view === v ? "on" : ""} onClick={() => (live ? setView(view === v ? "chat" : v) : alert("Start nova-server to use this."))}>
              {v[0].toUpperCase() + v.slice(1)}
            </a>
          ))}
          <small>open source · self-hosted</small>
        </div>
      </aside>

      {view === "routines" && <RoutinesPage bots={bots} routines={routines} onClose={() => setView("chat")} onOpenBot={(id) => { setActiveId(id); setView("chat"); }} />}
      {view === "apps" && <AppsPage bots={bots} activeId={bot.id} onClose={() => setView("chat")} />}
      {view === "settings" && <SettingsPage settings={settings} models={models["claude-code"] ?? []} onClose={() => setView("chat")}
        onSave={async (s) => { try { setSettings(await api.saveSettings(s)); } catch (e) { alert(String(e)); } }} />}

      {view === "chat" && <main className="chat">
        <header>
          <button className="who" onClick={() => setPanel(!panel)} title="Show details">
            {group ? <>
              <Stack bots={members} size={28} />
              <div><b>{group.name}</b><small>{busy.length ? `${busy.map((b) => b.name).join(", ")} working…` : members.map((b) => b.name).join(", ")}</small></div>
            </> : <>
              <Avatar color={bot.color} shape={bot.shape} size={28} />
              <div><b>{bot.name}</b><small>{bot.role} · {bot.activity}</small></div>
            </>}
          </button>
        </header>
        <div className="messages">
          {group && !msgs.length && <p className="hint">Each bot answers in turn and sees what the others said. Start with @name to ask only that bot.</p>}
          {msgs.map((m, i) => {
            if (m.kind === "user" && m.sender) return <div key={i} className="msg user from-bot"><small>from {m.sender}</small><Md text={m.text} /></div>;
            if (m.kind === "user") return <div key={i} className="msg user"><Md text={m.text} /></div>;
            if (m.kind === "bot" && group) {
              const b = byId(m.sender);
              return <div key={i} className="msg bot in-group">
                <div className="said">{b && <Avatar color={b.color} shape={b.shape} size={18} />}<b>{b?.name ?? m.sender}</b><time>{m.time}</time></div>
                <Md text={m.text} />
              </div>;
            }
            if (m.kind === "bot") return <div key={i} className="msg bot"><Md text={m.text} /></div>;
            if (m.kind === "error") return <div key={i} className="step error"><span>error</span>{m.text}</div>;
            if (m.kind === "step") return <div key={i} className="step"><span>{m.tool}</span>{m.detail}</div>;
            return (
              <div key={i} className="card">
                <div className="card-title">Needs your OK · {m.action}</div>
                <div className="card-body">{m.detail}</div>
                <div className="card-actions">
                  <button onClick={() => decide(false)}>Not now</button>
                  <button className="primary" onClick={() => decide(true)}>Allow</button>
                </div>
              </div>
            );
          })}
        </div>
        <div className="composer">
          {!group && <select className="model" value={bot.model} onChange={(e) => setBot({ model: e.target.value })}>
            {(models[bot.harness] ?? [bot.model]).map((m) => <option key={m}>{m}</option>)}
          </select>}
          <div className="input">
            <textarea
              rows={1} placeholder={group ? `Message ${group.name} · @name asks one bot` : `Message ${bot.name}`} value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
            />
            <button className="send" onClick={send} disabled={!draft.trim()}>↑</button>
          </div>
        </div>
      </main>}

      {panel && view === "chat" && group && (
        <aside className="panel">
          <div className="profile">
            <Stack bots={members} size={56} />
            <b>{group.name}</b>
            <small>{members.length} bots</small>
          </div>
          <h4>Members</h4>
          <p className="hint">They answer in this order.</p>
          {members.map((b) => (
            <button key={b.id} className="row" onClick={() => setActiveId(b.id)}>
              <div className="av"><Avatar color={b.color} shape={b.shape} size={28} /><StatusDot status={b.status} /></div>
              <div className="meta"><b>{b.name}</b><div className="last">{b.role}</div></div>
            </button>
          ))}
          <button className="link" onClick={() => setEditingGroup(group)}>Edit group</button>
          <button className="danger" onClick={() => removeGroup(group)} disabled={busy.length > 0}
            title={busy.length ? "Wait until the bots finish" : "Delete this group"}>Delete group</button>
        </aside>
      )}

      {panel && view === "chat" && !group && (
        <aside className="panel">
          <div className="profile">
            <Avatar color={bot.color} shape={bot.shape} size={56} />
            <b>{bot.name}</b>
            <small>{bot.role} · runs on {bot.harness}</small>
          </div>
          <h4>Screen</h4>
          <div className="screen">
            <div className="screen-bar"><i /><i /><i /><span>{bot.status === "working" ? "github.com/vercel-labs/agent-browser" : "idle"}</span></div>
            <div className="screen-body">{bot.status === "working" ? "Live view" : "Nothing on screen"}</div>
          </div>
          <h4>Routines</h4>
          {(() => {
            const list = live
              ? routines.filter((r) => r.bot_id === bot.id).map((r) => ({ name: r.name, when: schedule(r), paused: r.paused }))
              : seed.routines[bot.id] ?? [];
            return <>
              {!list.length && <div className="item"><small>No routines yet</small></div>}
              {list.map((r) => <div key={r.name} className="item"><b>{r.name}</b><small>{r.paused ? "Paused" : r.when}</small></div>)}
              {live && <button className="link" onClick={() => setView("routines")}>Manage routines</button>}
            </>;
          })()}
          <h4>Memory</h4>
          {!(seed.memory[bot.id] ?? []).length && <div className="item"><small>Kept in the bot's MEMORY.md</small></div>}
          {(seed.memory[bot.id] ?? []).map((m) => <div key={m} className="item"><small>{m}</small></div>)}
          <button className="danger" onClick={remove} disabled={bot.status === "working"}
            title={bot.status === "working" ? "Wait until it finishes working" : "Delete this bot"}>Delete bot</button>
        </aside>
      )}

      {newBotDialog}
      {editingGroup && <GroupDialog group={editingGroup} bots={bots} onClose={() => setEditingGroup(null)} onSave={saveGroup} />}
    </div>
  );
}

function GroupDialog({ group, bots, onClose, onSave }: {
  group: Partial<Group>; bots: Bot[]; onClose: () => void; onSave: (g: Partial<Group>) => Promise<void>;
}) {
  const [name, setName] = useState(group.name ?? "");
  const [picked, setPicked] = useState<string[]>(group.members ?? []);
  const [err, setErr] = useState("");
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const save = () => onSave({ id: group.id, name: name.trim(), members: picked }).catch((e) => setErr(String(e).replace(/^Error: /, "")));
  return (
    <div className="overlay" onClick={onClose}>
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <h3>{group.id ? "Edit group" : "New group"}</h3>
        <label>Name<input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. School team" /></label>
        <label>Bots <small>{picked.length} picked · they answer in the order you pick them</small></label>
        <div className="pick-list">
          {bots.map((b) => {
            const n = picked.indexOf(b.id);
            return (
              <button key={b.id} className={`row ${n >= 0 ? "active" : ""}`} onClick={() => toggle(b.id)}>
                <Avatar color={b.color} shape={b.shape} size={28} />
                <div className="meta"><b>{b.name}</b><div className="last">{b.role}</div></div>
                <span className="order">{n >= 0 ? n + 1 : ""}</span>
              </button>
            );
          })}
        </div>
        {err && <div className="err">{err}</div>}
        <div className="card-actions">
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!name.trim() || picked.length < 2} onClick={save}>{group.id ? "Save" : "Create"}</button>
        </div>
      </div>
    </div>
  );
}

function NewBot({ onClose, onCreate, defaultModel }: { onClose: () => void; onCreate: (b: Bot) => void; defaultModel?: string }) {
  const [name, setName] = useState("");
  const [role, setRole] = useState("");
  const [color, setColor] = useState(COLORS[4]);
  const [shape, setShape] = useState<Shape>("round");
  const [harness, setHarness] = useState("claude-code");
  const create = () =>
    onCreate({
      id: name.toLowerCase().replace(/\W+/g, "-") + "-" + Date.now().toString(36), name, role: role || "Assistant",
      color, shape, harness, status: "idle",
      model: defaultModel && seed.MODELS[harness].includes(defaultModel) ? defaultModel : seed.MODELS[harness][0], activity: "Idle", last: "New bot", time: "now",
    });
  return (
    <div className="overlay" onClick={onClose}>
      <div className="dialog" onClick={(e) => e.stopPropagation()}>
        <div className="dialog-head"><Avatar color={color} shape={shape} size={64} /><h3>New bot</h3></div>
        <label>Name<input autoFocus value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Scout" /></label>
        <label>What does it do?<input value={role} onChange={(e) => setRole(e.target.value)} placeholder="e.g. Research and summaries" /></label>
        <div className="pick">
          {COLORS.map((c) => <button key={c} className={c === color ? "on" : ""} style={{ background: c }} onClick={() => setColor(c)} />)}
        </div>
        <div className="pick">
          {SHAPES.map((s) => <button key={s} className={`shape ${s === shape ? "on" : ""}`} onClick={() => setShape(s)}><Avatar color={color} shape={s} size={30} /></button>)}
        </div>
        <label>Runs on
          <select value={harness} onChange={(e) => setHarness(e.target.value)}>
            <option value="claude-code">Claude Code CLI</option>
            <option value="codex">Codex CLI</option>
          </select>
        </label>
        <div className="card-actions">
          <button onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!name.trim()} onClick={create}>Create</button>
        </div>
      </div>
    </div>
  );
}
