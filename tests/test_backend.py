"""Run:  python -m pytest -q      (or: python tests/test_backend.py)
Covers: the rule-based conversation, the LLM conversation (with a fake LLM), and the OmniVoice engine (with a fake model)."""
import asyncio
import json
import sys
import types
import wave
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SCHEMA = json.loads((Path(__file__).parent / "sample_schema.json").read_text(encoding="utf-8"))

from backend import dialog, errors, fields, llm, normalize, tts  # noqa: E402
import tempfile  # noqa: E402
dialog.ROOT = Path(tempfile.mkdtemp())          # tests must not write into the real data/ folder


REAL = {"providers": llm.providers, "chat_json": llm.chat_json}      # the tests below replace these; keep the real ones


def run(coro):
    return asyncio.run(coro)


def say(s, text):
    return run(dialog.turn(s, text))


def test_rules_conversation_full_flow(monkeypatch=None):
    llm.providers = lambda: []                     # force demo mode
    s, opening = dialog.new_session(SCHEMA, "hi")
    assert "नाम" in opening
    answers = [("mera naam Ramesh Patil hai", "haan"), ("62", "ji"), ("98765 43210", "सही"), ("male", "yes"),
               ("Maharashtra", "haan"), ("Pune", "haan"), ("Flat 12 Shivaji Nagar Pune", "haan"),
               ("water supply", "haan"), ("hamare area mein teen din se paani nahi aa raha", "haan")]
    for said, yes in answers:
        r = say(s, said)
        assert any(v["state"] == "pending" for v in r["state"]["fields"].values()), said
        r = say(s, yes)
    assert r["state"]["done"] == 9 and not r["submitted"]
    assert s.summary_read                                   # summary was read
    r = say(s, "haan")                                      # final confirmation
    assert r["submitted"].startswith("VS-")
    assert s.values["mobile"] == "9876543210" and s.values["gender"] == "Male" and s.values["full_name"] == "Ramesh Patil"


def test_rules_bad_input_is_not_filled():
    llm.providers = lambda: []
    s, _ = dialog.new_session(SCHEMA, "en")
    say(s, "Ramesh"); say(s, "yes")
    r = say(s, "five hundred")                              # not a valid age
    assert r["state"]["fields"]["age"]["state"] == "empty"
    r = say(s, "")                                          # silence
    assert r["state"]["fields"]["age"]["state"] == "empty"
    r = say(s, "40"); assert r["state"]["fields"]["age"]["state"] == "pending"
    r = say(s, "no")                                        # wrong -> cleared, asked again
    assert r["state"]["fields"]["age"]["state"] == "empty"


def test_rules_change_answer_at_review():
    llm.providers = lambda: []
    s, _ = dialog.new_session(SCHEMA, "en")
    for said in ["Ramesh Patil", "62", "9876543210", "male", "Gujarat", "Surat", "12 Main Road Surat", "electricity",
                 "power cut every night for a week"]:
        say(s, said); say(s, "yes")
    r = say(s, "no")                                        # not everything is right
    r = say(s, "age")                                       # which one?
    assert r["state"]["fields"]["age"]["state"] == "empty"
    say(s, "60"); r = say(s, "yes")
    assert s.values["age"] == "60"


def fake_llm(script):
    """Returns a chat_json replacement that replays `script` (a list of dicts)."""
    calls = iter(script)

    async def chat_json(system, user, max_tokens=500):
        return next(calls), "fake"
    return chat_json


def test_llm_multi_field_correction_and_submit_gating():
    llm.providers = lambda: [{"name": "fake"}]
    s, _ = dialog.new_session(SCHEMA, "hi")
    llm.chat_json = fake_llm([
        # 1) two fields in one sentence
        {"reply": "रमेश जी, 62 साल, सही है?", "propose": [{"field": "full_name", "value": "Ramesh Patil"}, {"field": "age", "value": "62"}]},
        # 2) user confirms and corrects age in the same breath
        {"reply": "उम्र 60 सही है?", "confirm": ["full_name"], "propose": [{"field": "age", "value": "60"}]},
        # 3) LLM tries to submit too early -> must be ignored
        {"reply": "जमा कर दिया", "confirm": ["age"], "submit": True},
        # 4) invalid mobile number proposed by the LLM -> never reaches the form
        {"reply": "नंबर सही है?", "propose": [{"field": "mobile", "value": "12345"}]},
    ])
    r = say(s, "Ramesh Patil, 62 saal")
    f = r["state"]["fields"]; assert f["full_name"]["state"] == f["age"]["state"] == "pending"
    r = say(s, "haan, par umar 60 hai")
    f = r["state"]["fields"]; assert f["full_name"]["state"] == "filled" and f["age"] == {"value": "60", "state": "pending"}
    r = say(s, "haan")
    assert not r["submitted"] and r["state"]["fields"]["age"]["state"] == "filled"
    r = say(s, "9 8 7")
    assert r["state"]["fields"]["mobile"]["state"] == "empty"
    assert "सिर्फ़ 5 अंक" in r["reply"] and "10" in r["reply"]     # specific message, not a generic "try again"


