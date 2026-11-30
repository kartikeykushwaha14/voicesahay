"""ASR (speech -> text) with Wispr Flow. Docs: https://api-docs.wisprflow.ai/rest_api_transcribe.md"""
import os

import httpx

WISPR_URL = "https://platform-api.wisprflow.ai/api/v1/dash/api"


def configured():
    return bool(os.getenv("WISPR_API_KEY"))


async def transcribe(audio_b64, language):
    """audio_b64 = base64 of a 16 kHz WAV file. Returns the text."""
    # Allow the chosen language + English, so Hinglish-style mixing still works.
    languages = ["en"] if language == "en" else [language, "en"]
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            WISPR_URL,
            headers={"Authorization": "Bearer " + os.environ["WISPR_API_KEY"]},
            json={"audio": audio_b64, "language": languages, "context": {"app": {"type": "other"}}},
        )
    r.raise_for_status()
    return r.json().get("text", "")
