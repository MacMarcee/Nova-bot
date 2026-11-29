# AGENTS.md

## How to answer
- Be very concise. Short sentences, plain English.

## What this is
nova-bot: an open-source, self-hosted alternative to Grok Bot. Always-on bots,
each with its own screen on one shared Linux VPS, plus memory, routines and tools.

## Rules
- Build as much as possible in **Rust** (fast, memory safe, small binaries). The web UI is TypeScript.
- **Harness-agnostic**: bots run on an agent CLI under the hood (Claude Code CLI first; Codex CLI, others later).
  We don't build our own harness. Each harness is one small adapter.
- Keep it minimal. This is a quick prototype for self-hosters, not a SaaS. No over-engineering.
- Our own branding and icons. Never copy Grok Bot's assets or name.
- Never commit secrets. `.env` is gitignored; `.env.example` lists the keys.

## Layout
- `web/` UI (Vite + React + TS)
- `server/` Rust backend (axum + tokio + SQLite)
- `deploy/` VPS setup, systemd, Caddy, auto-deploy
- `docs/` architecture + `docs/grok-bot/` notes on how Grok Bot works
- `legacy/` the old Windows Nova app; port useful parts, don't extend it
