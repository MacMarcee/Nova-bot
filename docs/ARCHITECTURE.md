# Nova architecture

Nova is an open-source, self-hosted team of always-on AI bots. The whole system
runs on one Linux VPS. You use it from any browser, or as an installed app on
your desktop or phone. The bots keep working when your laptop is closed.

It follows the same model as xAI's Grok Bot: bots that persist, each with its
own computer screen, memory, tools and routines.

## The five things a user sees

| Concept | What it is |
|---|---|
| **Bot** | A persistent agent with a name, avatar, role, memory, screen and tools. The UI is built around a roster of bots, not a list of chats. |
| **Chat** | Where you talk to a bot, or to a group of bots. |
| **Prompt** | An instruction. Used once, saved as a **Skill** (reusable how-to), or run as a **Routine** (on a schedule or when an event happens). |
| **Tool** | Shell, files, browser, desktop control, web search, apps (MCP servers), other bots. |
| **Artifact** | A file a bot produced: a doc, sheet, code, image. |

## System diagram

```
 You (browser / PWA / desktop app / Discord / Telegram / email)
        │ HTTPS + WebSocket
 ┌──────▼─────────────────── VPS (docker compose) ─────────────────────────┐
 │ caddy        HTTPS, auth cookie, reverse proxy                          │
 │   │                                                                     │
 │ server       FastAPI control plane (Python)                             │
 │   ├─ api        REST + WebSocket: bots, chats, approvals, live events   │
 │   ├─ runtime    turn queue → agent loop → model → tools (per bot)       │
 │   ├─ scheduler  cron routines + triggers (webhook, email, chat)         │
 │   ├─ approvals  rules ("Ask first"/"Allow") + auto-review judge         │
 │   ├─ vault      encrypted logins/keys; the model never sees the values  │
 │   ├─ mcp        MCP client manager (apps, custom servers)               │
 │   └─ sqlite     bots, chats, memory, routines, runs, audit log          │
 │   │  HTTP (internal network only)                                       │
 │ computer     shared bot computer (Debian container)                     │
 │   ├─ agentd     small HTTP daemon: exec, files, screenshot, input       │
 │   ├─ Xvfb :1…:N one virtual screen per bot                              │
 │   ├─ Chromium   persistent profile (logins shared by all bots), CDP     │
 │   ├─ noVNC      watch a screen live, or take control                    │
 │   └─ /workspace files that persist between tasks                        │
 │                                                                         │
 │ ollama       optional, if the VPS has the RAM/GPU for local models      │
 └─────────────────────────────────────────────────────────────────────────┘
```

Why this split: the **server** holds the secrets (vault key, OAuth tokens, model
API keys) and the **computer** never gets them. A prompt injection that takes
over the browser or the shell still can't read the vault. Grok Bot draws the same
line: app tokens stay on the backend, and all bots share one computer.

## How one request flows

"Sign me up for the same conference as last year and expense it."

1. **Queue.** The message is saved, and a *turn* job is queued for that bot. Turns
   live in SQLite, so they survive a restart.
2. **Context.** The runtime builds the prompt: the bot's role, shared facts about
   you, the bot's own rules and work log, its skills, and the recent chat.
3. **Loop.** Model → tool calls → results → model, until it answers. Every step
   streams to the UI over WebSocket.
4. **Gate.** Before each side-effecting tool call, approvals checks: a rule match →
   ask or allow; otherwise a cheap model judges the risk. If it needs you, it
   posts an approval card and the turn sleeps until you answer.
5. **Secrets.** The bot asks for `vault:tickets.example.com`. The server fills
   the login straight into the page through CDP; the model only gets "filled".
   If the login is missing, a **secure form** card asks you, and the value goes
   straight into the vault.
6. **Takeover.** For CAPTCHAs, SSO or passkeys, the bot posts "take control". You
   open that bot's screen in noVNC, do the one step, and press Continue.
7. **Done.** The answer, the artifacts, and a work-log entry are saved, and a
   notification goes out (web push / Discord / Telegram).

Only your own messages count as instructions. Tool output (web pages, emails) is
wrapped and labelled as untrusted data.

## Memory

- **About you** (shared by all bots): name, time zone, language.
- **Per bot**: rules ("use the work card for conferences"), preferences, and a
  dated work log.
