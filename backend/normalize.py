"""Spoken-input normalisation. Turns what people SAY into what a form needs:

    "अठारह"  ->  18        "das"  ->  10        "ek sau paanch" -> 105
    "nau aath saat ..." -> 987...    "double nine" -> 99      "१८" -> 18

Number words are known for English, Hindi (native + romanised/Hinglish), Marathi, Gujarati, Bengali (0-99),
Tamil and Telugu (units, teens, tens + "tens unit" combinations). Anything not covered here is converted by the LLM,
and EVERY value is validated and read back to the user for confirmation anyway.
"""
import difflib
import re
import unicodedata

PUNCT = ".,;:!?।॥\"'()[]{}"


def ascii_digits(text):
    """Native digits (१२३ ૧૨૩ ௧௨௩ ౧౨౩ ১২৩) -> 123."""
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in text)


def wkey(tok):
    """Spelling-insensitive key for non-Latin words: पाँच == पांच, अड़तीस == अडतीस."""
    t = unicodedata.normalize("NFC", tok.lower())
    for ch in ("\u200d", "\u200c", "\u093c"):          # zero-width joiners, nukta
        t = t.replace(ch, "")
    return t.replace("\u0901", "\u0902")                # chandrabindu -> anusvara


def rkey(tok):
    """Spelling-insensitive key for romanised words: aatharaha == atharah == attharah."""
    t = tok.lower()
    t = re.sub(r"aa+", "a", t)
    t = re.sub(r"ee+|ii+", "i", t)
    t = re.sub(r"oo+|uu+", "u", t)
    t = re.sub(r"(.)\1+", r"\1", t)
    t = t.replace("w", "v").replace("z", "j")
    while len(t) > 2 and t[-1] == "a":                                  # atharaha -> atharah
        t = t[:-1]
    if len(t) > 2 and t[-1] == "h" and t[-2] in "aeiou":                # ...rah -> ...r  (but saath != saat)
        t = t[:-1]
    while len(t) > 2 and t[-1] == "a":
        t = t[:-1]
    return t


# ------------------------------------------------------------------ word lists (index = value for the 0..99 lists)
HI = ("शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
      "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस "
      "चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ "
      "साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी "
      "अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे").split()
HI_EXTRA = {"छः": 6, "छ": 6, "छे": 6, "ज़ीरो": 0, "जीरो": 0, "सिफर": 0, "पन्द्रह": 15, "अट्ठारह": 18, "अठ्ठारह": 18, "तेइस": 23, "अठाईस": 28,
            "तिरेपन": 53, "सत्तावन": 57, "उन्चास": 49, "बाइस": 22, "इकत्तीस": 31, "तेंतीस": 33, "चौंतीस": 34, "पैतीस": 35, "सैतीस": 37,
            "अड़तालिस": 48, "उनसठ": 59, "नब्बे": 90, "निन्यानबे": 99, "अट्ठानबे": 98, "सत्तानबे": 97, "छियानबे": 96, "पचानबे": 95,
            "चौरानबे": 94, "तिरानबे": 93, "बानबे": 92, "इक्यानबे": 91, "दोनो": 2}

