// Microphone + speaker.
//  Hearing : Wispr Flow (via our backend) when WISPR_API_KEY is set, else the browser's recognizer, else typing.
//  Speaking: OmniVoice (via our backend) when its model is loaded, else the browser's built-in voice.
import { api } from "./api.js";

const LOCALES = { hi: "hi-IN", mr: "mr-IN", gu: "gu-IN", ta: "ta-IN", te: "te-IN", bn: "bn-IN", en: "en-IN" };
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let config = { asr: "browser", tts: { status: "disabled" } };
let stream = null, ctx = null, analyser = null, samples = null;
let audioEl = null, stopPlay = null, speakToken = 0, current = null, lastRefresh = 0;

export const setConfig = (c) => { config = c; };
export const hooks = { onProblem: () => {} };       // main.js shows these messages to the user

// Chrome fills speechSynthesis.getVoices() LATE. Reading it too early gave an empty list -> no Hindi voice -> silence.
let voicesPromise = null;
function loadVoices() {
  if (!("speechSynthesis" in window)) return Promise.resolve([]);
  voicesPromise ||= new Promise((resolve) => {
    if (speechSynthesis.getVoices().length) return resolve(speechSynthesis.getVoices());
    speechSynthesis.addEventListener("voiceschanged", () => resolve(speechSynthesis.getVoices()), { once: true });
    setTimeout(() => resolve(speechSynthesis.getVoices()), 1500);
  });
  return voicesPromise;
}
const voiceFor = (voices, lang) => voices.find((v) => v.lang.replace("_", "-").toLowerCase().startsWith(lang));
export async function hasBrowserVoice(lang) { return !!voiceFor(await loadVoices(), lang); }
export const asrMode = () => (config.asr === "wispr" ? "wispr" : SR ? "browser" : "typing");

// ---------------- microphone (kept open for the whole conversation) ----------------
export async function openMic() {
  if (config.asr !== "wispr") return true;          // the browser recognizer manages its own microphone
  if (stream) return true;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    ctx = new AudioContext();
    analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(analyser);
    samples = new Uint8Array(analyser.fftSize);
    return true;
  } catch (e) {
    config.asr = "browser";                          // permission denied -> try the browser recognizer / typing
    return false;
  }
}

export function closeMic() {
  if (stream) stream.getTracks().forEach((t) => t.stop());
  if (ctx) ctx.close();
  stream = ctx = analyser = null;
}

export function getLevel() {                        // 0..1 loudness, used for the waveform
  if (!analyser) return 0;
  analyser.getByteTimeDomainData(samples);
  let sum = 0;
  for (const v of samples) { const x = (v - 128) / 128; sum += x * x; }
  return Math.sqrt(sum / samples.length);
}

// ---------------- speaking ----------------
export async function speak(text, lang) {
  stopSpeaking();
  const token = ++speakToken;
  const parts = splitSentences(text);
  let i = 0;
  if (config.tts.status === "ready") {
    try {
      let next = api.tts(parts[0], lang);
      for (; i < parts.length; i++) {
        const blob = await next;
        if (i + 1 < parts.length) next = api.tts(parts[i + 1], lang);   // fetch sentence i+1 while i plays
        if (token !== speakToken) return;
        await playBlob(blob);
        if (token !== speakToken) return;
      }
      return;
    } catch (e) {
      console.warn("OmniVoice failed, using browser voice:", e.message);
      hooks.onProblem("OmniVoice error: " + e.message + " (see the server terminal). Using the browser voice.");
    }
  } else if (config.tts.status === "loading" && Date.now() - lastRefresh > 4000) {
    lastRefresh = Date.now();
    api.config().then((c) => { config.tts = c.tts; }).catch(() => {});   // model may be ready by the next sentence
  }
  if (token === speakToken) await browserSpeak(parts.slice(i).join(" "), lang);
}

export function stopSpeaking() {
  speakToken++;
  if (stopPlay) stopPlay();
  if ("speechSynthesis" in window) speechSynthesis.cancel();
}

// Short pieces play sooner: "Hello. How are you?" -> two sentences.
function splitSentences(text) {
  const raw = text.match(/[^.?!।]+[.?!।]*\s*/g) || [text];
  const out = [];
  for (const piece of raw) {
    if (out.length && out[out.length - 1].length < 24) out[out.length - 1] += piece;
    else out.push(piece);
  }
  return out.map((s) => s.trim()).filter(Boolean);
}

