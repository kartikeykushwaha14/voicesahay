// The page. The SERVER runs the conversation (backend/dialog.py); this file just
//   speaks what the server says -> listens -> sends what it heard -> shows the form state it gets back.
import { api } from "./api.js";
import { LANGS } from "./i18n.js";
import { extractSchema, highlight, resetForm, setField } from "./form.js";
import { asrMode, closeMic, finishListening, getLevel, hasBrowserVoice, hooks, listenOnce, openMic, setConfig, speak, stopSpeaking } from "./voice.js";

// Demo helper: the "Use sample answer" button speaks these for you.
const SAMPLES = {
  full_name: "mera naam Ramesh Patil hai", age: "62", mobile: "98765 43210", gender: "male", state: "Maharashtra",
  district: "Pune", address: "Flat 12, Shivaji Nagar, Pune", category: "water supply",
  description: "hamare area mein teen din se paani nahi aa raha hai, kripya jaldi dekhiye",
};

const $ = (s) => document.querySelector(s);
const form = $("#grievance-form");

let lang = "hi", sid = "", schema = [], state = null;
let running = false, pending = null, listenId = 0, silences = 0;
const shown = {};                                     // what each field currently displays
class Stop extends Error {}
const ensure = () => { if (!running) throw new Stop(); };

// ---------- small UI helpers ----------
const STATUS = { idle: "Ready", speaking: "Speaking…", listening: "Listening — speak now", thinking: "Thinking…", done: "Done" };
function setState(s) { document.body.dataset.state = s; $("#status").textContent = STATUS[s]; $("#doneTalking").hidden = s !== "listening"; }
function notice(msg) { $("#notice").textContent = msg || ""; }
function addMsg(who, text) {
  const li = document.createElement("li");
  li.className = who;
  li.textContent = text;
  $("#log").append(li);
  li.scrollIntoView({ block: "end" });
}

// The waveform: your real loudness while listening, a gentle motion while Sahay talks.
const bars = [...Array(15)].map(() => $("#wave").appendChild(document.createElement("span")));
let tick = 0;
(function animate() {
  tick += 0.07;
  const st = document.body.dataset.state;
  const real = asrMode() === "wispr";
  bars.forEach((b, i) => {
    const wob = Math.abs(Math.sin(tick * 3 + i * 0.8));
    let h = 0.08;
    if (st === "listening") h = real ? 0.1 + Math.min(1, getLevel() * 8) * (0.35 + 0.65 * wob) : 0.15 + 0.25 * wob;
    else if (st === "speaking") h = 0.2 + 0.5 * Math.abs(Math.sin(tick * 2.2 + i * 0.7));
    else if (st === "thinking") h = 0.1 + 0.5 * Math.max(0, Math.sin(tick * 4 - i * 0.6));
    b.style.setProperty("--h", h.toFixed(3));
  });
  requestAnimationFrame(animate);
})();

// ---------- show the server's form state on the real form ----------
function apply(st, submitted) {
  state = st;
  for (const f of schema) {
    const s = st.fields[f.name];
    const key = s.state + "|" + s.value;
    if (shown[f.name] === key) continue;
    shown[f.name] = key;
    setField(form, f, s.value, s.state === "empty" ? "clear" : s.state === "pending" ? "pending" : "filled");
  }
  highlight(form, schema.find((f) => f.name === st.focus) || null);
  $("#bar").style.width = (st.done / st.total) * 100 + "%";
  $("#count").textContent = `${st.done} of ${st.total} answered`;
  const review = $("#review");
  review.hidden = st.done < st.total;
  if (!review.hidden) {
    review.innerHTML = "";
    for (const f of schema) {
      const li = document.createElement("li");
      li.innerHTML = "<b></b> <span></span>";
      li.querySelector("b").textContent = f.label + ":";
      li.querySelector("span").textContent = st.fields[f.name].value;
      review.append(li);
    }
  }
  if (submitted) { $("#doneRef").textContent = submitted; $("#done").hidden = false; }
}

// ---------- talk & listen ----------
async function say(text) {
  ensure();
  setState("speaking");
  addMsg("bot", text);
  $("#caption").textContent = text;
  await speak(text, lang);
  ensure();
}

// Waits for the user: microphone, OR the typing box, OR the sample button - whichever comes first.
function listen() {
  ensure();
  setState("listening");
  const pendingFields = Object.values(state.fields).some((f) => f.state === "pending");
  const sample = pendingFields || !state.focus ? "yes" : SAMPLES[state.focus];
  $("#sampleBtn").hidden = false;
  $("#sampleBtn").onclick = () => deliver(sample);
  const id = ++listenId;
  return new Promise((resolve) => {
    pending = (text) => { pending = null; $("#sampleBtn").hidden = true; finishListening(true); resolve(text); };
    listenOnce(lang)
      .then((text) => { if (id === listenId && pending) { if (text) { addMsg("you", text); $("#heard").textContent = "“" + text + "”"; } pending(text); } })
      .catch((err) => { notice("Microphone problem: " + err.message + " — you can type below."); if (id === listenId && pending) pending(""); });
  });
}