MR = ("शून्य एक दोन तीन चार पाच सहा सात आठ नऊ दहा अकरा बारा तेरा चौदा पंधरा सोळा सतरा अठरा एकोणीस "
      "वीस एकवीस बावीस तेवीस चोवीस पंचवीस सव्वीस सत्तावीस अठ्ठावीस एकोणतीस तीस एकतीस बत्तीस तेहतीस चौतीस पस्तीस छत्तीस सदतीस अडतीस एकोणचाळीस "
      "चाळीस एक्केचाळीस बेचाळीस त्रेचाळीस चव्वेचाळीस पंचेचाळीस सेहेचाळीस सत्तेचाळीस अठ्ठेचाळीस एकोणपन्नास पन्नास एक्कावन्न बावन्न त्रेपन्न चोपन्न पंचावन्न छप्पन्न सत्तावन्न अठ्ठावन्न एकोणसाठ "
      "साठ एकसष्ट बासष्ट त्रेसष्ट चौसष्ट पासष्ट सहासष्ट सदुसष्ट अडुसष्ट एकोणसत्तर सत्तर एक्काहत्तर बाहत्तर त्र्याहत्तर चौऱ्याहत्तर पंच्याहत्तर शहात्तर सत्याहत्तर अठ्ठ्याहत्तर एकोणऐंशी "
      "ऐंशी एक्क्याऐंशी ब्याऐंशी त्र्याऐंशी चौऱ्याऐंशी पंच्याऐंशी शहाऐंशी सत्त्याऐंशी अठ्ठ्याऐंशी एकोणनव्वद नव्वद एक्क्याण्णव ब्याण्णव त्र्याण्णव चौऱ्याण्णव पंच्याण्णव शहाण्णव सत्त्याण्णव अठ्ठ्याण्णव नव्व्याण्णव").split()

GU = ("શૂન્ય એક બે ત્રણ ચાર પાંચ છ સાત આઠ નવ દસ અગિયાર બાર તેર ચૌદ પંદર સોળ સત્તર અઢાર ઓગણીસ "
      "વીસ એકવીસ બાવીસ ત્રેવીસ ચોવીસ પચ્ચીસ છવ્વીસ સત્તાવીસ અઠ્ઠાવીસ ઓગણત્રીસ ત્રીસ એકત્રીસ બત્રીસ તેત્રીસ ચોત્રીસ પાંત્રીસ છત્રીસ સાડત્રીસ આડત્રીસ ઓગણચાલીસ "
      "ચાલીસ એકતાલીસ બેતાલીસ ત્રેતાલીસ ચુમાલીસ પિસ્તાલીસ છેતાલીસ સુડતાલીસ અડતાલીસ ઓગણપચાસ પચાસ એકાવન બાવન ત્રેપન ચોપન પંચાવન છપ્પન સત્તાવન અઠ્ઠાવન ઓગણસાઠ "
      "સાઠ એકસઠ બાસઠ ત્રેસઠ ચોસઠ પાંસઠ છાસઠ સડસઠ અડસઠ અગણોતેર સિત્તેર એકોતેર બોતેર તોતેર ચુમોતેર પંચોતેર છોતેર સિત્યોતેર ઇઠ્યોતેર ઓગણએંસી "
      "એંસી એક્યાસી બ્યાસી ત્યાસી ચોર્યાસી પંચ્યાસી છ્યાસી સત્યાસી અઠ્યાસી નેવ્યાસી નેવું એકાણું બાણું ત્રાણું ચોરાણું પંચાણું છન્નું સત્તાણું અઠ્ઠાણું નવ્વાણું").split()

BN = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চোদ্দ পনেরো ষোলো সতেরো আঠারো ঊনিশ "
      "বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ ঊনত্রিশ ত্রিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ "
      "চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ পঞ্চাশ একান্ন বাহান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট "
      "ষাট একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি "
      "আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি আটাশি ঊননব্বই নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split()
BN_EXTRA = {"উনিশ": 19, "উনত্রিশ": 29, "উনচল্লিশ": 39, "উনপঞ্চাশ": 49, "উনষাট": 59, "উনসত্তর": 69, "উনআশি": 79, "উননব্বই": 89, "পাচ": 5}

