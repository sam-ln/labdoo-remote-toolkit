/* global browser */
// Texts of the extension in English and German. The English text is the
// key. The language is the "language" setting ("", "en" or "de"); empty
// follows the browser language. Loaded in the popup, the options page and
// (with fields.js) in the Labdoo page.

// eslint-disable-next-line no-var
var LRTK_DE = {
  // popup
  "Labdoo ID {id}": "Labdoo-ID {id}",
  // saved.js
  "Labdoo ID {id} stored in the Labdoo RTK server.": "Labdoo-ID {id} im Labdoo-RTK-Server gespeichert.",
  "Search serial or model": "Seriennummer oder Modell suchen",
  "Default values…": "Standardwerte…",
  "Save form as defaults": "Formular als Standard speichern",
  "Store the values of this form as defaults": "Die Werte dieses Formulars als Standardwerte speichern",
  "server {v}": "Server {v}",
  "⚠ extension {own} is outdated (server {server})": "⚠ Erweiterung {own} ist veraltet (Server {server})",
  "Install the extension from the server's release.": "Die Erweiterung aus dem Release des Servers installieren.",
  "⚠ server {server} is older than the extension": "⚠ Server {server} ist älter als die Erweiterung",
  "Some fields may stay empty. Update the server.": "Manche Felder bleiben eventuell leer. Server aktualisieren.",
  "unknown model": "unbekanntes Modell",
  wiped: "gelöscht",
  "wipe stopped": "Löschen abgebrochen",
  "wipe failed": "Löschen fehlgeschlagen",
  "{tests} passed": "{tests} bestanden",
  "No laptops in the database yet.": "Noch keine Laptops in der Datenbank.",
  "No match.": "Kein Treffer.",
  "Filling in {serial}…": "Fülle {serial} aus…",
  "Filling failed.": "Ausfüllen fehlgeschlagen.",
  "Saved as defaults.": "Als Standard gespeichert.",
  "Could not read the form: {error}": "Formular konnte nicht gelesen werden: {error}",
  "Open the ": "Zuerst die Seite ",
  "“Create Dootronic” page": "„Dootronic erstellen“",
  " first.": " öffnen.",
  "No laptop data. Start the Labdoo RTK server once on this computer, then restart Firefox.":
    "Keine Laptopdaten. Den Labdoo-RTK-Server einmal auf diesem Computer starten, dann Firefox neu starten.",
  "The helper gave no answer.": "Das Hilfsprogramm hat nicht geantwortet.",
  // options page
  "Labdoo RTK default values": "Labdoo RTK Standardwerte",
  "Default values": "Standardwerte",
  "Language": "Sprache",
  "Browser language": "Browsersprache",
  "Filled in together with the laptop data. Empty fields stay as they are on the page.":
    "Werden zusammen mit den Laptopdaten eingetragen. Leere Felder bleiben, wie sie auf der Seite sind.",
  "Search fields take the entry as the site shows it after picking it, e.g. “Labdoo Hub Example (1234)”, one per line.":
    "Suchfelder nehmen den Eintrag so, wie die Seite ihn nach der Auswahl zeigt, z. B. „Labdoo Hub Example (1234)“, einer pro Zeile.",
  "Quickest: fill one form by hand, then use “Save form as defaults” in the popup.":
    "Am schnellsten: ein Formular von Hand ausfüllen und dann im Popup „Formular als Standard speichern“ wählen.",
  Save: "Speichern",
  "Clear all": "Alle leeren",
  "Saved.": "Gespeichert.",
  "Clear all default values?": "Alle Standardwerte leeren?",
  "(leave as is)": "(nicht ändern)",
  yes: "ja",
  no: "nein",
  "Search field, one entry per line": "Suchfeld, ein Eintrag pro Zeile",
  "Search field": "Suchfeld",
  "One per line": "Einer pro Zeile",
  "Code or name, e.g. “BW” or “Baden-Württemberg”": "Kürzel oder Name, z. B. „BW“ oder „Baden-Württemberg“",
  "“Data has been securely wiped.” is added for wiped laptops": "Bei gelöschten Laptops wird „Data has been securely wiped.“ ergänzt",
  // filling the form (page)
  'no result for "{name}"': 'kein Ergebnis für „{name}“',
  '"{name}" not unique in the results ({n}), pick it by hand': "„{name}“ nicht eindeutig ({n} Ergebnisse), bitte von Hand wählen",
  'could not select "{name}"': "„{name}“ konnte nicht ausgewählt werden",
  "row {n} not found": "Zeile {n} nicht gefunden",
  "field not on this page": "Feld nicht auf dieser Seite",
  '"{value}" is not a choice': "„{value}“ ist keine Auswahlmöglichkeit",
  "The Labdoo laptop form is not on this page.": "Das Labdoo-Laptopformular ist nicht auf dieser Seite.",
  "no data": "keine Daten",
  "{n} cores is not in the list": "{n} Kerne sind nicht in der Liste",
  "hidden for this status": "bei diesem Status ausgeblendet",
  "{n} field(s) need attention": "{n} Feld(er) prüfen",
  "form filled": "Formular ausgefüllt",
  "(empty)": "(leer)",
  // photos from the phone (popup, photo.js)
  "Photo with phone…": "Foto mit dem Handy…",
  "Take a photo of the laptop with your phone and put it into the image field": "Mit dem Handy ein Foto des Laptops machen und in das Bildfeld einfügen",
  "This starts a web server on your computer, so your phone can send the picture. Other devices in your network can reach it while it runs, but only with the address in the QR code.":
    "Dadurch startet ein Webserver auf deinem Computer, damit dein Handy das Bild senden kann. Andere Geräte in deinem Netzwerk erreichen ihn, solange er läuft, aber nur mit der Adresse im QR-Code.",
  "Don't ask again": "Nicht mehr fragen",
  Start: "Starten",
  Cancel: "Abbrechen",
  "Scan with your phone and take a photo of": "Mit dem Handy scannen und ein Foto machen von",
  "Stop web server": "Webserver beenden",
  "the laptop in this form (model not filled in yet)": "dem Laptop in diesem Formular (Modell noch nicht eingetragen)",
  "Phone in another network? Other addresses:": "Handy in einem anderen Netzwerk? Andere Adressen:",
  "Picture added to the form.": "Bild in das Formular eingefügt.",
  "Open the “Create Dootronic” page or the edit page of a dootronic first.": "Zuerst die Seite „Dootronic erstellen“ oder die Bearbeiten-Seite eines Dootronics öffnen.",
  "The form has no free image field. Remove the picture that is there first.": "Das Formular hat kein freies Bildfeld. Zuerst das vorhandene Bild entfernen.",
  "Starting the web server…": "Starte den Webserver…",
  "Could not start the web server: {error}": "Webserver konnte nicht starten: {error}",
  "The tab no longer shows the “Create Dootronic” page or the edit page of a dootronic.": "Der Tab zeigt nicht mehr die Seite „Dootronic erstellen“ oder die Bearbeiten-Seite eines Dootronics.",
  "The image field did not take the picture.": "Das Bildfeld hat das Bild nicht angenommen.",
  "Picture from the phone added to the image field.": "Bild vom Handy in das Bildfeld eingefügt.",
  // options
  "Photos from the phone": "Fotos vom Handy",
  "No form open: the phone waits for “Create Dootronic” or an edit page.":
    "Kein Formular geöffnet: Das Handy wartet auf „Dootronic erstellen“ oder eine Bearbeiten-Seite.",
  "Ask before starting the web server for photos": "Vor dem Start des Webservers für Fotos fragen",
};

