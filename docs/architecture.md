# nova-bot architecture

Everything runs on your own Windows PC. You open the UI in your browser at
http://127.0.0.1:8080. Bots work while the PC is on and `start.cmd` is running. Spec for what we copy: [grok-bot/](grok-bot/README.md).

## Big picture

```
 Browser (desktop / phone)
     │ http://127.0.0.1:8080 (this PC only)
 ┌───▼──────────────────────── Your Windows PC ────────────────────────────┐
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
 │ data\nova.db        SQLite db                                         │
 │ data\bots\<id>      each bot's folder + MEMORY.md                      │
 └────────────────────────────────────────────────────────────────────────┘
```

## Key choices

- **Harness-agnostic.** We don't write an agent loop. Every turn spawns a harness
  CLI in the bot's folder and streams its JSON events to the UI. You use the
  subscription you already pay for (your Claude Code login on this PC).
  Adapter trait: `start(turn) -> stream of events`, `models() -> list`.
- **Rust** for the server: one small binary, low memory, hard to crash.
- **Your PC is the computer.** Bots run with your Windows account's full access
  (`--dangerously-skip-permissions`). There is no sandbox between a bot and your files.
- **State vs scratch.** `state/` is precious (db, memory, skills). `bots/<id>/` is
  the bot's working folder and can be rebuilt.
- **Self-healing.** The supervisor retries failed turns, kills hung ones (timeout),
  and logs everything.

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

Later. Vercel's `agent-browser` CLI for the browser (fast, harness-agnostic),
one browser profile per bot.

## Run

`start.cmd` builds the UI and server, then starts the server and opens the browser.
GitHub Actions (`.github/workflows/ci.yml`) builds and tests on Windows on every push.

## Build order

1. UI prototype (roster, chat, right panel), runs locally.
2. Rust server + Claude Code adapter, end to end.
3. Run locally on Windows with one command + CI.
4. Bot-to-bot, model selector, per-bot defaults.
5. Memory + routines + webhooks.
6. Computer use (agent-browser + screens + live view).
7. Approvals, vault, more harnesses.
