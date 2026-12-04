/* global browser */
// Passes messages from the content scripts to the server's helper
// program: the Labdoo ID that saved.js found on a dootronic's page, and
// the laptop that autofill.js should fill in ("Tag on labdoo.org").
const HOST = "labdoo_rtk";

browser.runtime.onMessage.addListener((msg) => {
  if (!msg) return undefined;
  let out;
  if (msg.cmd === "set_labdoo_id") out = { cmd: "set_labdoo_id", serial: msg.serial, id: msg.id, status: msg.status };
  else if (msg.cmd === "take_fill") out = { cmd: "take_fill" };
  else return undefined;
  return browser.runtime.sendNativeMessage(HOST, out).catch((e) => ({ ok: false, error: String(e.message || e) }));
});
