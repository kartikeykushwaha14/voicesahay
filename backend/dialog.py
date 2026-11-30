"""The conversation brain. The SERVER owns the dialogue state; the browser only talks and listens.

Every user turn does this:
    LLM available?  -> the LLM reads the form + state + chat history and answers with a JSON "plan":
                         {"reply": "...", "propose": [...], "confirm": [...], "reject": [...], "submit": false}
    otherwise (or if the LLM fails) -> simple rules drive the same state, so the demo never breaks.
We never trust the LLM blindly: every proposed value is validated here before it can reach the form.
"""
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import demo, errors, fields, llm, normalize
from .data import LANG_NAMES

log = logging.getLogger("voicesahay.dialog")
ROOT = Path(__file__).resolve().parent.parent
PHRASES = json.loads((Path(__file__).parent / "phrases.json").read_text(encoding="utf-8"))
SESSIONS = {}
SESSION_TTL = 2 * 3600


@dataclass
class Session:
    id: str
    lang: str
    fields: list
    plan: dict                                   # field name -> {question, label}
    values: dict = field(default_factory=dict)   # CONFIRMED answers
    pending: dict = field(default_factory=dict)  # heard, waiting for the user's "yes"
    spoken: dict = field(default_factory=dict)   # how to read a value aloud
    history: list = field(default_factory=list)  # [(speaker, text)]
    awaiting: str = ""                           # rules mode: "pick" = which answer to change?
    summary_read: bool = False                   # was the final summary read out?
    ref: str = ""                                # set once submitted
    created: float = field(default_factory=time.time)

    @property
    def P(self):
        return PHRASES.get(self.lang, PHRASES["en"])


# ---------------------------------------------------------------- helpers
def _missing(s):
    return [f for f in s.fields if f["name"] not in s.values and f["name"] not in s.pending]


def _by_name(s, name):
    return next((f for f in s.fields if f["name"] == name), None)


def _say_value(s, name):
    value = s.pending.get(name) or s.values.get(name, "")
    f = _by_name(s, name)
    if f and f["type"] == "tel":
        return " ".join(value)
    return s.spoken.get(name) or value


def _question(s, f):
    return s.plan[f["name"]]["question"]


def _confirm_sentence(s):
    items = [(s.plan[n]["label"], _say_value(s, n)) for n in s.pending]
    prefix = [f"{a}: {b}." for a, b in items[:-1]]
    return " ".join(prefix + [s.P["confirm"].format(label=items[-1][0], value=items[-1][1])])


def _summary(s):
    lines = [f"{s.plan[f['name']]['label']}: {_say_value(s, f['name'])}." for f in s.fields]
    return " ".join([s.P["review"]] + lines + [s.P["reviewQ"]])


def _speakable(text):
    """Make LLM text safe for TTS: no markdown, phone numbers digit by digit."""
    text = re.sub(r"[*_`#>]+", " ", text or "")
    text = re.sub(r"\b\d{10}\b", lambda m: " ".join(m.group(0)), text)
    return re.sub(r"\s+", " ", text).strip()


def _as_list(x):
    return x if isinstance(x, list) else []


def _gc():
    now = time.time()
    for sid in [k for k, v in SESSIONS.items() if now - v.created > SESSION_TTL]:
        SESSIONS.pop(sid, None)


# ---------------------------------------------------------------- public API
def new_session(fields, lang):
    _gc()
    lang = lang if lang in PHRASES else "en"
    s = Session(id=uuid.uuid4().hex, lang=lang, fields=fields, plan=demo.plan(fields, lang))
    SESSIONS[s.id] = s
    todo = _missing(s)
    reply = s.P["greet"] + (" " + _question(s, todo[0]) if todo else "")
    s.history.append(("Sahay", reply))
    return s, reply


def snapshot(s):
    out = {}
    for f in s.fields:
        n = f["name"]
        if n in s.pending:
            out[n] = {"value": s.pending[n], "state": "pending"}
        elif n in s.values:
            out[n] = {"value": s.values[n], "state": "filled"}
        else:
            out[n] = {"value": "", "state": "empty"}
    focus = next(iter(s.pending), None) or (_missing(s)[0]["name"] if _missing(s) else None)
    return {"fields": out, "focus": focus, "done": len(s.values), "total": len(s.fields)}


