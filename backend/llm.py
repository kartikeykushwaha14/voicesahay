"""The 'brain' connection. Every provider speaks the same OpenAI-style API, so they are interchangeable.
We try them in order and automatically fail over (e.g. when a free tier hits its rate limit).

Get a free key:  Gemini -> https://aistudio.google.com/apikey    Groq -> https://console.groq.com/keys
"""
import json
import logging
import os
import re
import time

import httpx

log = logging.getLogger("voicesahay.llm")

# name, key env var, base url, model env var, default model
CATALOG = {
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_MODEL", "gemini-flash-latest"),
    "groq": ("GROQ_API_KEY", "https://api.groq.com/openai/v1", "GROQ_MODEL", "llama-3.3-70b-versatile"),
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1", "OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
}
_down_until = {}     # provider name -> time when we may try it again
_status = {}         # provider name -> result of the start-up check (see verify)
_model_override = {} # provider name -> model picked automatically when the default name does not exist
_client = lambda **kw: httpx.AsyncClient(**kw)    # noqa: E731  (tests replace this)


def providers():
    """Configured providers, in priority order."""
    order = [p.strip() for p in os.getenv("LLM_PRIORITY", "gemini,groq,openrouter,ollama").split(",") if p.strip()]
    out = []
    for name in order:
        if name == "ollama" and os.getenv("OLLAMA_URL"):
            out.append({"name": "ollama", "base": os.environ["OLLAMA_URL"].rstrip("/") + "/v1", "key": "ollama",
                        "model": os.getenv("OLLAMA_MODEL", "qwen2.5:7b")})
        elif name in CATALOG and os.getenv(CATALOG[name][0]):
            key_env, base, model_env, default = CATALOG[name]
            out.append({"name": name, "base": base, "key": os.environ[key_env],
                        "model": os.getenv(model_env) or _model_override.get(name) or default})
    return out


def configured():
    return bool(providers())


def info():
    return [{"name": p["name"], "model": p["model"], **_status.get(p["name"], {"state": "unchecked", "detail": ""})} for p in providers()]


async def chat_json(system, user, max_tokens=500):
    """Ask the first healthy provider. Returns (json_dict, provider_name). Raises if all fail."""
    last = None
    for p in providers():
        if _down_until.get(p["name"], 0) > time.time():
            continue
        try:
            return await _call(p, system, user, max_tokens), p["name"]
        except Exception as e:  # noqa: BLE001
            last = e
            _down_until[p["name"]] = time.time() + 45          # skip this provider for a bit
            log.warning("LLM %s failed (%s) - trying next provider", p["name"], e)
    raise RuntimeError(f"no LLM available: {last}")


async def _call(p, system, user, max_tokens):
    body = {"model": p["model"], "temperature": 0.3, "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    extras = {"response_format": {"type": "json_object"}}
    if p["name"] == "gemini":
        extras["reasoning_effort"] = "low"          # faster replies for a live conversation
    headers = {"Authorization": "Bearer " + p["key"]}
    async with _client(timeout=25) as client:
        r = await client.post(p["base"] + "/chat/completions", headers=headers, json={**body, **extras})
        if r.status_code == 400:                    # some models reject the extras -> retry plain
            r = await client.post(p["base"] + "/chat/completions", headers=headers, json=body)
    r.raise_for_status()
    text = r.json()["choices"][0]["message"]["content"]
    return json.loads(re.search(r"\{.*\}", text, re.S).group(0))


# ------------------------------------------------------------------ is the key / model really working?
def _explain(e):
    if isinstance(e, httpx.HTTPStatusError):
        code, body = e.response.status_code, e.response.text[:160].replace("\n", " ")
        hint = {400: "key rejected or bad request", 401: "key rejected", 403: "key rejected / not allowed",
                404: "model not found - set the *_MODEL variable", 429: "rate limit / free quota reached"}.get(code, "error")
        return f"HTTP {code} ({hint}): {body}"
    return f"{type(e).__name__}: {e}"


def _pick_model(name, ids):
    """When the default model name does not exist, choose a sensible one from the provider's own list."""
    if name == "gemini":
        bad = ("lite", "image", "tts", "live", "audio", "embed", "preview", "exp", "thinking", "8b", "vision", "robotics", "computer")
        flash = [i for i in ids if "flash" in i and not any(b in i for b in bad)]
        latest = [i for i in flash if i.endswith("latest")]
        return (latest or sorted(flash, key=lambda x: [int(n) for n in re.findall(r"\d+", x)] or [0]))[-1:][0] if flash else None
    if name == "groq":
        pool = [i for i in ids if "llama" in i and ("versatile" in i or "70b" in i)]
        return pool[0] if pool else None
    return None


async def verify():
    """Run once at start-up: is each key accepted, does the model exist? (Never raises.)"""
    for p in providers():
        st = {"state": "ok", "detail": ""}
        if p["name"] == "openrouter":
            _status[p["name"]] = {"state": "unchecked", "detail": "checked on first use"}
            continue
        try:
            async with _client(timeout=10) as client:
                r = await client.get(p["base"] + "/models", headers={"Authorization": "Bearer " + p["key"]})
            if r.status_code in (400, 401, 403):
                st = {"state": "key_rejected", "detail": f"HTTP {r.status_code}: the API key was not accepted"}
            elif r.status_code >= 400:
                st = {"state": "error", "detail": f"HTTP {r.status_code}"}
            else:
                ids = [str(m.get("id", "")).removeprefix("models/") for m in r.json().get("data", [])]
                if ids and p["model"] not in ids:
                    env_set = bool(os.getenv(CATALOG[p["name"]][2])) if p["name"] in CATALOG else True
                    alt = None if env_set else _pick_model(p["name"], ids)
                    if alt:
                        _model_override[p["name"]] = alt
                        st = {"state": "ok", "detail": f"default model not found, using {alt}"}
                    else:
                        st = {"state": "model_missing", "detail": f"{p['model']} not found - set the model variable"}
        except Exception as e:  # noqa: BLE001
            st = {"state": "unreachable", "detail": _explain(e)}
        _status[p["name"]] = st
        if st["state"] != "ok" or st["detail"]:
            log.warning("LLM %s: %s %s", p["name"], st["state"], st["detail"])
        else:
            log.info("LLM %s ready (%s)", p["name"], p["model"])


async def test():
    """A real (tiny) request to every configured provider - used by GET /api/llm/test."""
    out = []
    for p in providers():
        t0 = time.time()
        try:
            await _call(p, "Reply with JSON only.", 'Return {"ok": true}', 40)
            out.append({"name": p["name"], "model": p["model"], "ok": True, "ms": int((time.time() - t0) * 1000)})
        except Exception as e:  # noqa: BLE001
            out.append({"name": p["name"], "model": p["model"], "ok": False, "error": _explain(e)})
    return out