def test_llm_failure_falls_back_to_rules():
    llm.providers = lambda: [{"name": "fake"}]

    async def boom(*a, **k):
        raise RuntimeError("429")
    llm.chat_json = boom
    s, _ = dialog.new_session(SCHEMA, "en")
    r = say(s, "Ramesh Patil")
    assert r["source"] == "rules" and r["state"]["fields"]["full_name"]["state"] == "pending"


def test_llm_submit_after_summary():
    llm.providers = lambda: [{"name": "fake"}]
    s, _ = dialog.new_session(SCHEMA, "en")
    s.values = {"full_name": "A B", "age": "30", "mobile": "9876543210", "gender": "Male", "state": "Delhi",
                "district": "New Delhi", "address": "12 Road", "category": "Other", "description": "long enough text here"}
    s.summary_read = True
    llm.chat_json = fake_llm([{"reply": "ok", "submit": True}])
    r = say(s, "yes submit")
    assert r["submitted"].startswith("VS-")


# ------------------------------------------------------------------ spoken numbers & validation
def conv(text, **kw):
    return normalize.convert_numbers(text, **kw)


def test_spoken_numbers_in_many_languages():
    num = dict(fuzzy=True, conservative=False)
    cases = {"अठारह": "18", "aatharaha": "18", "das": "10", "अट्ठारह": "18", "एक सौ पाँच": "105", "do sau paanch": "205", "ek hazaar do sau": "1200",
             "twenty-one": "21", "ninety nine": "99", "one eight": "18", "sixty": "60", "१८": "18", "९८७६५ ४३२१०": "9876543210",
             "பதினெட்டு": "18", "இருபத்தி ஐந்து": "25", "ఇరవై ఐదు": "25", "పద్దెనిమిది": "18", "અઢાર": "18", "ઓગણીસ": "19", "আঠারো": "18",
             "अठरा": "18", "पंधरा": "15", "नव्वद": "90", "ninyanave": "99", "निन्यानवे": "99"}
    for said, want in cases.items():
        assert conv(said, **num) == want, (said, conv(said, **num))


def test_phone_digits_pairs_double_and_words():
    d = dict(fuzzy=True, conservative=False, digits=True)
    assert conv("naabe niniyanbe", **d) == "9099"                        # the "nabbe ninyanbe" example: digit PAIRS
    assert conv("nau aath saat chhah paanch chaar teen do ek shunya", **d) == "9876543210"
    assert conv("नौ आठ सात छह पाँच चार तीन दो एक शून्य", **d) == "9876543210"
    assert conv("double nine eight", **d) == "998" and conv("डबल नौ आठ", **d) == "998" and conv("triple seven", **d) == "777"
    assert conv("98 76 54 32 10", **d) == "9876543210"


def test_free_text_is_not_damaged():
    assert conv("please do something") == "please do something"         # English 'do' is not Hindi 2
    assert conv("mera naam Ek Nath hai") == "mera naam Ek Nath hai"
    assert conv("paani teen din se nahi aa raha") == "paani teen din se nahi aa raha"
    assert conv("flat number baarah") == "flat number 12" and conv("मेरी उम्र अठारह साल है") == "मेरी उम्र 18 साल है"
    assert conv("98765 43210") == "98765 43210"                          # user's own digits stay as they are