# Tamil / Telugu: units, teens, tens (+ "tens-prefix unit" combinations are summed by the run parser)
TA = {"பூஜ்ஜியம்": 0, "ஒன்று": 1, "ஒரு": 1, "இரண்டு": 2, "மூன்று": 3, "நான்கு": 4, "ஐந்து": 5, "ஆறு": 6, "ஏழு": 7, "எட்டு": 8, "ஒன்பது": 9,
      "பத்து": 10, "பதினொன்று": 11, "பன்னிரண்டு": 12, "பதிமூன்று": 13, "பதின்மூன்று": 13, "பதினான்கு": 14, "பதினைந்து": 15, "பதினாறு": 16,
      "பதினேழு": 17, "பதினெட்டு": 18, "பத்தொன்பது": 19, "இருபது": 20, "இருபத்து": 20, "இருபத்தி": 20, "முப்பது": 30, "முப்பத்து": 30,
      "முப்பத்தி": 30, "நாற்பது": 40, "நாற்பத்து": 40, "நாற்பத்தி": 40, "ஐம்பது": 50, "ஐம்பத்து": 50, "ஐம்பத்தி": 50, "அறுபது": 60,
      "அறுபத்து": 60, "அறுபத்தி": 60, "எழுபது": 70, "எழுபத்து": 70, "எழுபத்தி": 70, "எண்பது": 80, "எண்பத்து": 80, "எண்பத்தி": 80,
      "தொண்ணூறு": 90, "தொண்ணூற்று": 90}
TE = {"సున్న": 0, "ఒకటి": 1, "ఒక": 1, "రెండు": 2, "మూడు": 3, "నాలుగు": 4, "ఐదు": 5, "ఆరు": 6, "ఏడు": 7, "ఎనిమిది": 8, "తొమ్మిది": 9,
      "పది": 10, "పదకొండు": 11, "పన్నెండు": 12, "పదమూడు": 13, "పద్నాలుగు": 14, "పధ్నాలుగు": 14, "పదిహేను": 15, "పదహారు": 16, "పదిహేడు": 17,
      "పద్దెనిమిది": 18, "పంతొమ్మిది": 19, "ఇరవై": 20, "ముప్పై": 30, "నలభై": 40, "యాభై": 50, "ఏభై": 50, "అరవై": 60, "డెబ్బై": 70,
      "ఎనభై": 80, "తొంభై": 90}

EN_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
EN_EXTRA = {"oh": 0, "nil": 0, "fourty": 40}

# romanised Hindi / Hinglish (also covers most Marathi & Gujarati loan spellings). Spelling noise is absorbed by rkey().
RHI = ("shunya ek do teen chaar paanch chhah saat aath nau das gyarah barah terah chaudah pandrah solah satrah atharah unnis "
       "bees ikkis baais teis chaubis pachchis chhabbis sattais atthais untis tees ikatis battis taintis chauntis paintis chhattis saintis adtis untalis "
       "chalis iktalis bayalis taintalis chauvalis paintalis chhiyalis saintalis adtalis unchas pachas ikyavan baavan tirpan chauvan pachpan chhappan sattavan atthavan unsath "
       "saath iksath baasath tirsath chausath painsath chhiyasath sadsath adsath unhattar sattar ikhattar bahattar tihattar chauhattar pachhattar chhihattar satahattar atthahattar unyasi "
       "assi ikyasi bayasi tirasi chaurasi pachasi chhiyasi sattasi atthasi navasi nabbe ikyanave baanave tiranave chauranave pachanave chhiyanave sattanave atthanave ninyanave").split()
RHI_EXTRA = {"sifar": 0, "zero": 0, "jero": 0, "cheh": 6, "chhe": 6, "che": 6, "chha": 6, "chhai": 6, "nao": 9, "nou": 9, "naw": 9, "dus": 10, "dahaa": 10,
             "igyarah": 11, "giyarah": 11, "gyaarah": 11, "baarah": 12, "chodah": 14, "chauda": 14, "pandra": 15, "pandrah": 15, "satra": 17, "satrah": 17,
             "atthara": 18, "aatharah": 18, "athaarah": 18, "aathara": 18, "atharaha": 18, "ninyanbe": 99, "niniyanbe": 99, "ninyanve": 99, "ninyanwe": 99,
             "naabe": 90, "nabe": 90, "nabbe": 90, "assi": 80, "pachaas": 50, "pachas": 50, "pachaas": 50, "tees": 30, "bis": 20, "bees": 20, "chalees": 40,
             "saath": 60, "saठ": 60, "pachpan": 55, "ikyavan": 51, "sattar": 70, "unnis": 19, "unees": 19}