async def turn(s, text="", event=""):
    """One conversation turn. Returns what the browser needs: the reply to speak + the form state."""
    source = "rules"
    if event == "silence" or not text.strip():
        reply = s.P["didnt"]
    elif s.ref:
        reply = _speakable(s.P["submitted"].format(ref=" ".join(s.ref)))
    else:
        s.history.append(("User", text))
        reply = None
        if llm.configured():
            try:
                reply, source = await _llm_turn(s, text)
            except Exception as e:  # noqa: BLE001
                log.warning("LLM turn failed, falling back to rules: %s", e)
        if reply is None:
            reply, source = _rules_turn(s, text), "rules"
    s.history.append(("Sahay", reply))
    return {"reply": reply, "state": snapshot(s), "submitted": s.ref or None, "source": source}


# ---------------------------------------------------------------- submit
def _submit(s):
    s.ref = "VS-" + uuid.uuid4().hex[:6].upper()
    out = ROOT / "data"
    out.mkdir(exist_ok=True)
    with open(out / "submissions.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ref": s.ref, "language": s.lang, **s.values}, ensure_ascii=False) + "\n")
    return s.P["submitted"].format(ref=" ".join(s.ref))


# ---------------------------------------------------------------- LLM mode
def _system_prompt(lang):
    return f"""You are "Sahay" (सहाय), a warm, patient voice assistant who helps a person in India fill an online government form by TALKING with them. You are a helpful human-like guide, not a form.

HOW YOU TALK
- Always reply in {LANG_NAMES.get(lang, "English")}. The user may mix languages (Hinglish, Marathi+English...) - understand it, but reply in {LANG_NAMES.get(lang, "English")}.
- Your reply is spoken aloud: 1-2 short, simple sentences, polite and warm. No lists, no markdown, no emojis. Write a mobile number digit by digit with spaces.
- Ask ONE thing at a time, unless the user already gave several answers - then accept them all.
- Briefly acknowledge what the user said, but vary your wording; never repeat the same filler.
- If the user asks what a field means or why it is needed, explain in one sentence, then return to the form.
- If the speech looks like noise or is unrelated, politely ask them to repeat. Never guess.

HOW YOU FILL THE FORM
- NEVER invent values. Use only what the user said.
- When you hear a value, add it to "propose" and read it back in "reply" asking if it is correct (one short sentence; group several fields into one check).
- If the user says yes / correct / ok to the PENDING values -> put those field names in "confirm".
- If the user says no -> put the field in "reject" (or "propose" the corrected value if they gave it) and ask again.
- The user may change ANY earlier answer at any time ("change my age to 60") -> "propose" the new value.
- SPOKEN NUMBERS in ANY language must become digits: अठारह / aatharaha / பதினெட்டு = 18, दस / das = 10, "double nine" = 99. Phone numbers, PIN codes and ID numbers are often said digit by digit or in pairs ("nabbe ninyanbe" = 9099): join them in order. Always propose EXACTLY the digits you heard, even if the count looks wrong - the server checks the length and tells the user what is missing.
- Value formats: select/radio -> exactly one of the option values. Names, districts, addresses -> English letters (transliterate). Mobile -> 10 digits. Age -> a number. Complaint description -> the user's own words, cleaned up, in their language.
- When ALL fields are confirmed and nothing is pending: read a very short summary and ask whether to submit. Set "submit": true ONLY when the user clearly agrees AFTER that summary (SUMMARY_ALREADY_READ is true).

OUTPUT: ONLY one JSON object:
{{"reply": "what you say", "propose": [{{"field": "name", "value": "...", "spoken": "value as said aloud in {LANG_NAMES.get(lang, 'English')}"}}], "confirm": ["field"], "reject": ["field"], "submit": false}}"""


def _brief(f):
    b = {k: f.get(k) for k in ("name", "label", "type", "required", "pattern", "min", "max", "minlength")}
    if f.get("options"):
        b["options"] = [{"value": o["value"], "aliases": o.get("aliases", [])[:6]} for o in f["options"]]
    return {k: v for k, v in b.items() if v not in (None, "")}