// eslint-disable-next-line no-var
var LRTK_LANG = "en";

// Translated text; {name} placeholders are filled from vars
function lrtkT(text, vars) {
  let s = LRTK_LANG === "de" && LRTK_DE[text] !== undefined ? LRTK_DE[text] : text;
  for (const k of Object.keys(vars || {})) s = s.split(`{${k}}`).join(String(vars[k]));
  return s;
}

function lrtkResolveLang(setting) {
  if (setting === "en" || setting === "de") return setting;
  let ui = "";
  try {
    ui = (typeof browser !== "undefined" && browser.i18n && browser.i18n.getUILanguage()) || navigator.language || "";
  } catch (e) {
    ui = "";
  }
  return String(ui).toLowerCase().startsWith("de") ? "de" : "en";
}

// Read the setting and set LRTK_LANG
// eslint-disable-next-line no-unused-vars
async function lrtkLoadLang() {
  let setting = "";
  try {
    setting = (await browser.storage.local.get("language")).language || "";
  } catch (e) {
    setting = "";
  }
  LRTK_LANG = lrtkResolveLang(setting);
  return LRTK_LANG;
}

// Texts in the HTML: data-i18n (text), data-i18n-title, data-i18n-placeholder
// eslint-disable-next-line no-unused-vars
function lrtkApplyI18n(root) {
  for (const el of (root || document).querySelectorAll("[data-i18n]")) el.textContent = lrtkT(el.dataset.i18n);
  for (const el of (root || document).querySelectorAll("[data-i18n-title]")) el.title = lrtkT(el.dataset.i18nTitle);
  for (const el of (root || document).querySelectorAll("[data-i18n-placeholder]")) el.placeholder = lrtkT(el.dataset.i18nPlaceholder);
  document.documentElement.lang = LRTK_LANG;
}