function playBlob(blob) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(blob);
    const a = new Audio(url);
    audioEl = a;
    const done = () => { URL.revokeObjectURL(url); stopPlay = null; resolve(); };
    stopPlay = () => { a.pause(); done(); };
    a.onended = a.onerror = done;
    a.play().catch(done);
  });
}

async function browserSpeak(text, lang) {
  if (!("speechSynthesis" in window) || !text) return;
  const voice = voiceFor(await loadVoices(), lang);
  if (!voice) return;                                 // this device has no voice for the language -> captions only
  await new Promise((resolve) => {
    const u = new SpeechSynthesisUtterance(text);
    u.lang = voice.lang;
    u.voice = voice;
    u.rate = 0.9;
    u.onend = u.onerror = () => resolve();
    speechSynthesis.speak(u);
    setTimeout(resolve, text.length * 130 + 4000);    // safety: some browsers never fire onend
  });
}

// ---------------- hearing ----------------
// listenOnce() resolves with the text, or "" if nothing (or only noise) was heard.
export function listenOnce(lang) {
  current = { stop: false, cancel: false, rec: null };
  const mode = asrMode();
  if (mode === "wispr") return wisprListen(lang, current);
  if (mode === "browser") return browserListen(lang, current);
  return new Promise(() => {});                       // no speech support: the user types instead
}

// cancel = true throws the recording away; false = "I'm done talking, use what you heard"
export function finishListening(cancel = false) {
  if (!current) return;
  current.stop = true;
  current.cancel = cancel;
  if (current.rec && current.rec.stop) { try { current.rec.stop(); } catch (e) { /* already stopped */ } }
}

function browserListen(lang, me) {
  return new Promise((resolve) => {
    const rec = new SR();
    me.rec = rec;
    rec.lang = LOCALES[lang];
    let text = "";
    rec.onresult = (e) => { text = e.results[0][0].transcript; };
    rec.onend = () => resolve(me.cancel ? "" : text);
    rec.onerror = () => {};
    rec.start();
  });
}

async function wisprListen(lang, me) {
  if (!stream && !(await openMic())) throw new Error("microphone permission was denied");
  const rec = new MediaRecorder(stream);
  const chunks = [];
  rec.ondataavailable = (e) => chunks.push(e.data);
  const stopped = new Promise((r) => { rec.onstop = r; });
  rec.start();

  const t0 = Date.now();
  let floor = 0, voiceMs = 0, spokeAt = 0, lastVoice = 0;
  await new Promise((resolve) => {
    const timer = setInterval(() => {
      const level = getLevel(), now = Date.now();
      if (now - t0 < 350) { floor = Math.max(floor, level); return; }     // learn the background noise first
      if (level > Math.max(0.035, floor * 2.5)) { voiceMs += 80; spokeAt = spokeAt || now; lastVoice = now; }
      const quiet = now - (lastVoice || t0);
      // stop: tapped "done" | 1.5 s of silence after speech | nobody spoke for 9 s | 25 s maximum
      if (me.stop || (spokeAt && quiet > 1500) || (!spokeAt && now - t0 > 9000) || now - t0 > 25000) {
        clearInterval(timer);
        resolve();
      }
    }, 80);
  });
  if (rec.state === "recording") rec.stop();
  await stopped;
  if (me.cancel || voiceMs < 240) return "";          // silence or a short noise burst -> assistant asks again
  const wav = await toWav16k(new Blob(chunks));
  const result = await api.transcribe(await toBase64(wav), lang);
  return (result.text || "").trim();
}

// Wispr wants 16 kHz WAV; the browser records webm, so convert.
async function toWav16k(blob) {
  const tmp = new AudioContext();
  const decoded = await tmp.decodeAudioData(await blob.arrayBuffer());
  tmp.close();
  const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * 16000), 16000);
  const src = offline.createBufferSource();
  src.buffer = decoded;
  src.connect(offline.destination);
  src.start();
  return encodeWav((await offline.startRendering()).getChannelData(0), 16000);
}

function encodeWav(samples, rate) {
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVEfmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, samples.length * 2, true);
  samples.forEach((s, i) => { const x = Math.max(-1, Math.min(1, s)); v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true); });
  return new Blob([buf], { type: "audio/wav" });
}

function toBase64(blob) {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result.split(",")[1]);
    r.readAsDataURL(blob);
  });
}
