/* global browser */
const HOST = "labdoo_rtk";
const FORM_URL = "https://platform.labdoo.org/de/node/add/laptop";
const $ = (id) => document.getElementById(id);

let tabId = null;
let onForm = false;
let devices = [];

// parts: strings, or [text, href] for a link, or [text, null, cls] for styled text
function message(...parts) {
  const m = $("message");
  m.textContent = "";
  for (const p of parts) {
    if (typeof p === "string") m.append(p);
    else if (p[1]) {
      const a = document.createElement("a");
      a.href = p[1];
      a.target = "_blank";
      a.textContent = p[0];
      m.append(a);
    } else m.append(text("div", p[2] || "", p[0]));
  }
  m.hidden = !m.textContent;
}

function text(tag, cls, value) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  e.textContent = value;
  return e;
}

async function probe() {
  const [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  tabId = tab.id;
  try {
    await browser.tabs.executeScript(tabId, { file: "/fields.js" });
    await browser.tabs.executeScript(tabId, { file: "/fill.js" });
    const r = await browser.tabs.sendMessage(tabId, { cmd: "probe" });
    return r && r.form;
  } catch (e) {
    return false;
  }
}

function render() {
  const q = $("search").value.trim().toLowerCase();
  const list = $("list");
  list.textContent = "";
  const shown = devices.filter((d) => !q || d.serial.toLowerCase().includes(q) || d.model.toLowerCase().includes(q));
  for (const d of shown) {
    const li = document.createElement("li");
    li.tabIndex = 0;
    const r1 = document.createElement("div");
    r1.className = "row1";
    r1.append(text("span", "serial", d.serial));
    if (d.wiped === true) r1.append(text("span", "tag good", "wiped"));
    else if (d.wiped === false) r1.append(text("span", "tag bad", "wipe failed"));
    const r2 = document.createElement("div");
    r2.className = "row2";
    r2.append(text("span", "", d.model || "unknown model"));
    r2.append(text("span", "", [d.tests && `${d.tests} passed`, d.added].filter(Boolean).join(" · ")));
    li.append(r1, r2);
    if (!onForm) li.classList.add("busy");
    li.onclick = () => fill(d, li);
    li.onkeydown = (e) => e.key === "Enter" && fill(d, li);
    list.append(li);
  }
  if (!onForm) return;
  if (!devices.length) message("No laptops in the database yet.");
  else if (!shown.length) message("No match.");
  else message("");
}

async function fill(device, li) {
  if (!onForm) return;
  for (const x of document.querySelectorAll("#list li")) x.classList.add("busy");
  const res = $("results");
  res.hidden = false;
  res.textContent = `Filling the form for ${device.serial}…`;
  const { defaults = {} } = await browser.storage.local.get("defaults");
  let r;
  try {
    r = await browser.tabs.sendMessage(tabId, { cmd: "fill", device, defaults });
  } catch (e) {
    r = { ok: false, error: String(e) };
  }
  for (const x of document.querySelectorAll("#list li")) x.classList.remove("busy");
  res.textContent = "";
  if (!r || !r.ok) {
    res.append(text("div", "bad", (r && r.error) || "Filling failed."));
    return;
  }
  const bad = r.results.filter((x) => x.state === "fail");
  res.append(text("div", bad.length ? "bad" : "good", bad.length ? `${device.serial}: check ${bad.length} field(s)` : `${device.serial}: form filled`));
  for (const x of r.results) {
    if (x.state === "skip") continue;
    const line = text("div", x.state === "fail" ? "bad" : "", `${x.state === "fail" ? "✘" : "✔"} ${x.label}: ${x.msg}`);
    line.title = line.textContent;
    res.append(line);
  }
  li.scrollIntoView({ block: "nearest" });
}

async function saveDefaults() {
  const values = await browser.tabs.sendMessage(tabId, { cmd: "read" });
  const { defaults = {} } = await browser.storage.local.get("defaults");
  await browser.storage.local.set({ defaults: { ...defaults, ...values } });
  const res = $("results");
  res.hidden = false;
  res.textContent = "";
  res.append(text("div", "good", "The values of this form are now the defaults."));
}

async function init() {
  $("defaults").onclick = () => browser.runtime.openOptionsPage().then(() => window.close());
  $("save").onclick = saveDefaults;
  $("search").oninput = render;

  onForm = await probe();
  $("save").disabled = !onForm;
  if (!onForm) {
    message("Open the ", ["Labdoo “Dootronic erstellen” page", FORM_URL], " first, then click the button again.");
  }

  let r;
  try {
    r = await browser.runtime.sendNativeMessage(HOST, { cmd: "list" });
  } catch (e) {
    message(
      "The laptop data cannot be read. Start the Labdoo Remote Toolkit server once on this computer; " +
        "it installs the helper Firefox needs. Then restart Firefox.",
      [String(e.message || e), null, "muted"]
    );
    return;
  }
  if (!r.ok) {
    message([String(r.error), null, "bad"]);
    return;
  }
  $("version").textContent = `server ${r.version}`;
  devices = r.devices;
  render();
  $("search").focus();
}

init();
