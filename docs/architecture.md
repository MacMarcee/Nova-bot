# nova-bot architecture

One Linux VPS runs everything. You open the UI from any browser. Bots keep
working when your laptop is closed. Spec for what we copy: [grok-bot/](grok-bot/README.md).

## Big picture

```
 Browser (desktop / phone)
     │ HTTPS (Caddy, password)
 ┌───▼──────────────────────── VPS: Ubuntu ───────────────────────────────┐
 │ nova-server (Rust: axum + tokio + SQLite)                             │
 │   api        REST + WebSocket (bots, chats, events), serves web/dist   │
 │   supervisor starts each bot run, restarts on crash, collects logs     │
 │   scheduler  routines: schedules, webhooks                             │
 │   bus        bot-to-bot messages + UI events                           │
 │   guard      approval rules ("ask first" / "allow"), audit log         │
 │   harness/   adapters: claude (Claude Code CLI), codex, ... (1 file each)
 │      │ spawns                                                         │
 │   claude -p --output-format stream-json   (one process per turn)       │
 │      └─ tools: shell, files, agent-browser (computer use), MCP         │
 │                                                                        │
 │ /srv/nova/state     SQLite db, bot memory, skills (backed up)          │
 │ /srv/nova/bots/<id> each bot's workspace (scratch, can be wiped)       │
 │ Xvfb :N + noVNC     one screen per bot, live view + take control       │
 └────────────────────────────────────────────────────────────────────────┘
```

## Key choices

- **Harness-agnostic.** We don't write an agent loop. Every turn spawns a harness
  CLI in the bot's folder and streams its JSON events to the UI. You use the
  subscription you already pay for (e.g. Claude Code login on the VPS).
  Adapter trait: `start(turn) -> stream of events`, `models() -> list`.
- **Rust** for the server: one small binary, low memory, hard to crash.
- **One shared computer, one screen per bot**, like Grok Bot. Not a security wall
  between your own bots; the VPS is your wall.
- **State vs scratch.** `state/` is precious (db, memory, skills). `bots/<id>/` is
  the bot's working folder and can be rebuilt.
- **Self-healing.** The supervisor retries failed turns, kills hung ones (timeout),
  and logs everything. systemd restarts the server.

## Data (SQLite)

`bots` (name, avatar, role, harness, default model) · `messages` · `turns`
(status, logs) · `routines` (bot, prompt, schedule/webhook) · `memory` (bot or
shared, kind: fact/rule/log) · `rules` (approvals).

## How a message flows

1. UI posts a message → saved → a turn is queued for that bot.
2. Supervisor builds the prompt: role + shared memory + bot memory + skills + chat tail.
3. Harness CLI runs in `bots/<id>/`, with `--resume` for chat continuity.
4. Events stream over WebSocket: text, tool calls, results.
5. On finish: reply saved, work-log line added to memory, UI notified.

## Bot-to-bot

Each bot gets a tiny CLI on its PATH: `nova msg <bot> "<text>"`, `nova bots`,
`nova remember "<fact>"`, `nova routine add ...`. It calls the local API. So any
harness can use it, with no special tool support needed.

## Computer use

Vercel's `agent-browser` CLI for the browser (fast, harness-agnostic). Each bot
gets its own Chromium on its own Xvfb display, viewable through noVNC.

## Deploy

- Ubuntu VPS (4 vCPU / 8–16 GB). SSH key only, firewall (22/80/443), fail2ban, auto updates.
- Caddy for HTTPS (sslip.io domain if you have none) + password.
- systemd unit for `nova-server`.
- Auto-deploy: push to `main` → GitHub Action → SSH → pull, build, restart.

## Build order

1. UI prototype (roster, chat, right panel), runs locally.
2. Rust server + Claude Code adapter, end to end.
3. Deploy to VPS + HTTPS + password + auto-deploy.
4. Bot-to-bot, model selector, per-bot defaults.
5. Memory + routines + webhooks.
6. Computer use (agent-browser + screens + live view).
7. Approvals, vault, more harnesses.
