"""Demo mode: simple rules that work with NO API keys (and the rule-based fallback when the LLM is down).
Understanding spoken numbers, e-mails, dates and choices lives in normalize.py / fields.py."""
import re

from . import fields, normalize
from .data import NO_WORDS, QUESTIONS, YES_WORDS


def digits(text):
    return normalize.ascii_digits(text)


def plan(flds, lang):
    """Questions for each field. Known fields use hand-written translations."""
    out = {}
    for f in flds:
        known = QUESTIONS.get(f["name"], {})
        if lang in known:
            q, label = known[lang]
            out[f["name"]] = {"question": q, "label": label}
        else:
            out[f["name"]] = {"question": f"Please tell me: {f['label']}", "label": f["label"]}
    return out


def yes_no(text):
    words = {w.strip(".,!?।॥\"'") for w in text.lower().split()}
    if words & NO_WORDS:      # "theek nahi" contains both -> "no" wins
        return "no"
    if words & YES_WORDS:
        return "yes"
    return "unclear"


_INTRO = re.compile(
    r"^(my name is|i am|this is|mera naam|mera nam|mera name|मेरा नाम|मेरे नाम|माझं नाव|माझे नाव|"
    r"mera address|my address is|मेरा पता|मेरा)\s+", re.I)
_OUTRO = re.compile(r"\s+(hai|है|आहे|है।)$", re.I)


def _has(name, low):
    """English names must start a word (so 'male' does not match 'female')."""
    if not name:
        return False
    name = name.lower()
    if name.isascii():
        return re.search(r"(?<![a-z])" + re.escape(name), low) is not None
    return name in low


def extract(field, text):
    """Pull a value for ONE field out of what the user said. The LLM does this better; this keeps the demo working."""
    t = digits(text).strip()
    if not t:
        return {"status": "unclear"}
    kind = fields.kind_of(field)
    if kind == "choice":
        low = t.lower()
        for o in field["options"]:
            if any(_has(n, low) for n in [o["value"], o["label"], *o.get("aliases", [])]):
                return {"status": "ok", "value": o["value"], "spoken": o["label"]}
        for word in re.findall(r"[A-Za-z]{4,}", t):             # ASR slips: "Maharastra", "Gujrat"
            opt = fields.match_option(field, word)
            if opt:
                return {"status": "ok", "value": opt, "spoken": opt}
        return {"status": "unclear"}
    if kind in ("phone", "pincode", "aadhaar"):
        return {"status": "ok", "value": normalize.convert_numbers(t, fuzzy=True, conservative=False, digits=True)}
    if kind in ("age", "number"):
        return {"status": "ok", "value": normalize.convert_numbers(t, fuzzy=True, conservative=False)}
    if kind == "email":
        return {"status": "ok", "value": normalize.spoken_email(t)}
    if kind == "date":
        return {"status": "ok", "value": normalize.convert_numbers(t, conservative=False)}
    if kind == "longtext":
        return {"status": "ok", "value": t}
    t = _OUTRO.sub("", _INTRO.sub("", t)).strip()
    if kind == "address":
        t = normalize.convert_numbers(t, conservative=True)     # "flat number baarah" -> "flat number 12"
    return {"status": "ok", "value": t}


def validate(field, value):
    """Cleaned value, or None if it is not valid for this field."""
    return fields.check(field, value)[0]


def pick_field(flds, text):
    """Which field does the user want to change? (name match only)"""
    low = text.lower()
    for f in flds:
        words = [w for w in re.split(r"\W+", f["label"].lower()) if len(w) > 2]
        if f.get("local_label") and f["local_label"].lower() in low:
            return f["name"]
        if any(w in low for w in words):
            return f["name"]
    return None