async def _llm_turn(s, text):
    norm = normalize.for_llm(text)
    chat = "\n".join(f"{who}: {t}" for who, t in s.history[-10:-1])
    user = f"""FORM FIELDS (in order): {json.dumps([_brief(f) for f in s.fields], ensure_ascii=False)}
CONFIRMED: {json.dumps(s.values, ensure_ascii=False)}
PENDING (heard, waiting for the user's yes/no): {json.dumps(s.pending, ensure_ascii=False)}
STILL MISSING: {json.dumps([f["name"] for f in _missing(s)])}
SUMMARY_ALREADY_READ: {str(s.summary_read).lower()}

CONVERSATION SO FAR:
{chat}

USER JUST SAID (raw speech-to-text, may have mistakes): "{text}"
SAME WORDS with spoken numbers already converted to digits by the server: "{norm}" """
    out, provider = await llm.chat_json(_system_prompt(s.lang), user)

    was_summary = s.summary_read
    for n in _as_list(out.get("reject")):
        s.pending.pop(n, None)
    for n in _as_list(out.get("confirm")):
        if n in s.pending:
            s.values[n] = s.pending.pop(n)
    invalid = proposed = False
    problems = []
    for p in _as_list(out.get("propose")):
        f = _by_name(s, p.get("field")) if isinstance(p, dict) else None
        if not f:
            continue
        v, err = fields.check(f, p.get("value"))             # server-side check of every value
        if v is None:
            invalid = True
            problems.append(err)
            continue
        s.values.pop(f["name"], None)
        s.pending[f["name"]] = v
        s.spoken[f["name"]] = str(p.get("spoken") or v)
        proposed = True

    all_done = not _missing(s) and not s.pending
    if proposed:
        s.summary_read = False
    reply = _speakable(out.get("reply"))
    if out.get("submit") is True:
        if all_done and was_summary and not proposed:       # the ONLY way a form gets submitted
            return _speakable(_submit(s)), provider
        reply = _rules_prompt(s)                            # LLM jumped the gun: continue normally
    elif invalid and not proposed:
        reply = errors.message(s.lang, problems[0], s.P)    # e.g. "you said only 4 digits, I need 10"
    elif not reply:
        reply = _rules_prompt(s)
    s.summary_read = all_done
    return reply, provider


# ---------------------------------------------------------------- rules mode (no LLM)
def _rules_prompt(s):
    """What to say next, based only on the current state."""
    if s.pending:
        return _confirm_sentence(s)
    todo = _missing(s)
    if todo:
        return _question(s, todo[0])
    s.summary_read = True
    return _summary(s)


def _rules_turn(s, text):
    P = s.P
    if s.pending:                                           # waiting for yes / no
        yn = demo.yes_no(text)
        if yn == "yes":
            s.values.update(s.pending)
            s.pending.clear()
            return _rules_prompt(s)
        if yn == "no":
            s.pending.clear()
            return P["no"] + " " + _rules_prompt(s)
        return _confirm_sentence(s)

    todo = _missing(s)
    if todo:                                                # the answer to the current question
        f = todo[0]
        r = demo.extract(f, text)
        if r.get("status") != "ok":
            return P["invalid"] + " " + _question(s, f)
        v, err = fields.check(f, r.get("value"))
        if v is None:
            return errors.message(s.lang, err, P)
        s.pending[f["name"]] = v
        s.spoken[f["name"]] = r.get("spoken") or v
        return _confirm_sentence(s)

    if s.awaiting == "pick":                                # which answer to change?
        labels = [{"name": f["name"], "label": f["label"], "local_label": s.plan[f["name"]]["label"]} for f in s.fields]
        name = demo.pick_field(labels, text)
        if name:
            s.awaiting = ""
            s.values.pop(name, None)
            return _question(s, _by_name(s, name))
        return P["whichChange"]

    yn = demo.yes_no(text)                                  # everything confirmed: submit?
    if yn == "yes" and s.summary_read:
        return _submit(s)
    if yn == "no":
        s.awaiting = "pick"
        s.summary_read = False
        return P["whichChange"]
    return _summary(s)
