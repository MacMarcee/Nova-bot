# Nova

An open-source, local-first personal AI agent. It runs on your own machine with
[Ollama](https://ollama.com): no cloud and no subscription.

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

Early. Windows-first; Linux and macOS support is planned.

## License

MIT
