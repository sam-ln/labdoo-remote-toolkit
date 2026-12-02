// Fields of the Labdoo "Create Dootronic" form; label and de are the
// names on the English and the German site.
//
// type: text | textarea | select | checkbox | ac (search field where a
// result has to be picked). multi: the field can hold several values,
// more rows are added with the "add more" button.

// eslint-disable-next-line no-unused-vars
var LRTK_DATA_FIELDS = [
  { key: "model", label: "Model", de: "Modell", type: "text", id: "edit-field-model-und-0-value" },
  { key: "serial", label: "Serial number", de: "Seriennummer", type: "text", id: "edit-field-serial-number-und-0-value" },
  { key: "device_type", label: "Device type", de: "Gerätetyp", type: "select", id: "edit-field-device-type-und" },
  { key: "cpu_mhz", label: "CPU speed", de: "CPU Taktung", type: "text", id: "edit-field-cpu-und-0-value" },
  { key: "cores", label: "Number of cores", de: "Anzahl Kerne", type: "select", id: "edit-field-cpu-type-und" },
  { key: "ram_mb", label: "Memory", de: "RAM", type: "text", id: "edit-field-memory-und-0-value" },
  { key: "hdd_gb", label: "Hard drive", de: "Festplatte", type: "text", id: "edit-field-hard-drive-und-0-value" },
  { key: "battery_minutes", label: "Battery duration", de: "Batterielaufzeit", type: "text", id: "edit-field-battery-duration-und-0-value" },
  { key: "volts", label: "Volts", de: "Volt", type: "text", id: "edit-field-volts-und-0-value" },
  { key: "amp_hours", label: "Amp hours", de: "Amp-Stunden", type: "text", id: "edit-field-amp-hours-und-0-value" },
  { key: "os", label: "Current operating system", de: "Aktuelles Betriebssystem", type: "text", id: "edit-field-current-operating-system-und-0-value", always: true },
];

// Fields that take a default value. Order is the fill order: status
// before the destination (shown depending on status), country before
// province (loaded when the country changes).
// eslint-disable-next-line no-unused-vars
var LRTK_DEFAULT_FIELDS = [
  { key: "status", label: "Status", de: "Status", type: "select", id: "edit-field-status-und", choices: "status" },
  { key: "hub", label: "Source hub", de: "Ursprungsgruppe", type: "ac", field: "hub-laptop", multi: true },
  { key: "manager", label: "Manager", de: "Manager", type: "ac", field: "manager", multi: true },
  { key: "editors", label: "Additional editors", de: "Weitere Manager (Änderungen auch durch)", type: "ac", field: "additional-editors", multi: true },
  { key: "tagger", label: "Tagger", de: "Datenerfasser", type: "ac", field: "tagger" },
  { key: "destination", label: "Edoovillage destination", de: "Zielort Edoovillage", type: "ac", field: "edoovillage-destination" },
  { key: "street", label: "Street", de: "Straße", type: "text", id: "edit-locations-0-street" },
  { key: "additional", label: "Additional", de: "Zusatz", type: "text", id: "edit-locations-0-additional" },
  { key: "postal_code", label: "Postal code", de: "Postleitzahl", type: "text", id: "edit-locations-0-postal-code" },
  { key: "city", label: "City", de: "Ort", type: "text", id: "edit-locations-0-city" },
  { key: "country", label: "Country", de: "Land", type: "select", id: "edit-locations-0-country", choices: "country" },
  { key: "province", label: "State/Province", de: "Bundesland", type: "select", id: "edit-locations-0-province", waitOptions: true },
  { key: "latitude", label: "Latitude", de: "Breitengrad", type: "text", id: "gmap-auto1map-locpick_latitude0" },
  { key: "longitude", label: "Longitude", de: "Längengrad", type: "text", id: "gmap-auto1map-locpick_longitude0" },
  { key: "keyboard", label: "Keyboard (country of origin)", de: "Tastatur (Ursprungsland)", type: "select", id: "edit-field-keyboard-und", choices: "keyboard" },
  { key: "keyboard_layout", label: "Keyboard (layout)", de: "Keyboard (layout)", type: "text", id: "edit-field-keyboard-type-und-0-value" },
  { key: "weight", label: "Weight", de: "Gewicht (kg)", type: "text", id: "edit-field-dooject-weight-und-0-value" },
  { key: "dootrips", label: "Dootrips assigned to this dootronic", de: "Zugeordneter Dootrip", type: "ac", field: "dootrips", multi: true },
  { key: "emails", label: "Additional notification emails", de: "Weitere E-Mails zur Benachrichtigung", type: "text", field: "additional-notification-em", suffix: "email", multi: true },
  { key: "followers", label: "Additional followers", de: "Weitere Follower", type: "ac", field: "additional-followers", multi: true },
  { key: "additional_notes", label: "Additional notes", de: "Weitere Notizen", type: "textarea", id: "edit-field-additional-notes-und-0-value" },
  { key: "technical_notes", label: "Technical notes", de: "Technical notes", type: "textarea", id: "edit-field-technical-notes-und-0-value" },
  { key: "pick_me_up", label: "Pick me up", de: "Pick me up", type: "checkbox", id: "edit-field-pick-me-up-und" },
  { key: "log", label: "Revision log message", de: "Protokollnachricht der Version", type: "textarea", id: "edit-log" },
];

// eslint-disable-next-line no-unused-vars
var LRTK_FORM_ID = "laptop-node-form";

// Field name in the current language (LRTK_LANG from i18n.js)
// eslint-disable-next-line no-unused-vars
function lrtkLabel(f) {
  return (typeof LRTK_LANG !== "undefined" && LRTK_LANG === "de" && f.de) || f.label;
}

// Element id of row i of a multi-value field
// eslint-disable-next-line no-unused-vars
function lrtkRowId(f, i) {
  if (f.id) return f.id;
  return `edit-field-${f.field}-und-${i}-${f.suffix || "target-id"}`;
}
