# VoiceSahay – Fill forms just by speaking

A voice-first assistant that **talks with** a person in their own language and fills a real on-screen
form for them (Hindi, Marathi, Gujarati, Tamil, Telugu, Bengali, English, Hinglish...). Built for the Scaler x Wispr Flow hackathon.

Open the page -> tap your language -> **Sahay** greets you and asks one thing at a time. You answer by voice
(hands-free, no button presses). Each answer appears on the form in yellow, Sahay reads it back, you say "yes" and it turns green.
At the end Sahay reads the summary, you confirm, and the form is submitted.

## Run it

### Docker - one file, one command
```bash
docker compose up --build                    # LIGHT: demo mode + browser voice. Starts anywhere (judges use this)
docker compose up --build voicesahay-gpu     # FULL: PyTorch(CUDA) + OmniVoice on your NVIDIA GPU
```
Open **http://localhost:3000**. The FULL image installs exactly what OmniVoice asks for: PyTorch `2.8.0+cu128` first, then `pip install omnivoice`.
The model downloads on the first start (kept in a Docker volume). The page waits for it ("Loading the OmniVoice engine…") before Sahay speaks.
Needs: NVIDIA driver, and on Windows Docker Desktop with WSL2. Check the GPU is visible to Docker:
`docker run --rm --gpus all nvidia/cuda:12.8.0-base-ubuntu22.04 nvidia-smi`

### Windows / Linux without Docker
```powershell
python -m venv .venv ; .\.venv\Scripts\Activate.ps1
# 1) PyTorch with CUDA FIRST (a plain `pip install omnivoice` can give you a CPU-only torch):
pip install torch==2.8.0+cu128 torchaudio==2.8.0+cu128 --extra-index-url https://download.pytorch.org/whl/cu128
# 2) everything else (includes omnivoice)
pip install -r requirements.txt
Copy-Item .env.example .env ; notepad .env      # optional: paste your keys
python -m uvicorn backend.main:app --port 3000
```
Use **Chrome**. Demo-only (no voice model): install just the 4 lines at the top of `requirements.txt`.

### No voice in Hindi / Marathi / Gujarati / Tamil / Telugu / Bengali?
Browsers only speak languages whose voice pack is installed (many PCs have none of the Indian ones). That is what OmniVoice solves.
OmniVoice runs **on the GPU only** (a CPU is far too slow for a conversation). If no GPU or a CPU-only PyTorch is found, the app says so
on the start screen and uses the browser voice (or shows text only if the device has no voice for that language).

## The three services

| Job | Used | Without a key |
|-----|------|---------------|
| **Hearing** (speech -> text) | **Wispr Flow** API (`WISPR_API_KEY`) | Chrome speech recognition, then a typing box |
| **Brain** (understands, decides what to ask) | free **Gemini** / **Groq** / OpenRouter / local Ollama, with automatic fail-over | rule-based demo mode |
| **Speaking** (text -> speech) | **OmniVoice** on the GPU, loaded once inside the server | the browser's voice (if the device has that language) |

**Where do keys go?** In a `.env` file next to `docker-compose.yml` (copy `.env.example` to `.env`, fill in, restart). `.env` is git-ignored, so keys are never pushed, and the app starts fine without it ("key not set" notes). Works with and without Docker.

**Free LLM key (2 minutes):** https://aistudio.google.com/apikey (Gemini) or https://console.groq.com/keys (Groq).
Put it in `.env` (`GEMINI_API_KEY=...`). Model names change often; if a provider says "model not found", set `GEMINI_MODEL` / `GROQ_MODEL`.
> Privacy: free-tier APIs may use prompts to improve their models. Use fake data for demos, or run Ollama locally for real citizen data.

## How the conversation works
```
browser                              server (backend/dialog.py)
-------                              --------------------------
reads the form HTML  ---- fields --> new session, opening line
speaks reply (OmniVoice)  <--------  reply + form state
listens (VAD + Wispr)  --- text ---> LLM sees: form, confirmed / pending / missing values, chat history
shows yellow / green fields  <-----  JSON plan: reply, propose[], confirm[], reject[], submit
                                      every proposed value is VALIDATED here (phone, age, options...)
                                      submit only after the summary was read AND the user agreed
```
Why this feels natural: the user can answer several fields in one sentence, correct an earlier answer at any time,
ask "what is this field?", and never has to press anything. If the LLM is down, simple rules take over mid-conversation.

