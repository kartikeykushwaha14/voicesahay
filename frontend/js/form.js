// Everything that touches the form on the page.
// extractSchema() is the "AI reads the form" step: it walks the real HTML and describes every field.

export function extractSchema(form) {
  const fields = [];
  const seen = new Set();
  for (const el of form.querySelectorAll("input, select, textarea")) {
    if (!el.name || seen.has(el.name)) continue;
    seen.add(el.name);
    const type = el.tagName === "SELECT" ? "select" : el.tagName === "TEXTAREA" ? "textarea" : el.type;
    const f = {
      name: el.name, label: labelOf(form, el), type, required: el.required,
      pattern: el.getAttribute("pattern"), min: el.getAttribute("min"), max: el.getAttribute("max"),
      minlength: el.getAttribute("minlength"),
    };
    if (type === "select") {
      f.options = [...el.options].filter((o) => o.textContent.trim() && o.index > 0).map((o) => option(o, o.value || o.textContent));
    } else if (type === "radio") {
      f.options = [...form.querySelectorAll(`input[name="${el.name}"]`)].map((r) => option(r, r.value));
    }
    fields.push(f);
  }
  return fields;
}

function option(el, value) {
  const aliases = (el.dataset.aliases || "").split(",").map((s) => s.trim()).filter(Boolean);
  return { value: value.trim(), label: value.trim(), aliases };
}

function labelOf(form, el) {
  const node = el.type === "radio" ? el.closest("fieldset").querySelector("legend") : form.querySelector(`label[for="${el.id}"]`);
  const copy = node.cloneNode(true);
  copy.querySelectorAll(".req").forEach((n) => n.remove());   // drop the red asterisk
  return copy.textContent.trim();
}

// state: "pending" (yellow preview, not confirmed yet), "filled" (green, confirmed), "clear"
export function setField(form, f, value, state) {
  const els = [...form.querySelectorAll(`[name="${f.name}"]`)];
  if (f.type === "radio") els.forEach((r) => { r.checked = state !== "clear" && r.value === value; });
  else els[0].value = state === "clear" ? "" : value;
  els[0].dispatchEvent(new Event("input", { bubbles: true }));
  els[0].dispatchEvent(new Event("change", { bubbles: true }));
  const box = els[0].closest(".field");
  box.classList.toggle("pending", state === "pending");
  box.classList.toggle("filled", state === "filled");
}

export function highlight(form, f) {
  form.querySelectorAll(".field").forEach((b) => b.classList.remove("active"));
  if (!f) return;
  const box = form.querySelector(`[name="${f.name}"]`).closest(".field");
  box.classList.add("active");
  box.scrollIntoView({ block: "center", behavior: "smooth" });
}

export function resetForm(form) {
  form.reset();
  form.querySelectorAll(".field").forEach((b) => b.classList.remove("active", "pending", "filled"));
}
