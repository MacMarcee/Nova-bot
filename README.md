# Nova

An open-source, self-hosted team of always-on AI bots. Each bot has its own
screen on a shared Linux computer on your VPS, plus memory, tools and routines.
You use it from any browser or desktop.

**Target design:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The code below is
today's Windows desktop version, which will be ported into that design.

## What it does

- **Chat + tools**: an agent loop with a guard that catches "I did X" claims when no tool actually ran
- **Desktop control**: opens apps, clicks, types, takes screenshots (Windows)
- **Voice**: speech-to-text (faster-whisper) and text-to-speech (Piper), English + Hungarian
- **Routines**: scheduled tasks ("every morning at 7, …"), with optional pushes to your phone
- **Integrations**: mail, Discord, Moodle, KRÉTA, Instagram saved reels, YouTube/video
- **Web + knowledge**: search, read pages, local embeddings
- **Self-improvement**: learns rules and writes its own tools (`selfdev.py`)

## Quick start

```bash
# 1. Install Ollama and pull the models
ollama pull qwen3:14b
ollama pull qwen3-vl:8b-instruct
ollama pull qwen3-embedding:0.6b

# 2. Install Python deps (Python 3.11+)
pip install -r requirements.txt
playwright install chromium

# 3. Configure (optional: without config.json it uses the template)
cp config.example.json config.json

# 4. Run
python app.py        # Windows: double-click Nova.bat
```

## Layout

| Path | What |
|---|---|
| `app.py`, `ui.html` | Desktop window (pywebview) and UI |
| `agent.py`, `llm.py`, `tools.py` | Agent loop, Ollama client, core tools |
| `control.py`, `shell.py` | Desktop and shell control, with safety modes |
| `voice.py` | STT / TTS |
| `routines.py`, `digest.py`, `todo.py` | Scheduling, daily digest, todos |
| `mail.py`, `discord_chat.py`, `phone.py`, `remote.py` | Channels |
| `school.py`, `kreta.py`, `moodle.py`, `study.py` | School integrations |
| `webknow.py`, `igbrowser.py`, `saved_reels.py`, `video.py` | Web, Instagram, video |
| `selfdev.py`, `plugin_runner.py` | Self-improvement and plugins |
| `data/` | Local state: memory, settings, encrypted secrets (gitignored) |
| `tests/` | `python -m unittest discover tests` |

## Status

Early. Today: a Windows desktop app. Next: the self-hosted VPS version (see the build order in the architecture doc).

## License

MIT
