/* global LRTK_DATA_FIELDS, LRTK_DEFAULT_FIELDS, LRTK_FORM_ID, lrtkRowId, lrtkLabel, lrtkT */
/* exported LRTK_LANG */
// Fills the Labdoo form. Loaded on the Create Dootronic page (or injected
// by the popup) together with fields.js; talks to the popup through
// runtime messages and to autofill.js through window.__lrtk.

(function () {
  if (window.__lrtkFill) return;
  window.__lrtkFill = true;

  const WIPED_NOTE = "Data has been securely wiped.";
  const page = window.wrappedJSObject || window;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  async function waitFor(fn, timeout = 10000, step = 100) {
    const end = Date.now() + timeout;
    for (;;) {
      const v = fn();
      if (v) return v;
      if (Date.now() > end) return null;
      await sleep(step);
    }
  }

  function fire(el, type) {
    el.dispatchEvent(new Event(type, { bubbles: true }));
  }

  function lines(v) {
    return String(v || "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  // ------------------------------------------------------------ setters

  function setText(el, value) {
    el.value = value;
    fire(el, "input");
    fire(el, "change");
  }

  function findOption(el, value) {
    const v = String(value).trim().toLowerCase();
    const opts = Array.from(el.options);
    return (
      opts.find((o) => o.value.toLowerCase() === v) ||
      opts.find((o) => o.text.trim().toLowerCase() === v) ||
      opts.find((o) => o.text.trim().toLowerCase().startsWith(`[${v}]`)) ||
      null
    );
  }

  function setSelect(el, value) {
    const opt = findOption(el, value);
    if (!opt) return false;
    el.value = opt.value;
    fire(el, "change");
    return true;
  }

  function setCheckbox(el, value) {
    const on = /^(1|true|yes|ja|x|on)$/i.test(String(value).trim());
    if (el.checked !== on) {
      el.checked = on;
      fire(el, "click");
      fire(el, "change");
    }
  }

  // Search fields: type the name, wait for the result list, pick the
  // entry and check the field holds "Name (id)" afterwards.
  function acValue(li) {
    try {
      const v = page.jQuery(li).data("autocompleteValue");
      if (v) return String(v);
    } catch (e) {
      /* fall back to the text */
    }
    return li.textContent.trim();
  }

  function splitKey(s) {
    const m = String(s).match(/^(.*?)\s*\((\d+)\)\s*$/);
    return m ? { name: m[1].trim(), id: m[2] } : { name: String(s).trim(), id: null };
  }

  async function pickResult(input, wanted) {
    const want = splitKey(wanted);
    const box = input.parentNode;
    input.value = want.name;
    input.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, keyCode: 65 }));

    // the list appears when results arrive; it is removed when there are none
    const started = await waitFor(() => box.querySelector("#autocomplete"), 2000, 50);
    let items = null;
    if (started) {
      items = await waitFor(() => {
        const popup = box.querySelector("#autocomplete");
        if (!popup) return "none";
        const lis = popup.querySelectorAll("li");
        return lis.length ? Array.from(lis) : null;
      }, 15000);
    }
    if (!items || items === "none") {
      fire(input, "blur");
      return { ok: false, msg: lrtkT('no result for "{name}"', { name: want.name }) };
    }

    const found = items.map((li) => ({ li, key: acValue(li) }));
    let hit = null;
    if (want.id) hit = found.find((x) => splitKey(x.key).id === want.id);
    if (!hit) hit = found.find((x) => splitKey(x.key).name.toLowerCase() === want.name.toLowerCase());
    if (!hit && !want.id && found.length === 1) hit = found[0];
    if (!hit) {
      fire(input, "blur");
      return { ok: false, msg: lrtkT('"{name}" not unique in the results ({n}), pick it by hand', { name: want.name, n: found.length }) };
    }

    hit.li.dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
    hit.li.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    await sleep(50);
    if (input.value !== hit.key) {
      // the click did not reach the page script, set the chosen entry directly
      input.value = hit.key;
      fire(input, "change");
    }
    if (!/\(\d+\)\s*$/.test(input.value)) {
      return { ok: false, msg: lrtkT('could not select "{name}"', { name: want.name }) };
    }
    await waitFor(() => !box.querySelector("#autocomplete"), 2000, 50);
    return { ok: true, msg: input.value };
  }

  async function addRow(f, i) {
    const id = lrtkRowId(f, i);
    if (document.getElementById(id)) return document.getElementById(id);
    const btn = document.getElementById(`edit-field-${f.field}-und-add-more`);
    if (!btn) return null;
    btn.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    return waitFor(() => document.getElementById(id), 15000);
  }

  // ------------------------------------------------------------ fill

  async function fillField(f, value) {
    if (f.type === "ac" || f.multi) {
      const values = f.multi ? lines(value) : [String(value).trim()];
      const notes = [];
      const done = [];
      let ok = true;
      for (let i = 0; i < values.length; i++) {
        const el = i === 0 ? document.getElementById(lrtkRowId(f, 0)) : await addRow(f, i);
        if (!el) return { state: "fail", msg: lrtkT("row {n} not found", { n: i + 1 }) };
        // the new row replaces the whole field; keep what was already filled
        done.forEach((v, j) => {
          const prev = document.getElementById(lrtkRowId(f, j));
          if (prev && v && prev.value !== v) prev.value = v;
        });
        if (f.type === "ac") {
          const r = await pickResult(el, values[i]);
          ok = ok && r.ok;
          notes.push(r.msg);
          done.push(r.ok ? el.value : "");
        } else {
          setText(el, values[i]);
          notes.push(values[i]);
          done.push(values[i]);
        }
      }
      return { state: ok ? "ok" : "fail", msg: notes.join("; ") };
    }

    const el = document.getElementById(f.id);
    if (!el) return { state: "fail", msg: lrtkT("field not on this page") };
    if (f.type === "select") {
      if (f.waitOptions) await waitFor(() => findOption(el, value) || null, 8000);
      const cur = document.getElementById(f.id) || el;
      if (!setSelect(cur, value)) return { state: "fail", msg: lrtkT('"{value}" is not a choice', { value }) };
      return { state: "ok", msg: cur.options[cur.selectedIndex].text };
    }
    if (f.type === "checkbox") {
      setCheckbox(el, value);
      return { state: "ok", msg: lrtkT(el.checked ? "yes" : "no") };
    }
    setText(el, value);
    return { state: "ok", msg: lines(value).join(" / ") || lrtkT("(empty)") };
  }

  async function fill(device, defaults) {
    const form = document.getElementById(LRTK_FORM_ID);
    if (!form) return { ok: false, error: lrtkT("The Labdoo laptop form is not on this page.") };
    device = device || {};
    const data = device.fields || {};
    const results = [];
    const add = (label, r) => results.push({ label, ...r });

    for (const f of LRTK_DATA_FIELDS) {
      const v = data[f.key];
      if ((v === undefined || v === "") && !f.always) {
        add(lrtkLabel(f), { state: "skip", msg: lrtkT("no data") });
        continue;
      }
      const r = await fillField(f, v || "");
      if (f.key === "cores" && r.state === "fail") r.msg = lrtkT("{n} cores is not in the list", { n: v });
      add(lrtkLabel(f), r);
    }

    for (const f of LRTK_DEFAULT_FIELDS) {
      let v = (defaults || {})[f.key];
      if (f.key === "technical_notes") {
        v = [...lines(v).filter((l) => l !== WIPED_NOTE), data.technical_note].filter(Boolean).join("\n");
      }
      if (v === undefined || v === null || String(v).trim() === "") continue;
      if (f.key === "destination") {
        // only shown for some states
        const box = document.getElementById("edit-field-edoovillage-destination");
        if (box && box.style.display === "none") {
          add(lrtkLabel(f), { state: "skip", msg: lrtkT("hidden for this status") });
          continue;
        }
      }
      try {
        add(lrtkLabel(f), await fillField(f, v));
      } catch (e) {
        add(lrtkLabel(f), { state: "fail", msg: String(e) });
      }
    }
    showBanner(device, results);
    return { ok: true, results };
  }

  // Current form values for the defaults
  function read() {
    const out = {};
    for (const f of LRTK_DEFAULT_FIELDS) {
      if (f.multi || f.type === "ac") {
        const vals = [];
        for (let i = 0; ; i++) {
          const el = document.getElementById(lrtkRowId(f, i));
          if (!el) break;
          if (el.value.trim()) vals.push(el.value.trim());
          if (!f.multi) break;
        }
        out[f.key] = vals.join("\n");
        continue;
      }
      const el = document.getElementById(f.id);
      if (!el) continue;
      if (f.type === "checkbox") out[f.key] = el.checked ? "yes" : "";
      else if (f.type === "select") out[f.key] = el.value === "_none" ? "" : el.value;
      else out[f.key] = el.value;
    }
    out.technical_notes = lines(out.technical_notes)
      .filter((l) => l !== WIPED_NOTE)
      .join("\n");
    return out;
  }

  // ------------------------------------------------------------ banner

  function showBanner(device, results) {
    const old = document.getElementById("lrtk-banner");
    if (old) old.remove();
    const bad = results.filter((r) => r.state === "fail");
    const div = document.createElement("div");
    div.id = "lrtk-banner";
    div.style.cssText =
      "position:fixed;top:12px;right:12px;z-index:100000;max-width:420px;max-height:70vh;overflow:auto;" +
      "background:#fff;color:#222;border:1px solid #bbb;border-left:6px solid " +
      (bad.length ? "#c0392b" : "#27ae60") +
      ";border-radius:6px;box-shadow:0 4px 16px rgba(0,0,0,.2);font:13px/1.4 sans-serif;padding:10px 12px";
    const head = document.createElement("div");
    head.style.cssText = "display:flex;justify-content:space-between;gap:12px;font-weight:bold;margin-bottom:6px";
    head.textContent = `${device.serial || ""}: ` + (bad.length ? lrtkT("{n} field(s) need attention", { n: bad.length }) : lrtkT("form filled"));
    const close = document.createElement("button");
    close.textContent = "×";
    close.type = "button";
    close.style.cssText = "border:0;background:none;font-size:16px;cursor:pointer;line-height:1";
    close.onclick = () => div.remove();
    head.appendChild(close);
    div.appendChild(head);
    const marks = { ok: "✔", fail: "✘", skip: "–" };
    for (const r of results) {
      const line = document.createElement("div");
      line.style.color = r.state === "fail" ? "#c0392b" : r.state === "skip" ? "#888" : "#222";
      line.textContent = `${marks[r.state] || ""} ${r.label}: ${r.msg}`;
      div.appendChild(line);
    }
    document.body.appendChild(div);
  }

  // ------------------------------------------------------------ messages

  const api = typeof browser !== "undefined" ? browser : null;
  if (api && api.runtime && api.runtime.onMessage) {
    api.runtime.onMessage.addListener((msg) => {
      if (msg.cmd === "probe") return Promise.resolve({ form: !!document.getElementById(LRTK_FORM_ID) });
      if (msg.cmd === "fill") {
        if (msg.lang) LRTK_LANG = msg.lang; // eslint-disable-line no-global-assign
        return fill(msg.device, msg.defaults);
      }
      if (msg.cmd === "read") return Promise.resolve(read());
      return undefined;
    });
  }
  window.__lrtk = { fill, read };
})();
