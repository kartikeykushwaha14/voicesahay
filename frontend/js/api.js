// Tiny helpers that talk to our own backend (/api/*). The browser never sees any API key.
async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).error || msg; } catch (e) { /* not json */ }
    const err = new Error(msg);
    err.status = r.status;
    throw err;
  }
  return r;
}

export const api = {
  config: () => fetch("/api/config").then((r) => r.json()),
  startSession: (fields, language) => post("/api/session", { fields, language }).then((r) => r.json()),
  turn: (sid, body) => post(`/api/session/${sid}/turn`, body).then((r) => r.json()),
  transcribe: (audio, language) => post("/api/transcribe", { audio, language }).then((r) => r.json()),
  tts: (text, language) => post("/api/tts", { text, language }).then((r) => r.blob()),
  submit: (data) => post("/api/submit", { data }).then((r) => r.json()),
};
