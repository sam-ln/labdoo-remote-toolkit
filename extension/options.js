/* global browser, LRTK_DEFAULT_FIELDS, LRTK_CHOICES */
const form = document.getElementById("form");
const state = document.getElementById("state");

function control(f) {
  let el;
  if (f.choices) {
    el = document.createElement("select");
    el.append(new Option("(leave as is)", ""));
    for (const [value, label] of LRTK_CHOICES[f.choices]) el.append(new Option(label, value));
  } else if (f.type === "checkbox") {
    el = document.createElement("select");
    el.append(new Option("(leave as is)", ""), new Option("yes", "yes"), new Option("no", "no"));
  } else if (f.type === "textarea" || f.multi) {
    el = document.createElement("textarea");
  } else {
    el = document.createElement("input");
    el.type = "text";
  }
  el.id = "f-" + f.key;
  el.name = f.key;
  return el;
}

function hint(f) {
  if (f.type === "ac") return f.multi ? "Search field, one entry per line" : "Search field";
  if (f.multi) return "One per line";
  if (f.key === "province") return "Code or name, e.g. “BW” or “Baden-Württemberg”";
  if (f.key === "technical_notes") return "“Data has been securely wiped.” is added for wiped laptops";
  return "";
}

function build(values) {
  form.textContent = "";
  for (const f of LRTK_DEFAULT_FIELDS) {
    const row = document.createElement("div");
    row.className = "field";
    const label = document.createElement("label");
    label.htmlFor = "f-" + f.key;
    label.textContent = f.label;
    const cell = document.createElement("div");
    const el = control(f);
    const v = values[f.key] || "";
    if (el.tagName === "SELECT" && v && !Array.from(el.options).some((o) => o.value === v)) el.append(new Option(v, v));
    el.value = v;
    cell.append(el);
    const h = hint(f);
    if (h) {
      const d = document.createElement("div");
      d.className = "hint";
      d.textContent = h;
      cell.append(d);
    }
    row.append(label, cell);
    form.append(row);
  }
}

async function load() {
  const { defaults = {} } = await browser.storage.local.get("defaults");
  build(defaults);
}

document.getElementById("store").onclick = async () => {
  const values = {};
  for (const f of LRTK_DEFAULT_FIELDS) values[f.key] = form.elements[f.key].value.trim();
  await browser.storage.local.set({ defaults: values });
  state.textContent = "Saved.";
  setTimeout(() => (state.textContent = ""), 2000);
};

document.getElementById("clear").onclick = () => {
  if (confirm("Clear all default values?")) build({});
};

browser.storage.onChanged.addListener((changes) => {
  if (changes.defaults && !state.textContent) build(changes.defaults.newValue || {});
});

load();
