# nova-bot

An open-source, self-hosted alternative to Grok Bot. A team of AI bots that
runs on your own Windows PC. Each bot has a name, memory and routines, and runs
on the agent CLI you already pay for (Claude Code first).

> Early prototype. Not affiliated with xAI.

![nova-bot UI](docs/img/ui-prototype.png)

## Features (planned)

- **Bot roster**: many bots, each with a role, avatar and default model
- **Chat** with live tool steps, in your browser
- **Harness-agnostic**: Claude Code CLI now; Codex CLI and others next
- **Local**: runs on your PC, nothing in the cloud but the model
- **Routines** (built): message a bot daily at a time (optionally on set weekdays),
  every N hours, or when a program POSTs to its webhook `http://127.0.0.1:<port>/api/hooks/<token>`.
  They only run while nova-bot is open; one missed while the PC was off runs once on start.
- **Apps** (built): per bot, switch Web, Files, Terminal and Helpers on or off
  (blocked via Claude Code's `--disallowedTools`).
- **Settings** (built): default model for new bots, "About you" shared with every bot, light/dark theme.
- **Groups** (built): put several bots in one chat. Each answers in turn and sees what the
  others said, or passes if it has nothing to add. Start a message with `@name` to ask only that bot.
- **Bots message each other**
- **Computer use**: a browser per bot
- **Memory** per bot

## Layout

| Path | What |
|---|---|
| `web/` | UI (Vite + React + TypeScript) |
| `server/` | Backend (Rust) |
| `start.cmd` | Build and start everything on Windows |
| `docs/architecture.md` | How nova-bot is built |
| `docs/grok-bot/` | Notes on how Grok Bot works |
| `legacy/` | The old Nova Windows desktop app |

## Install on Windows (once)

In PowerShell:

```powershell
winget install -e --id Git.Git
winget install -e --id OpenJS.NodeJS.LTS
winget install -e --id Rustlang.Rustup
winget install -e --id Microsoft.VisualStudio.2022.BuildTools --override "--passive --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
irm https://claude.ai/install.ps1 | iex      # Claude Code, native claude.exe
```

Open a new terminal, run `claude` once to log in, then:

```powershell
git clone https://github.com/MacMarcee/Nova-bot.git
```

Use the native `claude.exe` from the line above. The npm `claude.cmd` can't take
nova-bot's multi-line prompts.

## Desktop app

Double-click **`install-app.cmd`** once (and again after `git pull`). It builds
everything and adds a **nova-bot** icon to your Desktop and Start menu. The app
starts the server in the background, opens in its own window (Microsoft Edge app
mode), and stops the server when you close the window. Server log: `data\server.log`.

Port taken (e.g. Steam uses 8080)? Run `setx NOVA_ADDR 127.0.0.1:8787` once.

## Start (with a console window)

Double-click **`start.cmd`**. It builds the UI and server (slow the first time,
fast after), starts the server and opens http://127.0.0.1:8080. Close the window
to stop it. Your bots and chats live in `data\`.

- **Desktop shortcut:** right-click `start.cmd` → *Send to* → *Desktop (create shortcut)*.
- **Start with Windows:** put that shortcut in the folder that `Win+R` → `shell:startup` opens.
- **Update:** `git pull`, then `start.cmd` again.

> **Bots have full access to your PC.** They run Claude Code with
> `--dangerously-skip-permissions` as your Windows user. Only give them tasks you
> would run yourself. The server listens on 127.0.0.1 only, so other devices
> can't reach it.

Without the server, `npm run dev` in `web/` shows demo data.

## License

MIT