def test_field_kinds_and_validation_messages():
    byname = {f["name"]: f for f in SCHEMA}
    assert [fields.kind_of(byname[n]) for n in ("mobile", "age", "gender", "state", "full_name", "district", "address", "description")] == \
        ["phone", "age", "choice", "choice", "name", "place", "address", "longtext"]
    ok = lambda n, v: fields.check(byname[n], v)                         # noqa: E731
    assert ok("mobile", "98765 43210") == ("9876543210", None) and ok("mobile", "+91 98765-43210")[0] == "9876543210"
    assert ok("mobile", "9876")[1] == {"code": "digits_short", "n": 4, "k": 10}
    assert ok("mobile", "98765432109")[1]["code"] == "digits_long" and ok("mobile", "1234567890")[1]["code"] == "phone_start"
    assert ok("age", "500")[1]["code"] == "number_range" and ok("age", "62")[0] == "62" and ok("age", "abc")[1]["code"] == "not_number"
    assert ok("state", "Gujrat")[0] == "Gujarat" and ok("state", "महाराष्ट्र")[0] == "Maharashtra" and ok("state", "Goa")[1]["code"] == "option"
    assert ok("full_name", "ramesh patil")[0] == "Ramesh Patil" and ok("full_name", "R")[1]["code"] == "too_short"
    for lang in errors.ERRORS:                                           # every message exists in every language
        assert errors.ERRORS[lang].keys() == errors.ERRORS["en"].keys()
        errors.message(lang, {"code": "digits_short", "n": 4, "k": 10}, dialog.PHRASES[lang])


def test_other_field_kinds_for_any_form():
    f = lambda name, typ="text", **kw: {"name": name, "label": name, "type": typ, **kw}   # noqa: E731
    assert fields.check(f("email", "email"), normalize.spoken_email("ramesh nine eight at the rate gmail dot com")) == ("ramesh98@gmail.com", None)
    assert fields.check(f("email", "email"), "ramesh at gmail")[1]["code"] == "bad_email"
    assert fields.check(f("dob", "date"), conv("पंद्रह अगस्त उन्नीस सौ साठ", conservative=False))[0] == "1960-08-15"
    assert fields.check(f("dob", "date"), "15/08/1960")[0] == "1960-08-15" and fields.check(f("dob", "date"), "32/13/1960")[1]["code"] == "bad_date"
    assert fields.check(f("pincode", "text"), conv("चार एक एक शून्य शून्य एक", conservative=False, digits=True))[0] == "411001"
    assert fields.check(f("aadhaar_number", "text"), "1234 5678 9012")[0] == "123456789012"


def test_rules_conversation_understands_spoken_numbers_and_explains_errors():
    llm.providers = lambda: []
    s, _ = dialog.new_session(SCHEMA, "hi")
    say(s, "ramesh patil"); say(s, "haan")
    r = say(s, "अठारह")                                                   # age in words
    assert r["state"]["fields"]["age"] == {"value": "18", "state": "pending"}; say(s, "haan")
    r = say(s, "nau aath saat chhah")                                     # only 4 digits of the phone number
    assert r["state"]["fields"]["mobile"]["state"] == "empty" and "सिर्फ़ 4 अंक" in r["reply"] and "10" in r["reply"]
    r = say(s, "nau aath saat chhah paanch chaar teen do ek shunya")
    assert r["state"]["fields"]["mobile"] == {"value": "9876543210", "state": "pending"}
    assert "9 8 7 6 5 4 3 2 1 0" in r["reply"]                            # read back digit by digit


def test_llm_prompt_gets_normalized_numbers():
    llm.providers = lambda: [{"name": "fake"}]
    seen = {}

    async def chat_json(system, user, max_tokens=500):
        seen["user"] = user
        return {"reply": "ठीक है", "propose": [{"field": "age", "value": "18"}]}, "fake"
    llm.chat_json = chat_json
    s, _ = dialog.new_session(SCHEMA, "hi")
    say(s, "मेरी उम्र अठारह साल है")
    assert "अठारह" in seen["user"] and "मेरी उम्र 18 साल है" in seen["user"]


# ------------------------------------------------------------------ is the LLM key/model really working? (mocked network)
def test_llm_verify_and_test_with_mock_gemini():
    import httpx, os
    state = {"models": ["models/gemini-3.5-flash", "models/gemini-3.5-flash-lite", "models/gemini-3.5-flash-image"], "key_ok": True}

    def handler(request):
        if not state["key_ok"]:
            return httpx.Response(400, json={"error": {"message": "API key not valid"}})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": m} for m in state["models"]]})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})
    llm._client = lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw)
    llm.providers, llm.chat_json = REAL["providers"], REAL["chat_json"]
    os.environ["GEMINI_API_KEY"] = "fake"; os.environ.pop("GEMINI_MODEL", None); os.environ.pop("GROQ_API_KEY", None)
    llm._status.clear(); llm._model_override.clear()
    run(llm.verify())
    assert llm.info()[0]["model"] == "gemini-3.5-flash" and llm.info()[0]["state"] == "ok"      # default name missing -> picked a real one
    assert run(llm.test())[0]["ok"] is True
    state["key_ok"] = False; llm._status.clear()
    run(llm.verify())
    assert llm.info()[0]["state"] == "key_rejected"
    bad = run(llm.test())[0]; assert bad["ok"] is False and "key rejected" in bad["error"]
    os.environ.pop("GEMINI_API_KEY")
    assert llm.configured() is False                                     # no key -> provider simply not used


