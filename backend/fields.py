"""What kind of data is a form field, and is a value valid for it?
check() is the ONE gate every value passes (LLM-proposed or rule-extracted) before it can reach the form."""
import datetime
import difflib
import re
import unicodedata

from .normalize import ascii_digits, wkey

MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6,
          "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
          "december": 12, "dec": 12, "जनवरी": 1, "फरवरी": 2, "फ़रवरी": 2, "मार्च": 3, "अप्रैल": 4, "मई": 5, "जून": 6, "जुलाई": 7, "अगस्त": 8,
          "सितंबर": 9, "सितम्बर": 9, "अक्टूबर": 10, "अक्तूबर": 10, "नवंबर": 11, "नवम्बर": 11, "दिसंबर": 12, "दिसम्बर": 12,
          "जानेवारी": 1, "फेब्रुवारी": 2, "एप्रिल": 4, "ऑगस्ट": 8, "सप्टेंबर": 9, "ऑक्टोबर": 10, "नोव्हेंबर": 11, "डिसेंबर": 12}
MONTHS = {wkey(k): v for k, v in MONTHS.items()}
DIGIT_FIELDS = {"phone": 10, "pincode": 6, "aadhaar": 12}


def kind_of(f):
    """phone | pincode | aadhaar | email | date | age | number | choice | name | place | address | longtext | text"""
    t, text = f.get("type", "text"), f"{f.get('name', '')} {f.get('label', '')}".lower()
    if f.get("options"):
        return "choice"
    if t == "tel" or re.search(r"mobile|phone|contact no|whatsapp", text):
        return "phone"
    if re.search(r"pin ?code|postal|zip", text):
        return "pincode"
    if re.search(r"aadh?aa?r|\buid\b", text):
        return "aadhaar"
    if t == "email" or "email" in text or "e-mail" in text:
        return "email"
    if t == "date" or re.search(r"\bdate\b|\bdob\b|birth", text):
        return "date"
    if t == "number":
        return "age" if "age" in text else "number"
    if re.search(r"district|city|state|village|town|taluka|tehsil|place", text):
        return "place"
    if re.search(r"\bname\b", text):
        return "name"
    if re.search(r"address", text):
        return "address"
    return "longtext" if t == "textarea" else "text"


def digits_only(v, kind):
    d = re.sub(r"\D", "", ascii_digits(str(v)))
    if kind == "phone":
        if len(d) == 12 and d.startswith("91"):
            d = d[2:]
        elif len(d) == 13 and d.startswith("091"):
            d = d[3:]
        elif len(d) == 11 and d.startswith("0"):
            d = d[1:]
    return d


def _nk(s):
    return re.sub(r"[\s\-_.&]+", "", wkey(str(s)))


def match_option(f, v):
    """Exact (spelling-insensitive) match first, then a close ASCII match ("Gujrat" -> Gujarat)."""
    names = [(_nk(n), o["value"]) for o in f["options"] for n in [o["value"], o["label"], *o.get("aliases", [])] if n]
    key = _nk(v)
    for k, val in names:
        if k == key:
            return val
    if key.isascii() and len(key) >= 4:
        hit = difflib.get_close_matches(key, [k for k, _ in names if k.isascii()], n=1, cutoff=0.85)
        if hit:
            return next(val for k, val in names if k == hit[0])
    return None


def parse_date(v):
    t = ascii_digits(str(v)).strip().lower()
    cand = None
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        cand = (int(m[1]), int(m[2]), int(m[3]))
    elif m := re.fullmatch(r"(\d{1,2})[/\-. ](\d{1,2})[/\-. ](\d{4})", t):           # Indian order: dd/mm/yyyy
        cand = (int(m[3]), int(m[2]), int(m[1]))
    elif m := re.fullmatch(r"(\d{1,2})\s*(?:st|nd|rd|th)?\s+(\S+?),?\s+(\d{4})", t):
        mo = MONTHS.get(wkey(m[2]))
        cand = (int(m[3]), mo, int(m[1])) if mo else None
    elif m := re.fullmatch(r"(\S+?)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", t):
        mo = MONTHS.get(wkey(m[1]))
        cand = (int(m[3]), mo, int(m[2])) if mo else None
    if not cand or None in cand:
        return None
    try:
        return datetime.date(*cand).isoformat()
    except ValueError:
        return None


def check(f, value):
    """Returns (clean_value, None) or (None, {"code": ..., ...}). Codes map to messages in errors.py."""
    kind, v = kind_of(f), str(value if value is not None else "").strip()
    if not v:
        return None, {"code": "not_number" if kind in ("phone", "pincode", "aadhaar", "age", "number") else "too_short"}

    if kind == "choice":
        opt = match_option(f, v)
        if not opt:
            return None, {"code": "option", "options": ", ".join(o["label"] for o in f["options"])}
        return opt, None

    if kind in DIGIT_FIELDS:
        d, k = digits_only(v, kind), DIGIT_FIELDS[kind]
        if not d:
            return None, {"code": "not_number"}
        if len(d) < k:
            return None, {"code": "digits_short", "n": len(d), "k": k}
        if len(d) > k:
            return None, {"code": "digits_long", "n": len(d), "k": k}
        if kind == "phone" and d[0] not in "6789":
            return None, {"code": "phone_start"}
        v = d
    elif kind in ("age", "number"):
        m = re.search(r"\d+", ascii_digits(v))
        if not m:
            return None, {"code": "not_number"}
        lo = int(f["min"]) if f.get("min") not in (None, "") else (0 if kind == "age" else None)
        hi = int(f["max"]) if f.get("max") not in (None, "") else (120 if kind == "age" else None)
        n = int(m.group(0))
        if (lo is not None and n < lo) or (hi is not None and n > hi):
            return None, {"code": "number_range", "min": lo if lo is not None else "", "max": hi if hi is not None else ""}
        v = str(n)
    elif kind == "email":
        v = v.replace(" ", "").lower()
        if not re.fullmatch(r"[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)+", v):
            return None, {"code": "bad_email"}
    elif kind == "date":
        iso = parse_date(v)
        if not iso:
            return None, {"code": "bad_date"}
        v = iso
    elif kind in ("name", "place"):
        if sum(1 for c in v if unicodedata.category(c).startswith("L")) < 2:
            return None, {"code": "too_short"}
        v = re.sub(r"\s+", " ", v)
        if v.isascii():
            v = v.title()                                   # ramesh patil -> Ramesh Patil
    pattern = f.get("pattern")
    if pattern and not re.fullmatch(pattern, v):
        return None, {"code": "invalid"}
    if len(v) < int(f.get("minlength") or 0):
        return None, {"code": "too_short"}
    return v, None
