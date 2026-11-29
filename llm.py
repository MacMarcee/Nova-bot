"""Ollama client tuned for speed: models stay loaded, same num_ctx everywhere
(a different num_ctx makes Ollama reload the model), streaming output."""
import json
import os
import subprocess
import time

import requests

# CUDA 13 backend crashes in the NVIDIA PTX JIT on this PC (Ollama 0.40.19),
# CUDA 12 works and is fast.
SERVER_ENV = {
    "OLLAMA_LLM_LIBRARY": "cuda_v12",
    "OLLAMA_FLASH_ATTENTION": "1",
    "OLLAMA_KV_CACHE_TYPE": "q8_0",
    "OLLAMA_KEEP_ALIVE": "-1",
}


class Ollama:
    def __init__(self, cfg):
        self.cfg = cfg
        self.url = cfg["ollama_url"].rstrip("/")
        self.s = requests.Session()
        # GPU saver: the vision model (6.7 GB VRAM) is only loaded when needed and unloaded after 10 idle
        # minutes, unless the user chose to keep it loaded (Settings). Reloading it takes ~70 s from the HDD.
        self.keep_vision = False

    def vision_keep_alive(self):
        return -1 if self.keep_vision else "10m"

    def unload(self, model):
        """Free a model's VRAM now (it loads again on the next request)."""
        self.s.post(self.url + "/api/generate", json={"model": model, "keep_alive": 0}, timeout=30)

    def _opts(self):
        # use_mmap: read weights from the model file instead of keeping a reserved copy in RAM (the models
        # live on the GPU anyway). Saved ~6 GB per model of Windows' memory limit; without it Windows ran
        # out of "paging file" while watching videos. Every request must send the same load options, or
        # Ollama reloads the model (86 s from the HDD).
        return {"num_ctx": self.cfg["num_ctx"], "temperature": self.cfg["temperature"], "use_mmap": True}

    def _chat_opts(self):
        # Hard cap on one reply. Without it a model stuck repeating itself inside a tool call produces
        # no output at all (Ollama holds tool-call text back) and Nova waits forever.
        return {**self._opts(), "num_predict": int(self.cfg.get("max_reply_tokens", 6144)),
                "repeat_penalty": 1.05}

    def alive(self):
        try:
            return self.s.get(self.url + "/api/version", timeout=1).ok
        except requests.RequestException:
            return False

    def ensure_server(self):
        if self.alive():
            return
        subprocess.Popen(
            [self.cfg["ollama_exe"], "serve"],
            env=dict(os.environ, **SERVER_ENV),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        for _ in range(120):
            if self.alive():
                return
            time.sleep(0.5)
        raise RuntimeError("Ollama did not start")

    def warm(self, model):
        r = self.s.post(self.url + "/api/generate", json={
            "model": model, "prompt": "", "keep_alive": -1, "options": self._opts()},
            timeout=900)
        r.raise_for_status()

    def chat(self, messages, tools=None, on_token=None, cancel=None, think=False):
        """Stream one reply. Returns (text, tool_calls). think=True is slower but smarter
        (the hidden reasoning is not part of the returned text)."""
        body = {"model": self.cfg["chat_model"], "messages": messages, "stream": True,
                "think": bool(think), "keep_alive": -1, "options": self._chat_opts()}
        if tools:
            body["tools"] = tools
        text, calls = [], []
        with self.s.post(self.url + "/api/chat", json=body, stream=True, timeout=(5, 600)) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                if cancel is not None and cancel.is_set():
                    break
                if not line:
                    continue
                d = json.loads(line)
                if "error" in d:
                    raise RuntimeError(d["error"])
                m = d.get("message") or {}
                t = m.get("content")
                if t:
                    text.append(t)
                    if on_token:
                        on_token(t)
                calls.extend(m.get("tool_calls") or [])
                if d.get("done"):
                    self.last_stats = {k: d.get(k) for k in ("prompt_eval_count", "prompt_eval_duration",
                                                             "eval_count", "eval_duration", "load_duration")}
                    break
        return "".join(text), calls

    def vision(self, prompt, image_b64):
        r = self.s.post(self.url + "/api/generate", json={
            "model": self.cfg["vision_model"], "prompt": prompt, "images": [image_b64],
            "stream": False, "keep_alive": self.vision_keep_alive(), "options": self._opts()}, timeout=300)
        r.raise_for_status()
        return r.json().get("response", "").strip()
