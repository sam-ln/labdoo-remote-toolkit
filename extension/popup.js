/* global browser, lrtkT, lrtkLoadLang, lrtkApplyI18n, LRTK_LANG */
const HOST = "labdoo_rtk";
const FORM_URL = "https://platform.labdoo.org/de/node/add/laptop";
const $ = (id) => document.getElementById(id);

let tabId = null;
let onForm = false;
let devices = [];
let loaded = false; // the list came from the helper (not only from the cache)
let listError = null; // message parts when the helper failed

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
  for (const file of ["/i18n.js", "/fields.js", "/fill.js", "/photo.js"]) {
    try {
      await browser.tabs.executeScript(tabId, { file });
    } catch (e) {
      // already there, or a page extensions may not touch
    }
  }
  found = await ask();
  return !!found;
}

let ready = false; // the first tab is shown; before that no messages

function render() {
  const messages = ready && !$("page-data").hidden;
  if (messages) dataMessage();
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
    r2.append(text("span", "", [d.tests && lrtkT("{tests} passed", { tests: d.tests }), d.added].filter(Boolean).join(" - ")));
    li.append(r1, r2);
    if (!onForm) li.classList.add("busy");
    li.onclick = () => fill(d);
    li.onkeydown = (e) => e.key === "Enter" && fill(d);
    list.append(li);
  }
  if (!messages || !onForm || listError) return;
  if (!devices.length && loaded) message(lrtkT("No laptops in the database yet."));
  else if (devices.length && !shown.length) message(lrtkT("No match."));
}

// the message on the data tab: no form, helper error, or nothing
function dataMessage() {
  if (listError) message(...listError);
  else if (!onForm) message(lrtkT("Open the "), [lrtkT("“Create Dootronic” page"), FORM_URL], lrtkT(" first."));
  else message("");
}

// ------------------------------------------------------------ tabs

function switchTab(name) {
  ready = true;
  const photo = name === "photo";
  $("tab-data").classList.toggle("active", !photo);
  $("tab-photo").classList.toggle("active", photo);
  $("tab-data").setAttribute("aria-selected", String(!photo));
  $("tab-photo").setAttribute("aria-selected", String(photo));
  show("page-data", !photo);
  show("page-photo", photo);
  message("");
  if (photo) openPhoto();
  else {
    render();
    $("search").focus();
  }
}

