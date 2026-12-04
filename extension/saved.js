/* global browser, lrtkT, lrtkLoadLang */
// Runs on platform.labdoo.org. After the form was filled by the extension
// and saved, the site shows the new dootronic's page ("000067212 | Labdoo").
// If its serial number is the one filled in, the Labdoo ID goes back to
// the server.

(async function () {
  const id = (document.title.match(/^\s*(\d{9})\s*\|/) || [])[1];
  if (!id) return;
  const { pending } = await browser.storage.local.get("pending");
  if (!pending || !pending.serial || Date.now() - pending.time > 6 * 3600 * 1000) return;
  const field = (name) => {
    const el = document.querySelector(`.field-name-field-${name} .field-item`);
    return el ? el.textContent.trim() : "";
  };
  const norm = (s) => String(s || "").toUpperCase().replace(/[^0-9A-Z]/g, "");
  if (norm(field("serial-number")) !== norm(pending.serial)) return;
  const status = (field("status").match(/^\[([A-Z]\d)\]/) || [])[1] || "";
  await browser.storage.local.remove("pending");
  const r = await browser.runtime.sendMessage({ cmd: "set_labdoo_id", serial: pending.serial, id, status });
  if (!r || !r.ok || !r.updated) return;
  await lrtkLoadLang();
  const note = document.createElement("div");
  note.textContent = lrtkT("Labdoo ID {id} stored in the Labdoo RTK server.", { id: String(Number(id)) });
  note.style.cssText =
    "position:fixed;right:16px;bottom:16px;z-index:99999;padding:10px 14px;border-radius:6px;" +
    "background:#d84600;color:#fff;font:14px sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.3)";
  document.body.append(note);
  setTimeout(() => note.remove(), 8000);
})();