MULT = {"सौ": 100, "सो": 100, "सैकड़ा": 100, "हज़ार": 1000, "हजार": 1000, "लाख": 100000, "hundred": 100, "thousand": 1000, "lakh": 100000, "lac": 100000,
        "sau": 100, "sou": 100, "hazar": 1000, "hazaar": 1000, "hajar": 1000, "शंभर": 100, "शे": 100, "સો": 100, "હજાર": 1000, "લાખ": 100000,
        "শো": 100, "শ": 100, "হাজার": 1000, "লাখ": 100000, "লক্ষ": 100000, "நூறு": 100, "ஆயிரம்": 1000, "லட்சம்": 100000,
        "వంద": 100, "వెయ్యి": 1000, "లక్ష": 100000}
REPEAT = {"double": 2, "डबल": 2, "dabal": 2, "ડબલ": 2, "டபுள்": 2, "triple": 3, "ट्रिपल": 3, "tripal": 3, "ટ્રિપલ": 3, "டிரிபிள்": 3}
JOIN = {"and", "aur", "और", "ani", "ने"}
STOP = {"mera", "meri", "mere", "hai", "hain", "number", "nambar", "mobile", "phone", "naam", "umar", "saal", "years", "year", "old",
        "the", "is", "my", "age", "ka", "ki", "ke", "main", "mein", "from", "have", "has", "was", "are", "you", "yes", "haan", "nahi"}


def _build():
    words, roman = {}, {}
    for lst in (HI, MR, GU, BN):
        for v, w in enumerate(lst):
            words.setdefault(wkey(w), v)
    for d in (HI_EXTRA, BN_EXTRA, TA, TE, EN_EXTRA):
        for w, v in d.items():
            words[wkey(w)] = v
    for v, w in enumerate(EN_UNITS):
        words[w] = v
    for w, v in EN_TENS.items():
        words[w] = v
    for v, w in enumerate(RHI):
        roman.setdefault(rkey(w), v)
    for w, v in RHI_EXTRA.items():
        roman[rkey(w)] = v
    return words, roman


WORDS, ROMAN = _build()
MULT = {wkey(k): v for k, v in MULT.items()}
REPEAT = {wkey(k): v for k, v in REPEAT.items()}


# ------------------------------------------------------------------ number runs
def _core(tok):
    return tok.strip(PUNCT)


def _classify(core, fuzzy):
    """-> ("num", "123") | ("val", 18) | ("mult", 100) | ("rep", 2) | None"""
    if not core:
        return None
    d = ascii_digits(core)
    if d.isdigit():
        return ("num", d)
    k = wkey(core)
    if k in REPEAT:
        return ("rep", REPEAT[k])
    if k in MULT:
        return ("mult", MULT[k])
    if k in WORDS:
        return ("val", WORDS[k], "latin" if core.isascii() else "native")
    if core.isascii() and core.isalpha():
        r = rkey(core)
        if r in ROMAN:
            return ("val", ROMAN[r], "roman")
        if fuzzy and len(core) >= 4 and core.lower() not in STOP:      # "ninyanbe" ~ "ninyanave"
            hit = difflib.get_close_matches(r, list(ROMAN), n=1, cutoff=0.8)
            if hit:
                return ("val", ROMAN[hit[0]], "roman")
    return None