async function fill(device) {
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
  // the result is shown on the page (fill.js), so the popup gets out of the way
  window.close();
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

// ------------------------------------------------------------ photos

function show(id, on) {
  $(id).hidden = !on;
}

function photoTargetText(t) {
  t = t || {};
  if (t.state === "no_form") return lrtkT("No form open: the phone waits for “Create Dootronic” or an edit page.");
  return [t.model, t.serial].filter(Boolean).join(" - ") || lrtkT("the laptop in this form (model not filled in yet)");
}

let addressIndex = 0; // the network chosen in "Switch network"

// spinner in the place of the QR code while the web server starts
function photoWaiting(on) {
  show("photo-wait", on);
  show("photo-qr", !on);
  if (on) {
    show("photo-link", false);
    show("photo-network", false);
  }
}

function showQr(st, index = addressIndex) {
  if (index >= st.urls.length) index = 0;
  addressIndex = index;
  show("photo-ask", false);
  show("photo-run", true);
  $("photo-model").textContent = photoTargetText(st.target);
  show("photo-qr-box", true);
  const qr = $("photo-qr");
  if (qr.getAttribute("src") !== st.qr[index]) {
    // keep the spinner until the picture is drawn
    qr.onload = () => photoWaiting(false);
    qr.src = st.qr[index];
    if (qr.complete && qr.naturalWidth) photoWaiting(false);
  } else {
    photoWaiting(false);
  }
  show("photo-link", true);
  $("photo-url").href = st.urls[index];
  $("photo-url").textContent = st.urls[index];
  // several networks: choose the one the phone is in
  const select = $("photo-address");
  select.textContent = "";
  st.urls.forEach((u, i) => {
    const o = document.createElement("option");
    o.value = String(i);
    o.textContent = new URL(u).hostname;
    o.selected = i === index;
    select.append(o);
  });
  select.onchange = () => showQr(st, Number(select.value));
  show("photo-network", st.urls.length > 1);
  const state = $("photo-state");
  state.textContent = "";
  state.className = "";
  if (st.last && st.last.ok) {
    state.textContent = lrtkT("Picture added to the form.");
    state.className = "good";
  } else if (st.last) {
    state.textContent = st.last.error;
    state.className = "bad";
  }
}

// refresh: the server runs already; only update the laptop shown on the phone
async function startPhoto(refresh = false) {
  show("photo-ask", false);
  const state = $("photo-state");
  let info;
  try {
    info = await browser.tabs.sendMessage(tabId, { cmd: "photo_info" });
  } catch (e) {
    info = null;
  }
  if (!info || !info.form) {
    message([lrtkT("Open the “Create Dootronic” page or the edit page of a dootronic first."), null, "bad"]);
    show("photo-run", false);
    return;
  }
  if (!info.slot && !refresh) {
    message([lrtkT("The form has no free image field. Remove the picture that is there first."), null, "bad"]);
    show("photo-run", false);
    return;
  }
  show("photo-run", true);
  $("photo-model").textContent = photoTargetText(info.target);
  if (!refresh) {
    state.textContent = lrtkT("Starting the web server…");
    state.className = "";
    photoWaiting(true);
  }
  let r;
  try {
    r = await browser.runtime.sendMessage({ cmd: "photo_start", tabId, target: info.target, lang: LRTK_LANG });
  } catch (e) {
    r = { ok: false, error: e.message || String(e) };
  }
  if (!r || !r.ok) {
    show("photo-wait", false);
    show("photo-qr-box", false);
    state.textContent = lrtkT("Could not start the web server: {error}", { error: (r && r.error) || "?" });
    state.className = "bad";
    return;
  }
  showQr(r);
}

async function askPhoto() {
  const { photoNoAsk } = await browser.storage.local.get("photoNoAsk");
  if (photoNoAsk) return startPhoto();
  show("photo-run", false);
  show("photo-ask", true);
  $("photo-noask").checked = false;
  $("photo-ok").focus();
}

// the photo tab opened: the running server, or start it (after asking)
async function openPhoto() {
  const st = await browser.runtime.sendMessage({ cmd: "photo_status" }).catch(() => null);
  if (st && st.running) {
    showQr(st);
    if (onForm) startPhoto(true);
    return;
  }
  show("photo-run", false);
  if (!onForm) {
    show("photo-ask", false);
    message(lrtkT("Open the "), [lrtkT("“Create Dootronic” page"), FORM_URL], lrtkT(" first."));
    return;
  }
  askPhoto();
}

async function initPhoto() {
  $("photo-ok").onclick = async () => {
    if ($("photo-noask").checked) await browser.storage.local.set({ photoNoAsk: true });
    startPhoto();
  };
  $("photo-stop").onclick = async () => {
    await browser.runtime.sendMessage({ cmd: "photo_stop" });
    show("photo-run", false);
    switchTab("data");
  };
  // still running: open on the photo tab
  const st = await browser.runtime.sendMessage({ cmd: "photo_status" }).catch(() => null);
  return !!(st && st.running);
}

// tolerate entries from other helper versions: keep what has a serial
function validDevices(list) {
  return (Array.isArray(list) ? list : []).filter((d) => d && d.serial);
}

async function loadDevices() {
  // the last list at once, so the popup does not start empty
  const { deviceCache } = await browser.storage.local.get("deviceCache").catch(() => ({}));
  if (deviceCache && !loaded) {
    devices = validDevices(deviceCache.devices);
    if (deviceCache.version) versionHint(deviceCache.version);
    render();
  }
  show("loading", true);
  let r;
  try {
    r = await browser.runtime.sendNativeMessage(HOST, { cmd: "list" });
  } catch (e) {
    r = { error: e };
  }
  show("loading", false);
  if (!r || !r.ok) {
    listError = r && r.error instanceof Error
      ? [lrtkT("No laptop data. Start the Labdoo RTK server once on this computer, then restart Firefox."),
          [String(r.error.message || r.error), null, "muted"]]
      : [[String((r && r.error) || lrtkT("The helper gave no answer.")), null, "bad"]];
    render();
    return;
  }
  loaded = true;
  listError = null;
  versionHint(r.version);
  devices = validDevices(r.devices);
  render();
  await browser.storage.local.set({ deviceCache: { devices, version: r.version, time: Date.now() } }).catch(() => null);
}

async function init() {
  await lrtkLoadLang();
  lrtkApplyI18n();
  $("defaults").onclick = () => browser.runtime.openOptionsPage().then(() => window.close());
  $("save").onclick = saveDefaults;
  $("search").oninput = render;
  $("tab-data").onclick = () => switchTab("data");
  $("tab-photo").onclick = () => switchTab("photo");

  const devicesLoaded = loadDevices();
  onForm = await probe();
  $("save").disabled = !onForm;
  const photoRunning = await initPhoto();
  switchTab(photoRunning ? "photo" : "data");
  await devicesLoaded;
}

init();
