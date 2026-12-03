/* global browser, lrtkT, lrtkLoadLang, lrtkApplyI18n, LRTK_LANG */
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

// -1, 0, 1 like a <=> b; null if one is unknown
function compareVersions(a, b) {
  const parse = (v) => {
    const n = String(v || "").match(/\d+/g);
    return n ? [0, 1, 2].map((i) => Number(n[i] || 0)) : null;
  };
  const pa = parse(a);
  const pb = parse(b);
  if (!pa || !pb) return null;
  for (let i = 0; i < 3; i++) if (pa[i] !== pb[i]) return pa[i] < pb[i] ? -1 : 1;
  return 0;
}

function versionHint(server) {
  const own = browser.runtime.getManifest().version;
  const c = compareVersions(own, server);
  const v = $("version");
  v.textContent = lrtkT("server {v}", { v: server || "?" });
  if (c === -1) {
    v.textContent = lrtkT("⚠ extension {own} is outdated (server {server})", { own, server });
    v.title = lrtkT("Install the extension from the server's release.");
    v.classList.add("warn");
  } else if (c === 1) {
    v.textContent = lrtkT("⚠ server {server} is older than the extension", { server });
    v.title = lrtkT("Some fields may stay empty. Update the server.");
    v.classList.add("warn");
  }
}

async function probe() {
  const [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  if (!tab) return false;
  tabId = tab.id;
  // The scripts stay in the page after the first injection (until a
  // reload), so ask them first and only inject when nobody answers.
  const ask = async () => {
    try {
      const r = await browser.tabs.sendMessage(tabId, { cmd: "probe" });
      return r ? !!r.form : null;
    } catch (e) {
      return null;
    }
  };
  let found = await ask();
  if (found !== null) return found;
  for (const file of ["/i18n.js", "/fields.js", "/fill.js"]) {
    try {
      await browser.tabs.executeScript(tabId, { file });
    } catch (e) {
      // already there, or a page extensions may not touch
    }
  }
  found = await ask();
  return !!found;
}

function render() {
  const q = $("search").value.trim().toLowerCase();
  const list = $("list");
  list.textContent = "";
  const shown = devices.filter(
    (d) => !q || String(d.serial || "").toLowerCase().includes(q) || String(d.model || "").toLowerCase().includes(q)
  );
  for (const d of shown) {
    const li = document.createElement("li");
    li.tabIndex = 0;
    const r1 = document.createElement("div");
    r1.className = "row1";
    r1.append(text("span", "model", d.model || lrtkT("unknown model")));
    if (d.labdoo_id) r1.append(text("span", "tag", lrtkT("Labdoo ID {id}", { id: String(Number(d.labdoo_id)) })));
    if (d.wiped === true) r1.append(text("span", "tag good", lrtkT("wiped")));
    else if (d.wiped === false) r1.append(text("span", "tag bad", lrtkT(d.wipe_stopped ? "wipe stopped" : "wipe failed")));
    const r2 = document.createElement("div");
    r2.className = "row2";
    r2.append(text("span", "", d.serial));
    r2.append(text("span", "", [d.tests && lrtkT("{tests} passed", { tests: d.tests }), d.added].filter(Boolean).join(" · ")));
    li.append(r1, r2);
    if (!onForm) li.classList.add("busy");
    li.onclick = () => fill(d, li);
    li.onkeydown = (e) => e.key === "Enter" && fill(d, li);
    list.append(li);
  }
  if (!onForm) return;
  if (!devices.length) message(lrtkT("No laptops in the database yet."));
  else if (!shown.length) message(lrtkT("No match."));
  else message("");
}

async function fill(device, li) {
  if (!onForm) return;
  for (const x of document.querySelectorAll("#list li")) x.classList.add("busy");
  const res = $("results");
  res.hidden = false;
  res.textContent = lrtkT("Filling in {serial}…", { serial: device.serial });
  const { defaults = {} } = await browser.storage.local.get("defaults");
  let r;
  try {
    r = await browser.tabs.sendMessage(tabId, { cmd: "fill", device, defaults, lang: LRTK_LANG });
  } catch (e) {
    r = { ok: false, error: String(e) };
  }
  for (const x of document.querySelectorAll("#list li")) x.classList.remove("busy");
  res.textContent = "";
  if (!r || !r.ok) {
    res.append(text("div", "bad", (r && r.error) || lrtkT("Filling failed.")));
    return;
  }
  // saved.js stores the Labdoo ID in the server once the site shows the new dootronic
  await browser.storage.local.set({ pending: { serial: device.serial, time: Date.now() } });
  const bad = r.results.filter((x) => x.state === "fail");
  res.append(
    text(
      "div",
      bad.length ? "bad" : "good",
      bad.length
        ? lrtkT("{serial}: check {n} field(s)", { serial: device.serial, n: bad.length })
        : lrtkT("{serial}: form filled", { serial: device.serial })
    )
  );
  for (const x of r.results) {
    if (x.state === "skip") continue;
    const line = text("div", x.state === "fail" ? "bad" : "", `${x.state === "fail" ? "✘" : "✔"} ${x.label}: ${x.msg}`);
    line.title = line.textContent;
    res.append(line);
  }
  li.scrollIntoView({ block: "nearest" });
}

async function saveDefaults() {
  const res = $("results");
  res.hidden = false;
  res.textContent = "";
  try {
    const values = await browser.tabs.sendMessage(tabId, { cmd: "read" });
    const { defaults = {} } = await browser.storage.local.get("defaults");
    await browser.storage.local.set({ defaults: { ...defaults, ...values } });
    res.append(text("div", "good", lrtkT("Saved as defaults.")));
  } catch (e) {
    res.append(text("div", "bad", lrtkT("Could not read the form: {error}", { error: e.message || e })));
  }
}

async function init() {
  await lrtkLoadLang();
  lrtkApplyI18n();
  $("defaults").onclick = () => browser.runtime.openOptionsPage().then(() => window.close());
  $("save").onclick = saveDefaults;
  $("search").oninput = render;

  onForm = await probe();
  $("save").disabled = !onForm;
  if (!onForm) {
    message(lrtkT("Open the "), [lrtkT("“Create Dootronic” page"), FORM_URL], lrtkT(" first."));
  }

  let r;
  try {
    r = await browser.runtime.sendNativeMessage(HOST, { cmd: "list" });
  } catch (e) {
    message(
      lrtkT("No laptop data. Start the Labdoo RTK server once on this computer, then restart Firefox."),
      [String(e.message || e), null, "muted"]
    );
    return;
  }
  if (!r || !r.ok) {
    message([String((r && r.error) || lrtkT("The helper gave no answer.")), null, "bad"]);
    return;
  }
  versionHint(r.version);
  // tolerate entries from other helper versions: keep what has a serial
  devices = (Array.isArray(r.devices) ? r.devices : []).filter((d) => d && d.serial);
  render();
  $("search").focus();
}

init();
