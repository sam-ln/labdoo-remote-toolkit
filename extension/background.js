/* global browser */
// Passes the Labdoo ID that saved.js found on a dootronic's page to the
// server's helper program, which stores it with the laptop.
const HOST = "labdoo_rtk";

browser.runtime.onMessage.addListener((msg) => {
  if (!msg || msg.cmd !== "set_labdoo_id") return undefined;
  return browser.runtime
    .sendNativeMessage(HOST, { cmd: "set_labdoo_id", serial: msg.serial, id: msg.id, status: msg.status })
    .catch((e) => ({ ok: false, error: String(e.message || e) }));
});