function deliver(text) {                              // typed text or the sample button
  if (!pending) return;
  addMsg("you", text);
  $("#heard").textContent = "“" + text + "”";
  pending(text);
}

// ---------- the conversation ----------
// OmniVoice loads in the background. If it is still loading, wait for it instead of talking with a missing voice.
async function prepareVoice() {
  let c = await api.config();
  setConfig(c); showConfig(c);
  if (c.tts.status === "loading") {
    setState("thinking");
    $("#caption").textContent = "Loading the OmniVoice engine on your GPU… the first start can take a few minutes.";
    for (let i = 0; i < 400 && c.tts.status === "loading"; i++) {      // waits up to ~10 minutes; "End" cancels
      await new Promise((r) => setTimeout(r, 1500));
      ensure();
      c = await api.config();
      setConfig(c); showConfig(c);
    }
  }
  if (c.tts.status !== "ready" && !(await hasBrowserVoice(lang))) {
    const name = LANGS.find((l) => l.code === lang).sub;
    notice(`This device has no ${name} voice and OmniVoice is not running, so Sahay can only show text. ${c.tts.detail || ""}`);
  }
}

async function begin(code) {
  if (running) return;
  lang = code;
  running = true;
  $("#welcome").hidden = true;
  $("#log").innerHTML = "";
  $("#heard").textContent = $("#caption").textContent = "";
  $("#done").hidden = true;
  resetForm(form);
  Object.keys(shown).forEach((k) => delete shown[k]);
  silences = 0;
  try {
    const micOk = await openMic();                    // asks for permission once, from the user's tap
    if (!micOk) notice("Microphone is blocked - " + (asrMode() === "typing" ? "please type your answers below." : "using browser speech recognition."));
    await prepareVoice();
    schema = extractSchema(form);                     // read the real form
    setState("thinking");
    const first = await api.startSession(schema, lang);
    sid = first.session;
    apply(first.state);
    let reply = first.reply;
    while (true) {
      await say(reply);                               // Sahay speaks
      if (state && $("#done").hidden === false) break;
      const heard = await listen();                   // user speaks (hands-free: starts automatically)
      setState("thinking");
      silences = heard ? 0 : silences + 1;
      if (silences >= 2) notice("Can't hear you? Move closer or type your answer below.");
      else notice("");
      const r = await api.turn(sid, heard ? { text: heard } : { event: "silence" });
      apply(r.state, r.submitted);
      reply = r.reply;
    }
    setState("done");
  } catch (e) {
    if (!(e instanceof Stop)) { console.error(e); notice("Something went wrong: " + e.message); }
  } finally {
    running = false;
    pending = null;
    $("#sampleBtn").hidden = true;
    closeMic();
    if (document.body.dataset.state !== "done") setState("idle");
  }
}

function end() {
  running = false;
  finishListening(true);
  stopSpeaking();
  if (pending) pending("");
  $("#welcome").hidden = false;
}

// ---------- page wiring ----------
const preferred = (navigator.language || "en").slice(0, 2);
for (const l of LANGS) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "lang" + (l.code === preferred ? " suggested" : "");
  b.lang = l.code;
  b.innerHTML = "<strong></strong><small></small>";
  b.querySelector("strong").textContent = l.name;
  b.querySelector("small").textContent = l.sub;
  b.onclick = () => begin(l.code);
  $("#langGrid").append(b);
}
hooks.onProblem = notice;
$("#endBtn").onclick = end;
$("#doneTalking").onclick = () => finishListening(false);
$("#typed").onsubmit = (e) => {
  e.preventDefault();
  const box = $("#typedText");
  if (box.value.trim()) { deliver(box.value.trim()); box.value = ""; }
};
form.onsubmit = async (e) => {                        // the form also works by hand
  e.preventDefault();
  if (!form.reportValidity()) return;
  const { ref } = await api.submit(Object.fromEntries(new FormData(form)));
  $("#doneRef").textContent = ref;
  $("#done").hidden = false;
};

function showConfig(c) {
  setConfig(c);
  const brain = c.llm.length ? c.llm.map((m) => `${m.name} (${m.model})${m.state === "ok" ? " ✓" : m.state === "unchecked" ? "" : " ✗ " + m.detail}`).join(" → ") : "demo rules (no key)";
  const voice = c.tts.status === "ready" ? `OmniVoice (${c.tts.device})` : c.tts.status === "loading" ? "OmniVoice loading… (browser voice meanwhile)" : "browser voice";
  $("#badges").textContent = `Hearing: ${c.asr === "wispr" ? "Wispr Flow" : "browser"} · Brain: ${brain} · Voice: ${voice}`;
  $("#wNote").textContent = c.notes.length ? c.notes.join(" · ") : "";
}
api.config().then((c) => {
  showConfig(c);
  if (c.tts.status === "loading") {                   // keep the badge fresh until the model is loaded
    const timer = setInterval(() => api.config().then((n) => { showConfig(n); if (n.tts.status !== "loading") clearInterval(timer); }), 3000);
  }
});
