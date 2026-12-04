/* global browser */
// Passes messages from the content scripts to the server's helper
// program: the Labdoo ID that saved.js found on a dootronic's page, and
// the laptop that autofill.js should fill in ("Tag on labdoo.org").
//
// Photos from a phone: the popup asks for the photo web server, which
// runs in the helper while this page holds a connection to it (so this
// page is persistent). It follows the form in the active tab. Pictures
// arrive as events (in parts, a message from the helper is limited to
// 1 MB) and go into the image field of the form in the tab they were
// taken for.
const HOST = "labdoo_rtk";

browser.runtime.onMessage.addListener((msg, sender) => {
  if (!msg) return undefined;
  if (typeof msg.cmd === "string" && msg.cmd.startsWith("photo_")) return photoCommand(msg, sender);
  let out;
  if (msg.cmd === "set_labdoo_id") out = { cmd: "set_labdoo_id", serial: msg.serial, id: msg.id, status: msg.status };
  else if (msg.cmd === "take_fill") out = { cmd: "take_fill" };
  else return undefined;
  return browser.runtime.sendNativeMessage(HOST, out).catch((e) => ({ ok: false, error: String(e.message || e) }));
});

// ------------------------------------------------------------ photos

// {port, tabId, urls, qr, target, pending: {re: resolve}, parts: {id: [..]}, last}
let photo = null;
let nextRe = 1;

function ask(msg) {
  return new Promise((resolve) => {
    const re = nextRe++;
    photo.pending[re] = resolve;
    try {
      photo.port.postMessage({ ...msg, re });
    } catch (e) {
      delete photo.pending[re];
      resolve({ ok: false, error: String(e.message || e) });
    }
  });
}

function stopPhoto() {
  if (!photo) return;
  const p = photo;
  photo = null;
  for (const resolve of Object.values(p.pending)) resolve({ ok: false, error: "stopped" });
  try {
    p.port.disconnect();
  } catch (e) {
    /* already gone */
  }
}

function status() {
  if (!photo || !photo.urls) return { running: false };
  return { running: true, tabId: photo.tabId, urls: photo.urls, qr: photo.qr, target: photo.target, last: photo.last };
}

function connect() {
  const port = browser.runtime.connectNative(HOST);
  const session = { port, tabId: null, urls: null, qr: null, target: {}, pending: {}, parts: {}, last: null };
  port.onMessage.addListener((m) => {
    if (photo !== session || !m) return;
    if (m.re !== undefined && session.pending[m.re]) {
      const resolve = session.pending[m.re];
      delete session.pending[m.re];
      resolve(m);
    } else if (m.event === "photo") {
      const list = (session.parts[m.id] = session.parts[m.id] || []);
      list[m.part] = m.data;
      if (list.filter((x) => x !== undefined).length === m.parts) {
        delete session.parts[m.id];
        place(session, list.join(""), m.mime, m.target || {});
      }
    } else if (m.event === "photo_stopped") {
      stopPhoto();
    }
  });
  port.onDisconnect.addListener(() => {
    if (photo === session) {
      photo = null;
      for (const resolve of Object.values(session.pending)) {
        resolve({ ok: false, error: (port.error && port.error.message) || "the helper program stopped" });
      }
    }
  });
  return session;
}

// The server follows the form you work on: another laptop in the form, or
// another tab with the form, becomes the laptop shown on the phone.
async function follow(tabId, target) {
  if (!photo || !photo.urls) return;
  target = target || {};
  if (photo.tabId === tabId && JSON.stringify(photo.target) === JSON.stringify(target)) return;
  photo.tabId = tabId;
  photo.target = target;
  photo.last = null;
  await ask({ cmd: "photo_target", target });
}

async function photoCommand(msg, sender) {
  if (msg.cmd === "photo_status") return status();
  if (msg.cmd === "photo_page") {
    const tab = sender && sender.tab;
    if (tab && tab.active) await follow(tab.id, msg.target);
    return { ok: true };
  }
  if (msg.cmd === "photo_stop") {
    stopPhoto();
    return { ok: true };
  }
  if (msg.cmd === "photo_start") {
    if (!photo) photo = connect();
    photo.tabId = msg.tabId;
    photo.target = msg.target || {};
    const r = await ask({ cmd: "photo_start", target: photo.target, lang: msg.lang });
    if (!r || !r.ok) {
      stopPhoto();
      return r || { ok: false, error: "no answer" };
    }
    photo.urls = r.urls;
    photo.qr = r.qr;
    return { ok: true, ...status() };
  }
  return { ok: false, error: `unknown command ${msg.cmd}` };
}

// The content scripts stay in the page until it reloads; inject them again
// if the page was reloaded in the meantime.
async function sendToTab(tabId, msg) {
  try {
    return await browser.tabs.sendMessage(tabId, msg);
  } catch (e) {
    for (const file of ["/i18n.js", "/fields.js", "/fill.js", "/photo.js"]) {
      await browser.tabs.executeScript(tabId, { file }).catch(() => null);
    }
    return browser.tabs.sendMessage(tabId, msg);
  }
}

async function place(session, data, mime, target) {
  let r;
  try {
    r = await sendToTab(session.tabId, { cmd: "photo", data, mime, target });
  } catch (e) {
    r = { ok: false, error: String(e.message || e) };
  }
  r = r || { ok: false, error: "no answer from the page" };
  session.last = { ok: !!r.ok, error: r.error || "", time: Date.now() };
  if (photo === session) await ask({ cmd: "photo_result", ok: !!r.ok, error: r.error || "" });
}

const NO_FORM = { state: "no_form" };

// what the phone shows for this tab: its form, or waiting for one
async function followTab(tabId) {
  const i = await browser.tabs.sendMessage(tabId, { cmd: "photo_info" }).catch(() => null);
  await follow(tabId, i && i.form ? i.target : NO_FORM);
}

browser.tabs.onActivated.addListener(({ tabId }) => {
  if (photo && photo.urls) followTab(tabId);
});

// When the tab of the laptop shown on the phone closes, the server follows
// the tab Firefox shows next; without a form there the phone waits. The
// server runs until Stop, 30 minutes without use, or Firefox closes (the
// helper ends with the connection).
browser.tabs.onRemoved.addListener((tabId, { windowId, isWindowClosing }) => {
  if (!photo || photo.tabId !== tabId) return;
  const session = photo;
  setTimeout(async () => {
    if (photo !== session || photo.tabId !== tabId) return;
    const [tab] = isWindowClosing ? [] : await browser.tabs.query({ active: true, windowId }).catch(() => []);
    if (photo !== session || photo.tabId !== tabId) return;
    if (tab) await followTab(tab.id);
    else await follow(null, NO_FORM);
  }, 300);
});

// The tab with the form loads another page: wait until photo.js reports
// from the new page (if it has the form).
browser.tabs.onUpdated.addListener((tabId, change) => {
  if (photo && photo.urls && photo.tabId === tabId && change.status === "loading") follow(tabId, NO_FORM);
});
