/* global browser, LRTK_FORM_ID, lrtkT, lrtkLoadLang, cloneInto */
// Puts a picture from the phone into the image field of the Labdoo form
// (Create Dootronic or the edit page of a dootronic). Loaded with
// fields.js and fill.js; the pictures come from background.js. Also
// reports the laptop in the form, so the phone shows the right one.

(function () {
  if (window.__lrtkPhoto) return;
  window.__lrtkPhoto = true;

  const form = () => document.getElementById(LRTK_FORM_ID);
  const value = (id) => {
    const el = document.getElementById(id);
    return el ? el.value.trim() : "";
  };

  // The empty upload field of the image (Drupal shows one only while
  // there is room for another picture)
  function fileInput() {
    const f = form();
    if (!f) return null;
    const inputs = Array.from(f.querySelectorAll('input[type="file"]')).filter((i) => !i.disabled);
    return inputs.find((i) => /image|picture|photo|foto|bild/i.test(`${i.name} ${i.id} ${i.accept}`)) || inputs[0] || null;
  }

  // The laptop the form is for: shown on the phone
  function info() {
    const lid = (document.title.match(/\b(\d{9})\b/) || [])[1] || "";
    const hasForm = !!form();
    const slot = !!fileInput();
    return {
      form: hasForm,
      slot,
      target: {
        model: value("edit-field-model-und-0-value"),
        serial: value("edit-field-serial-number-und-0-value"),
        labdoo_id: lid,
        // shown on the phone: ready, or waiting for a form / a free image field
        state: !hasForm ? "no_form" : slot ? "ready" : "no_slot",
      },
    };
  }

  function setFiles(input, bytes, name, mime) {
    try {
      const dt = new DataTransfer();
      dt.items.add(new File([bytes], name, { type: mime }));
      input.files = dt.files;
    } catch (e) {
      // objects of the page itself, if the page refuses the extension's own
      const w = window.wrappedJSObject;
      const dt = new w.DataTransfer();
      dt.items.add(new w.File(cloneInto([bytes], w), name, cloneInto({ type: mime }, w)));
      input.wrappedJSObject.files = dt.files;
    }
    return input.files && input.files.length === 1;
  }

  function notice(text, ok) {
    const old = document.getElementById("lrtk-photo-note");
    if (old) old.remove();
    const div = document.createElement("div");
    div.id = "lrtk-photo-note";
    div.textContent = text;
    div.style.cssText =
      "position:fixed;right:16px;bottom:16px;z-index:100000;max-width:420px;padding:10px 14px;border-radius:6px;" +
      `background:${ok ? "#d84600" : "#c0392b"};color:#fff;font:14px sans-serif;box-shadow:0 2px 8px rgba(0,0,0,.3)`;
    document.body.append(div);
    setTimeout(() => div.remove(), 10000);
  }

  async function put(msg) {
    await lrtkLoadLang();
    if (!form()) {
      return { ok: false, error: lrtkT("The tab no longer shows the “Create Dootronic” page or the edit page of a dootronic.") };
    }
    const input = fileInput();
    if (!input) return { ok: false, error: lrtkT("The form has no free image field. Remove the picture that is there first.") };
    const bytes = Uint8Array.from(atob(msg.data), (c) => c.charCodeAt(0));
    const target = msg.target || {};
    const base = String(target.serial || target.labdoo_id || "laptop").replace(/[^\w.-]+/g, "_");
    const name = `${base}.${msg.mime === "image/png" ? "png" : "jpg"}`;
    if (!setFiles(input, bytes, name, msg.mime || "image/jpeg")) {
      return { ok: false, error: lrtkT("The image field did not take the picture.") };
    }
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    // Drupal's "Upload" button next to the field sends the picture at once
    // and shows it in the form; it reacts to mousedown, so this does not
    // submit the form.
    const box = input.closest(".form-managed-file") || input.parentElement;
    const button = box && box.querySelector('[name$="upload_button"]');
    if (button) button.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    input.scrollIntoView({ block: "center" });
    notice(lrtkT("Picture from the phone added to the image field."), true);
    return { ok: true };
  }

  // Tells the background page which laptop this form shows, so a running
  // photo web server follows the form you are working on: when the page
  // opens, when the tab is shown again and when model or serial change
  // (also when filled in by the extension).
  let reported = "";
  function report(force) {
    if (document.hidden || !form()) return;
    const i = info();
    const key = JSON.stringify(i.target);
    if (!force && key === reported) return;
    reported = key;
    browser.runtime.sendMessage({ cmd: "photo_page", target: i.target }).catch(() => null);
  }
  report(true);
  document.addEventListener("visibilitychange", () => report(true));
  setInterval(() => report(false), 1500);

  browser.runtime.onMessage.addListener((msg) => {
    if (msg.cmd === "photo_info") return Promise.resolve(info());
    if (msg.cmd === "photo") {
      return put(msg).then((r) => {
        if (!r.ok) notice(r.error, false);
        return r;
      });
    }
    return undefined;
  });
})();