- Tools: `remember`, `forget`, `recall` (embedding search over the work log).
- Secrets never go into memory; they go into the vault.

## Routines and triggers

A routine = owner bot + skill/prompt + trigger + approval boundary.

- `schedule`: cron-like, in plain words ("weekdays at 8:00"), in your time zone.
  This ports Nova's existing `routines.py` parser.
- `webhook`: `POST /hooks/<id>` with `Authorization: Bearer <key>`.
- `email`: mail to the bot's own inbox (IMAP polling).
- `chat`: a Discord/Telegram mention or keyword.
- `bot`: another bot messages it. Bots can hand work to each other.

New routines wait for their next run; **Test** runs one now.

## Tools

| Tool | Runs where |
|---|---|
| `shell`, `files` | computer (agentd) |
| `browser` (Playwright over CDP: open, read, click, fill) | computer |
| `computer` (screenshot + mouse/keys, for non-browser apps) | computer, on the bot's own screen |
| `web_search`, `web_read` | server (ports `webknow.py`) |
| `mcp:*` | MCP servers: remote HTTPS, or run as a command on the computer |
| `message_bot`, `create_routine`, `save_skill` | server |

Apps are preferred over clicking through a website. The browser is the fallback.

## Models

One small interface, `chat(messages, tools, stream)`, with three adapters:

- **OpenAI-compatible**: xAI, OpenAI, OpenRouter, Groq, vLLM, LM Studio
- **Anthropic**
- **Ollama**: ports Nova's `llm.py`

Each bot picks its model. Approval judging and memory work use a cheap model.

## UI (web, installable PWA)

- **Roster**: bots with avatar, status ("working on…", "needs you"), last line.
- **Chat**: streamed steps, tool cards, approval cards, secure-form cards.
- **Screen panel**: live view of the bot's screen; **Take control**.
- **Inbox**: everything waiting for you, across all bots.
- **Routines, Skills, Apps, Vault, Settings**.

Stack: React + Vite + Tailwind, built to static files and served by the server.
The current pywebview window can become a thin desktop shell that points at the
VPS.

## Repo layout

```
nova/
├── docker-compose.yml
├── Caddyfile
├── .env.example            # NOVA_SECRET_KEY, model API keys, domain
├── server/
│   ├── pyproject.toml
│   ├── nova/
│   │   ├── main.py         # FastAPI app, auth, WebSocket hub
│   │   ├── db.py           # SQLite schema + queries
│   │   ├── bots.py         # roster, profiles, bot-to-bot messages
│   │   ├── runtime.py      # turn queue + agent loop (from agent.py)
│   │   ├── models.py       # model adapters (from llm.py)
│   │   ├── memory.py
│   │   ├── skills.py
│   │   ├── routines.py     # scheduler + triggers (from routines.py)
│   │   ├── approvals.py
│   │   ├── vault.py        # replaces the Windows-only secretstore.py
│   │   ├── mcp.py
│   │   ├── channels/       # discord.py, telegram.py, email.py, push.py
│   │   └── tools/          # shell, files, browser, computer, web, ...
│   └── tests/
├── computer/
│   ├── Dockerfile          # Debian + Xvfb + Chromium + noVNC + tools
│   ├── entrypoint.sh
│   └── agentd.py           # exec/files/screenshot/input HTTP API
├── web/                    # React UI
├── desktop/                # thin pywebview shell (optional)
├── legacy/                 # today's Windows Nova, ported piece by piece
└── docs/
```

## Deploy

```
git clone … && cd nova
cp .env.example .env    # set the domain, a password, and model keys
docker compose up -d
```

VPS size: 4 vCPU / 8 GB RAM minimum (each live Chromium screen needs about
0.5–1 GB). Local models need much more, so use API models on a small VPS.

## Build order

1. **Core**: server + SQLite + one bot + chat UI + model adapters + shell/files
   on the computer. End-to-end on the VPS.
2. **Computer**: per-bot screens, browser tool, live noVNC view, takeover.
3. **Safety**: approvals, rules, auto-review, vault, secure forms, audit log.
4. **Always-on**: routines, webhooks, the bot's own email, push notifications.
5. **Many bots**: roster, bot-to-bot, group chats, skills library.
6. **Apps**: MCP manager; port Nova's integrations (mail, Discord, KRÉTA,
   Moodle) as plugins.