def _run_value(items, conservative, digits=False):
    """items: classified tokens of one run. Returns the replacement text, or None to leave the words alone."""
    seq = [it for it in items if it[0] != "join"]
    # expand "double nine" -> 9, 9
    expanded, i = [], 0
    while i < len(seq):
        if seq[i][0] == "rep" and i + 1 < len(seq) and seq[i + 1][0] in ("val", "num"):
            nxt = seq[i + 1]
            digit = str(nxt[1]) if nxt[0] == "val" and nxt[1] <= 9 else nxt[1] if nxt[0] == "num" else None
            if digit is not None:
                expanded.extend([("num", digit)] * seq[i][1])
                i += 2
                continue
        if seq[i][0] != "rep":
            expanded.append(seq[i])
        i += 1
    seq = expanded
    if not seq:
        return None
    if digits and not any(it[0] == "mult" for it in seq):
        return "".join(str(it[1]) for it in seq)            # phone / PIN / Aadhaar: "nabbe ninyanbe" -> 9099 (digit PAIRS)
    digit_like = all(it[0] == "num" or (it[0] == "val" and it[1] <= 9) for it in seq)
    has_word = any(it[0] != "num" for it in seq)
    if digit_like and len(seq) >= 2:
        if conservative and not has_word:
            return None                                     # plain "98765 43210": leave the user's digits alone
        return "".join(str(it[1]) for it in seq)             # "nau aath saat" -> 987
    if len(seq) == 1 and conservative and seq[0][0] == "val":
        _, v, script = seq[0]
        if v == 1 or (script == "roman" and v <= 9) or (script == "latin" and v <= 9):
            return None                                     # "ek"/"one"/"teen"/"do" are ordinary words too
    total = cur = 0
    for it in seq:
        if it[0] == "mult":
            if it[1] == 100:
                cur = (cur or 1) * 100
            else:
                total += (cur or 1) * it[1]
                cur = 0
        else:
            cur += int(it[1])
    return str(total + cur)


def convert_numbers(text, fuzzy=False, conservative=True, digits=False):
    """Replace spoken numbers in `text` with digits.
    conservative=True  : for free text - leaves ambiguous single words alone ('ek', 'do', 'teen').
    conservative=False : for numeric fields (phone, age...) - everything that looks like a number is converted.
    digits=True        : for digit-string fields (phone, PIN, Aadhaar): every number word becomes digits, joined in order."""
    text = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", text)           # twenty-one
    parts = re.findall(r"\s+|\S+", ascii_digits(text) if not conservative else text)
    cls = [None if p.isspace() else _classify(_core(p), fuzzy) for p in parts]
    idx = [i for i, p in enumerate(parts) if not p.isspace()]
    for a, i in enumerate(idx):                                     # "and"/"aur" between two numbers is just a joiner
        if cls[i] is None and _core(parts[i]).lower() in JOIN and 0 < a < len(idx) - 1 and cls[idx[a - 1]] and cls[idx[a + 1]]:
            cls[i] = ("join",)
    out, a = [], 0
    while a < len(idx):
        i = idx[a]
        if cls[i] is None:
            out.append(parts[i])
            a += 1
            continue
        b = a
        while b + 1 < len(idx) and cls[idx[b + 1]] is not None:
            b += 1
        first, last = parts[idx[a]], parts[idx[b]]
        run = [cls[idx[k]] for k in range(a, b + 1)]
        value = _run_value(run, conservative, digits)
        if value is None:
            out.append(" ".join(parts[idx[k]] for k in range(a, b + 1)))
        else:
            lead = first[: len(first) - len(first.lstrip(PUNCT))]
            trail = last[len(last.rstrip(PUNCT)):]
            out.append(lead + value + trail)
        a = b + 1
    return " ".join(out)


def for_llm(text):
    """Light, safe normalisation we hand to the LLM next to the original words."""
    return convert_numbers(ascii_digits(text), fuzzy=False, conservative=True)


# ------------------------------------------------------------------ e-mail spoken forms
def spoken_email(text):
    t = convert_numbers(text.strip().lower(), conservative=True, digits=True)    # "ramesh nine eight" -> "ramesh 98"
    t = re.sub(r"\s*(at the rate of|at the rate|at sign|ऐट द रेट|एट द रेट|ऐट|एट|ॲट|અટ|એટ|அட்|ఎట్|অ্যাট)\s*", "@", t)
    t = re.sub(r"\s*\bat\b\s*(?=\S+\s*(dot|\.))", "@", t)
    t = re.sub(r"\s*(dot|डॉट|डोट|डाट|ડોટ|டாட்|డాట్|ডট|point)\s*", ".", t)
    t = re.sub(r"\s*(underscore|अंडरस्कोर)\s*", "_", t)
    t = re.sub(r"\s*(dash|hyphen|हाइफन)\s*", "-", t)
    return re.sub(r"\s+", "", t)