## Understanding how Indians really speak (`backend/normalize.py`, `fields.py`, `errors.py`)
Three layers, so a wrong number never reaches the form:
1. **Normalise** - spoken numbers become digits before anything else: `अठारह` / `aatharaha` / `பதினெட்டு` = 18, `das` = 10,
   `एक सौ पाँच` = 105, `double nine` = 99, `१८` = 18. Phone, PIN and Aadhaar fields join digit *pairs*: `nabbe ninyanbe` = 9099.
   Number words are built in for English, Hindi (native + romanised/Hinglish), Marathi, Gujarati, Bengali (0-99), Tamil and Telugu
   (units, teens, tens and "tens + unit"). Anything else is converted by the LLM, which also gets the server's converted text.
2. **Validate by field type** (phone, PIN, Aadhaar, age, e-mail, date, name, place, choices, ...) and explain the problem in the user's language:
   *"You said only 4 digits, I need 10"* (`आपने सिर्फ़ 4 अंक बोले हैं, जबकि मुझे 10 अंक चाहिए`). Choices accept aliases and spelling slips (`Gujrat` -> Gujarat).
3. **Confirm** - the value is read back (phone digit by digit) and only filled in green after the user says yes.

Free text (the complaint) is never rewritten; ambiguous single words (`ek`, `do`, `teen`, English `do`) are left alone outside numeric fields.
To support another field type, add a branch in `fields.kind_of()` and `fields.check()`.

## Is my LLM key working?
Open **http://localhost:3000/api/llm/test** - it sends a tiny real request to every configured provider and tells you if the key is
rejected, the model name is wrong, or the free quota is used up. At start-up the server also checks the key and, if the default model
name does not exist, picks a real one from the provider's list. The status shows in the badge at the bottom of the assistant panel (✓ / ✗).
With no key nothing is called: that provider is simply skipped and demo mode runs.

## OmniVoice details (`backend/tts.py`)
- Loaded **once** in a background thread at start-up (`OmniVoice.from_pretrained("k2-fsa/OmniVoice")`), warmed up, then reused.
- **One consistent voice per language.** OmniVoice picks a random voice if you give it no reference, so we create a voice prompt once and reuse it.
  Best quality: put a clean 3-10 s clip in `data/voices/hi.wav` and its transcript in `data/voices/hi.txt` (same for `mr`, `gu`, `ta`, `te`, `bn`, `en`).
  Otherwise a voice is invented from `TTS_SEED` (change it for a different voice) and saved to `data/voices/<lang>.pt`.
- Sentences are generated one by one and the next is prefetched while the current one plays. Results are cached, so repeated phrases are instant.
- `OMNIVOICE_STEPS=16` is fast; `32` is best quality. Speed-ups (FlashInfer, CUDA graphs) are described in the OmniVoice README.

## Tests
```bash
python tests/test_backend.py         # rules conversation, LLM conversation (fake LLM), OmniVoice engine (fake model)
```

## Files
```
backend/main.py     API + serves the page, starts OmniVoice loading
backend/dialog.py   the conversation (state, LLM plan, validation, rules fallback)
backend/llm.py      provider chain with fail-over     backend/tts.py  OmniVoice engine    backend/asr.py  Wispr Flow
backend/normalize.py  spoken numbers -> digits      backend/fields.py  field types + validation      backend/errors.py  messages
backend/demo.py     no-key rules          backend/phrases.json  what Sahay says in each language
frontend/           index.html, style.css, js/main.js (page), voice.js (mic + speaker), form.js (reads/fills the form)
```

## Known limits
- Not yet tested against live Wispr Flow / OmniVoice / Gemini keys in this repo's CI - first run with your keys is the real test.
- Demo mode (no LLM) understands English/Hindi-style answers best; connect an LLM for the other languages and Hinglish.
- OmniVoice quality for each Indian language depends on the reference voice; supply your own clips for the best result.