# ------------------------------------------------------------------ OmniVoice engine with a fake model
HAS_GPU = [True]


def install_fake_omnivoice():
    import numpy as np
    torch = types.ModuleType("torch")
    torch.float16 = torch.float32 = "dtype"
    torch.cuda = types.SimpleNamespace(is_available=lambda: HAS_GPU[0])
    torch.version = types.SimpleNamespace(cuda=None)
    torch.backends = types.SimpleNamespace(mps=types.SimpleNamespace(is_available=lambda: False))
    torch.manual_seed = lambda n: None
    calls = {"generate": 0, "prompt": 0, "load": 0}

    class Prompt:
        def save(self, p): Path(p).write_bytes(b"x")

    class Model:
        def generate(self, text, language=None, voice_clone_prompt=None, **kw):
            calls["generate"] += 1
            return [np.sin(np.linspace(0, 200, 4800)).astype("float32")]

        def create_voice_clone_prompt(self, ref_audio, ref_text=None):
            calls["prompt"] += 1
            return Prompt()

    class OmniVoice:
        @staticmethod
        def from_pretrained(name, device_map=None, dtype=None):
            calls["load"] += 1
            return Model()

    mod = types.ModuleType("omnivoice")
    mod.OmniVoice = OmniVoice
    mod.VoiceClonePrompt = types.SimpleNamespace(load=lambda p: Prompt())
    sys.modules["torch"], sys.modules["omnivoice"] = torch, mod
    return calls


def test_tts_engine_loads_once_caches_and_keeps_voice(tmp_path=None):
    import tempfile
    calls = install_fake_omnivoice()
    e = tts.OmniVoiceEngine()
    e.voice_dir = Path(tempfile.mkdtemp())
    assert run(_not_ready(e))                                # before start: NotReady -> browser voice fallback
    e.start()
    for _ in range(100):
        if e.status != "loading":
            break
        import time; time.sleep(0.05)
    assert e.status == "ready" and calls["load"] == 1

    async def go():
        a, b = await asyncio.gather(e.synthesize("नमस्ते! कैसे हैं?", "hi"), e.synthesize("नमस्ते! कैसे हैं?", "hi"))
        c = await e.synthesize("नमस्ते! कैसे हैं?", "hi")
        await e.synthesize("दूसरा वाक्य", "hi")
        return a, b, c
    a, b, c = run(go())
    assert a == b == c and a[:4] == b"RIFF"
    with wave.open(io.BytesIO(a)) as w:
        assert w.getframerate() == 24000 and w.getnchannels() == 1
    assert calls["load"] == 1 and calls["prompt"] == 1       # model loaded once; ONE voice prompt for Hindi
    assert (e.voice_dir / "hi.pt").exists()                  # voice persisted for the next start


def test_tts_is_gpu_only_and_never_silently_uses_cpu():
    import os, time
    calls = install_fake_omnivoice()
    HAS_GPU[0] = False
    try:
        os.environ.pop("OMNIVOICE_ALLOW_CPU", None)
        e = tts.OmniVoiceEngine(); e.start()
        for _ in range(100):
            if e.status != "loading":
                break
            time.sleep(0.05)
        assert e.status == "disabled" and "GPU only" in e.detail and "cu128" in e.detail
        assert calls["load"] == 0                            # the model was NOT loaded on CPU
        os.environ["OMNIVOICE_ALLOW_CPU"] = "true"           # explicit opt-in for testing
        e = tts.OmniVoiceEngine(); e.start()
        for _ in range(100):
            if e.status != "loading":
                break
            time.sleep(0.05)
        assert e.status == "ready" and e.device == "cpu"
    finally:
        HAS_GPU[0] = True
        os.environ.pop("OMNIVOICE_ALLOW_CPU", None)


async def _not_ready(e):
    try:
        await e.synthesize("hi", "en")
    except tts.NotReady:
        return True


if __name__ == "__main__":
    import traceback
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn(); print("PASS", name)
            except Exception:
                failed += 1; print("FAIL", name); traceback.print_exc()
    sys.exit(failed)
