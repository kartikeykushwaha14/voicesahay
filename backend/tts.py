"""TTS with OmniVoice, running INSIDE this process.

* The model is loaded ONCE, in a background thread when the server starts. The web page is
  available immediately; until the model is ready the browser's own voice is used.
* One consistent voice per language: we create a "voice prompt" once (from voices/<lang>.wav if you
  provide one, otherwise by inventing a voice from a fixed random seed) and reuse it for every sentence.
* Finished audio is cached, so repeated phrases (greetings, questions) are instant.
"""
import asyncio
import hashlib
import io
import json
import logging
import os
import re
import threading
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np

log = logging.getLogger("voicesahay.tts")
ROOT = Path(__file__).resolve().parent.parent
PHRASES = json.loads((Path(__file__).parent / "phrases.json").read_text(encoding="utf-8"))


class NotReady(Exception):
    pass


class OmniVoiceEngine:
    def __init__(self):
        self.status = "disabled"      # disabled | loading | ready | error
        self.detail = ""
        self.model = None
        self.device = ""
        self.prompts = {}             # language -> voice prompt
        self.cache = OrderedDict()    # (language, text) hash -> wav bytes
        self.inflight = {}            # same key -> running task (avoids doing the same work twice)
        self.lock = threading.Lock()  # one generation at a time on the GPU
        self.voice_dir = Path(os.getenv("VOICE_DIR", ROOT / "data" / "voices"))
        self.steps = int(os.getenv("OMNIVOICE_STEPS", "16"))    # 16 = fast, 32 = best quality
        self.speed = float(os.getenv("OMNIVOICE_SPEED", "0.95"))
        self.seed = int(os.getenv("TTS_SEED", "7"))

    # ---------- start-up ----------
    def start(self):
        mode = os.getenv("TTS_PROVIDER", "auto").lower()
        if mode in ("browser", "off"):
            self.detail = "TTS_PROVIDER=browser"
            return
        try:
            import omnivoice  # noqa: F401
        except ImportError:
            self.detail = "omnivoice package not installed (pip install omnivoice) - using browser voice"
            self.status = "error" if mode == "omnivoice" else "disabled"
            return
        self.status = "loading"
        threading.Thread(target=self._load, daemon=True, name="omnivoice-loader").start()

    def _load(self):
        try:
            import torch
            from omnivoice import OmniVoice

            self.device = self._pick_device(torch)
            if not self.device:                     # GPU only: CPU is far too slow for a live conversation
                cuda_build = getattr(getattr(torch, "version", None), "cuda", None)
                hint = "" if cuda_build else (" Your PyTorch is a CPU-only build - install the CUDA one first: pip install "
                                              "torch==2.8.0+cu128 torchaudio==2.8.0+cu128 --extra-index-url https://download.pytorch.org/whl/cu128")
                self.status = "disabled"
                self.detail = "No GPU found - OmniVoice runs on GPU only, so the browser voice is used instead." + hint
                log.warning(self.detail)
                return
            dtype = torch.float16 if self.device.startswith("cuda") else torch.float32
            name = os.getenv("OMNIVOICE_MODEL", "k2-fsa/OmniVoice")
            log.info("Loading OmniVoice %s on %s ...", name, self.device)
            self.model = OmniVoice.from_pretrained(name, device_map=self.device, dtype=dtype)
            self._synth_blocking("Hello.", "en")          # warm-up so the first real sentence is fast
            self.status, self.detail = "ready", f"OmniVoice on {self.device}"
            log.info("OmniVoice ready (%s)", self.device)
        except Exception as e:  # noqa: BLE001
            self.status, self.detail = "error", f"{type(e).__name__}: {e}"
            log.exception("OmniVoice failed to load")

    @staticmethod
    def _pick_device(torch):
        forced = os.getenv("OMNIVOICE_DEVICE")                  # e.g. cuda:1
        if forced:
            return forced
        if torch.cuda.is_available():
            return "cuda:0"
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            return "xpu"
        mps = getattr(torch.backends, "mps", None)
        if mps and mps.is_available():
            return "mps"
        if os.getenv("OMNIVOICE_ALLOW_CPU", "").lower() in ("1", "true", "yes"):
            return "cpu"
        return None

    # ---------- voices ----------
    def _prompt_for(self, lang):
        """One fixed voice per language, created the first time that language is needed."""
        if lang in self.prompts:
            return self.prompts[lang]
        import torch
        from omnivoice import VoiceClonePrompt

        self.voice_dir.mkdir(parents=True, exist_ok=True)
        wav, txt, saved = (self.voice_dir / f"{lang}.wav", self.voice_dir / f"{lang}.txt", self.voice_dir / f"{lang}.pt")
        if wav.exists():            # your own reference voice (3-10 s). Best quality & pronunciation.
            ref_text = txt.read_text(encoding="utf-8").strip() if txt.exists() else None
            prompt = self.model.create_voice_clone_prompt(ref_audio=str(wav), ref_text=ref_text)
        elif saved.exists():        # voice we invented earlier
            prompt = VoiceClonePrompt.load(str(saved))
        else:                       # invent a voice once from a fixed seed, then reuse it forever
            seed_text = PHRASES.get(lang, PHRASES["en"])["greet"]
            torch.manual_seed(self.seed)
            audio = self._generate(seed_text, lang, None)
            seed_wav = self.voice_dir / f"{lang}.seed.wav"
            seed_wav.write_bytes(_to_wav(audio))
            prompt = self.model.create_voice_clone_prompt(ref_audio=str(seed_wav), ref_text=seed_text)
            try:
                prompt.save(str(saved))
            except Exception:  # noqa: BLE001
                log.warning("could not save voice prompt (not fatal)")
        self.prompts[lang] = prompt
        return prompt

    def _generate(self, text, lang, prompt):
        kwargs = {"text": text, "num_step": self.steps, "speed": self.speed}
        if prompt is not None:
            kwargs["voice_clone_prompt"] = prompt
        try:
            return self.model.generate(language=lang, **kwargs)
        except Exception:                    # language id not accepted -> let the model auto-detect
            return self.model.generate(**kwargs)

    def _synth_blocking(self, text, lang):
        with self.lock:
            prompt = None if text == "Hello." and lang == "en" and not self.prompts else self._prompt_for(lang)
            return _to_wav(self._generate(text, lang, prompt))

    # ---------- public API ----------
    async def synthesize(self, text, lang):
        if self.status != "ready":
            raise NotReady(self.status)
        text = clean_for_tts(text)
        if not text:
            raise ValueError("nothing to speak")
        key = hashlib.sha1(f"{lang}|{text}".encode("utf-8")).hexdigest()
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        task = self.inflight.get(key)
        if task is None:
            task = asyncio.create_task(asyncio.to_thread(self._synth_blocking, text, lang))
            self.inflight[key] = task
            task.add_done_callback(lambda _t: self.inflight.pop(key, None))
        wav = await task
        self.cache[key] = wav
        while len(self.cache) > 300:
            self.cache.popitem(last=False)
        return wav

    async def warm(self, lang, texts):
        """Pre-generate the first sentences of a session so the user hears them with no delay."""
        for t in texts:
            try:
                await self.synthesize(t, lang)
            except Exception:  # noqa: BLE001
                return

    def info(self):
        return {"status": self.status, "detail": self.detail, "device": self.device}


def clean_for_tts(text):
    text = re.sub(r"[*_`#>]+", " ", text or "")
    text = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF]", "", text)     # emojis
    return re.sub(r"\s+", " ", text).strip()


def _to_wav(audio):
    """OmniVoice returns a list of 24 kHz arrays/tensors -> one 16-bit mono WAV."""
    parts = []
    for a in (audio if isinstance(audio, (list, tuple)) else [audio]):
        if hasattr(a, "detach"):
            a = a.detach().cpu().float().numpy()
        parts.append(np.asarray(a, dtype=np.float32).reshape(-1))
    pcm = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


engine = OmniVoiceEngine()
