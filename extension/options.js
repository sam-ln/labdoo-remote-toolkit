/* global browser, LRTK_DEFAULT_FIELDS, LRTK_CHOICES, LRTK_CHOICES_DE, LRTK_LANG, lrtkT, lrtkLabel, lrtkLoadLang, lrtkApplyI18n */
const form = document.getElementById("form");
const state = document.getElementById("state");

function control(f) {
  let el;
  if (f.choices) {
    el = document.createElement("select");
    el.append(new Option(lrtkT("(leave as is)"), ""));
    const choices = LRTK_LANG === "de" ? LRTK_CHOICES_DE : LRTK_CHOICES;
    for (const [value, label] of choices[f.choices]) el.append(new Option(label, value));
  } else if (f.type === "checkbox") {
    el = document.createElement("select");
    el.append(new Option(lrtkT("(leave as is)"), ""), new Option(lrtkT("yes"), "yes"), new Option(lrtkT("no"), "no"));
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
  if (f.type === "ac") return lrtkT(f.multi ? "Search field, one entry per line" : "Search field");
  if (f.multi) return lrtkT("One per line");
  if (f.key === "province") return lrtkT("Code or name, e.g. “BW” or “Baden-Württemberg”");
  if (f.key === "technical_notes") return lrtkT("“Data has been securely wiped.” is added for wiped laptops");
  return "";
}

function build(values) {
  form.textContent = "";
  for (const f of LRTK_DEFAULT_FIELDS) {
    const row = document.createElement("div");
    row.className = "field";
    const label = document.createElement("label");
    label.htmlFor = "f-" + f.key;
    label.textContent = lrtkLabel(f);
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

function current() {
  const values = {};
  for (const f of LRTK_DEFAULT_FIELDS) values[f.key] = form.elements[f.key] ? form.elements[f.key].value.trim() : "";
  return values;
}

async function load() {
  await lrtkLoadLang();
  lrtkApplyI18n();
  const { defaults = {}, language = "", photoNoAsk = false } = await browser.storage.local.get(["defaults", "language", "photoNoAsk"]);
  document.getElementById("language").value = language;
  document.getElementById("photo-ask").checked = !photoNoAsk;
  build(defaults);
}

// The language applies at once; values typed but not saved stay
document.getElementById("language").onchange = async (e) => {
  const values = current();
  await browser.storage.local.set({ language: e.target.value });
  await lrtkLoadLang();
  lrtkApplyI18n();
  build(values);
};

// applies at once, like the "Don't ask again" box in the popup
document.getElementById("photo-ask").onchange = (e) => browser.storage.local.set({ photoNoAsk: !e.target.checked });

document.getElementById("store").onclick = async () => {
  await browser.storage.local.set({ defaults: current() });
  state.textContent = lrtkT("Saved.");
  setTimeout(() => (state.textContent = ""), 2000);
};

document.getElementById("clear").onclick = () => {
  if (confirm(lrtkT("Clear all default values?"))) build({});
};

browser.storage.onChanged.addListener((changes) => {
  if (changes.defaults && !state.textContent) build(changes.defaults.newValue || {});
});

load();
