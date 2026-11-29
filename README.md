# nova-bot

An open-source, self-hosted alternative to Grok Bot. A team of always-on AI
bots on your own VPS. Each bot has a name, memory, routines and its own screen,
and runs on the agent CLI you already pay for (Claude Code first).

> Early prototype. Not affiliated with xAI.

## Features (planned)

- **Bot roster**: many bots, each with a role, avatar and default model
- **Chat** with live tool steps, from any browser
- **Harness-agnostic**: Claude Code CLI now; Codex CLI and others next
- **Always-on**: runs on your VPS, keeps working with your laptop closed
- **Routines**: schedules and webhooks
- **Bots message each other**
- **Computer use**: a browser per bot, which you can watch live or take over
- **Memory** per bot plus shared facts about you

## Layout

| Path | What |
|---|---|
| `web/` | UI (Vite + React + TypeScript) |
| `server/` | Backend (Rust) |
| `deploy/` | VPS setup and auto-deploy |
| `docs/architecture.md` | How nova-bot is built |
| `docs/grok-bot/` | Notes on how Grok Bot works |
| `legacy/` | The old Nova Windows desktop app |

## Self-host

Coming soon: one script on a fresh Ubuntu VPS.

## License

MIT
