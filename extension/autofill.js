/* global browser, lrtkLoadLang, LRTK_FORM_ID */
// Runs on the "Create Dootronic" page. After "Tag on labdoo.org" in the
// server, the helper hands over that laptop once, and the form is filled
// with it and the defaults. If the site asked to log in first, this
// happens when it sends the user on to the form.

(async function () {
  if (!document.getElementById(LRTK_FORM_ID) || !window.__lrtk) return;
  let r;
  try {
    r = await browser.runtime.sendMessage({ cmd: "take_fill" });
  } catch (e) {
    return;
  }
  if (!r || !r.ok || !r.device || !r.device.serial) return;
  await lrtkLoadLang();
  const { defaults = {} } = await browser.storage.local.get("defaults");
  const res = await window.__lrtk.fill(r.device, defaults);
  // saved.js stores the Labdoo ID in the server once the site shows the new dootronic
  if (res && res.ok) await browser.storage.local.set({ pending: { serial: r.device.serial, time: Date.now() } });
})();
