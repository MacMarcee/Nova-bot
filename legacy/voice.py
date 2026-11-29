"""Speech in (faster-whisper on the GPU) and speech out (Piper, sentence by
sentence so it starts talking while the answer is still being written)."""
import glob
import os
import queue
import re
import sys
import threading

import numpy as np

RATE = 16000
HU_CHARS = re.compile(r"[őűáéíóöüú]", re.I)


def _add_cuda_dlls():
    """pip's nvidia-* packages keep their DLLs in site-packages/nvidia/*/bin."""
    for base in sys.path:
        for d in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def clean_for_speech(text):
    text = re.sub(r"```.*?```", " (code shown on screen) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_#>|]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


class SentenceSplitter:
    """Feed streamed tokens, get back finished sentences."""

    END = re.compile(r"[.!?;:]+\s+|\n+")
    MIN = 20  # don't speak tiny fragments like "1." on their own

    def __init__(self):
        self.buf = ""

    def feed(self, token):
        self.buf += token
        out = []
        while True:
            cut = None
            for m in self.END.finditer(self.buf):
                if m.end() >= self.MIN and self.buf[:m.end()].count("```") % 2 == 0:
                    cut = m.end()
                    break
            if cut is None:
                break
            out.append(self.buf[:cut])
            self.buf = self.buf[cut:]
        return [s for s in out if s.strip()]

    def flush(self):
        rest, self.buf = self.buf, ""
        return [rest] if rest.strip() else []


SAMPLES = {"en": "Hi! This is how I sound. Do you like this voice?",
           "hu": "Szia! Így hangzom. Tetszik ez a hang?"}


class Voice:
    def __init__(self, cfg, log, settings):
        self.cfg, self.log, self.settings = cfg, log, settings
        self.piper_dir = os.path.join(cfg["models_dir"], "piper")
        self.stt = None
        self.tts = {}
        self._cache = {}  # voice id -> loaded PiperVoice
        self.ready = False
        self._rec, self._chunks = None, []
        self._q = queue.Queue()
        self._gen = 0  # bumping it cancels queued speech
        self.on_speaking = None  # callback(bool) so the UI can show Nova talking
        threading.Thread(target=self._speaker, daemon=True).start()

    # ----- voice choice -----
    def voices(self):
        out = {"en": [], "hu": []}
        for f in sorted(glob.glob(os.path.join(self.piper_dir, "*.onnx"))):
            vid = os.path.basename(f)[:-5]
            lang = vid[:2]
            if lang in out:
                out[lang].append(vid)
        return out

    def _load_voice(self, vid):
        from piper import PiperVoice
        if vid not in self._cache:
            self._cache[vid] = PiperVoice.load(os.path.join(self.piper_dir, vid + ".onnx"))
        return self._cache[vid]

    def current(self, lang):
        return self.settings.get(f"voice_{lang}")

    def set_voice(self, lang, vid):
        if vid not in self.voices().get(lang, []):
            raise ValueError(f"unknown voice {vid}")
        self.tts[lang] = self._load_voice(vid)
        self.settings.set(f"voice_{lang}", vid)

    def set_speed(self, speed):
        self.settings.set("voice_speed", max(0.5, min(2.0, float(speed))))

    def _syn_config(self):
        from piper import SynthesisConfig
        return SynthesisConfig(length_scale=1.0 / float(self.settings.get("voice_speed", 1.0)))

    def test(self, lang, vid=None):
        self.stop_speaking()
        self._q.put((self._gen, SAMPLES.get(lang, SAMPLES["en"]), lang, vid))

    def load(self):
        _add_cuda_dlls()
        from faster_whisper import WhisperModel
        d = self.cfg["models_dir"]
        kw = dict(device="cuda", compute_type="int8_float16",  # ~half the VRAM of float16, same accuracy
                  download_root=os.path.join(d, "whisper"))
        try:  # offline and faster when already downloaded
            self.stt = WhisperModel(self.cfg["whisper_model"], local_files_only=True, **kw)
        except Exception:  # noqa: BLE001 - first run: download it
            self.stt = WhisperModel(self.cfg["whisper_model"], **kw)
        for lang in ("en", "hu"):
            vid = self.current(lang)
            if os.path.exists(os.path.join(self.piper_dir, f"{vid}.onnx")):
                self.tts[lang] = self._load_voice(vid)
        self.ready = True

    # ----- microphone -----
    def start_recording(self):
        import sounddevice as sd
        self.stop_speaking()
        self._chunks = []
        self._rec = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                   callback=lambda data, *_: self._chunks.append(data.copy()))
        self._rec.start()

    def stop_recording(self):
        """Returns (text, language)."""
        if self._rec is None:
            return "", "en"
        self._rec.stop()
        self._rec.close()
        self._rec = None
        if not self._chunks or not self.stt:
            return "", "en"
        audio = np.concatenate(self._chunks)[:, 0]
        if len(audio) < RATE * 0.3:
            return "", "en"
        segs, info = self.stt.transcribe(audio, beam_size=1, vad_filter=True,
                                         language=None, condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segs).strip()
        lang = info.language if info.language in ("hu", "en") else "en"
        return text, lang

    # ----- speaker -----
    def say(self, text, lang=None):
        text = clean_for_speech(text)
        if text:
            self._q.put((self._gen, text, lang or ("hu" if HU_CHARS.search(text) else "en"), None))

    def stop_speaking(self):
        self._gen += 1
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:  # noqa: BLE001 - nothing playing is fine
            pass

    def _speaker(self):
        import sounddevice as sd
        while True:
            gen, text, lang, vid = self._q.get()
            if gen != self._gen:
                continue
            try:
                voice = self._load_voice(vid) if vid else (self.tts.get(lang) or self.tts.get("en"))
                if not voice:
                    continue
                audio = [c.audio_int16_array for c in voice.synthesize(text, self._syn_config())]
                if gen != self._gen or not audio:
                    continue
                self._signal(True)
                sd.play(np.concatenate(audio), voice.config.sample_rate)
                sd.wait()
            except Exception as e:  # noqa: BLE001
                self.log.warning("tts failed: %s", e)
            if self._q.empty():
                self._signal(False)

    def _signal(self, on):
        if self.on_speaking and getattr(self, "_speaking", None) != on:
            self._speaking = on
            try:
                self.on_speaking(on)
            except Exception:  # noqa: BLE001 - UI signal only
                pass
