// Fields of the Labdoo "Create Dootronic" form (labels as on the English site).
//
// type: text | textarea | select | checkbox | ac (search field where a
// result has to be picked). multi: the field can hold several values,
// more rows are added with the "add more" button.

// eslint-disable-next-line no-unused-vars
var LRTK_DATA_FIELDS = [
  { key: "model", label: "Model", type: "text", id: "edit-field-model-und-0-value" },
  { key: "serial", label: "Serial number", type: "text", id: "edit-field-serial-number-und-0-value" },
  { key: "device_type", label: "Device type", type: "select", id: "edit-field-device-type-und" },
  { key: "cpu_mhz", label: "CPU speed", type: "text", id: "edit-field-cpu-und-0-value" },
  { key: "cores", label: "Number of cores", type: "select", id: "edit-field-cpu-type-und" },
  { key: "ram_mb", label: "Memory", type: "text", id: "edit-field-memory-und-0-value" },
  { key: "hdd_gb", label: "Hard drive", type: "text", id: "edit-field-hard-drive-und-0-value" },
  { key: "battery_minutes", label: "Battery duration", type: "text", id: "edit-field-battery-duration-und-0-value" },
  { key: "volts", label: "Volts", type: "text", id: "edit-field-volts-und-0-value" },
  { key: "amp_hours", label: "Amp hours", type: "text", id: "edit-field-amp-hours-und-0-value" },
  { key: "os", label: "Current operating system", type: "text", id: "edit-field-current-operating-system-und-0-value", always: true },
];

// Fields that take a default value. Order is the fill order: status
// before the destination (shown depending on status), country before
// province (loaded when the country changes).
// eslint-disable-next-line no-unused-vars
var LRTK_DEFAULT_FIELDS = [
  { key: "status", label: "Status", type: "select", id: "edit-field-status-und", choices: "status" },
  { key: "hub", label: "Source hub", type: "ac", field: "hub-laptop", multi: true },
  { key: "manager", label: "Manager", type: "ac", field: "manager", multi: true },
  { key: "editors", label: "Additional editors", type: "ac", field: "additional-editors", multi: true },
  { key: "tagger", label: "Tagger", type: "ac", field: "tagger" },
  { key: "destination", label: "Edoovillage destination", type: "ac", field: "edoovillage-destination" },
  { key: "street", label: "Street", type: "text", id: "edit-locations-0-street" },
  { key: "additional", label: "Additional", type: "text", id: "edit-locations-0-additional" },
  { key: "postal_code", label: "Postal code", type: "text", id: "edit-locations-0-postal-code" },
  { key: "city", label: "City", type: "text", id: "edit-locations-0-city" },
  { key: "country", label: "Country", type: "select", id: "edit-locations-0-country", choices: "country" },
  { key: "province", label: "State/Province", type: "select", id: "edit-locations-0-province", waitOptions: true },
  { key: "latitude", label: "Latitude", type: "text", id: "gmap-auto1map-locpick_latitude0" },
  { key: "longitude", label: "Longitude", type: "text", id: "gmap-auto1map-locpick_longitude0" },
  { key: "keyboard", label: "Keyboard (country of origin)", type: "select", id: "edit-field-keyboard-und", choices: "keyboard" },
  { key: "keyboard_layout", label: "Keyboard (layout)", type: "text", id: "edit-field-keyboard-type-und-0-value" },
  { key: "weight", label: "Weight", type: "text", id: "edit-field-dooject-weight-und-0-value" },
  { key: "dootrips", label: "Dootrips assigned to this dootronic", type: "ac", field: "dootrips", multi: true },
  { key: "emails", label: "Additional notification emails", type: "text", field: "additional-notification-em", suffix: "email", multi: true },
  { key: "followers", label: "Additional followers", type: "ac", field: "additional-followers", multi: true },
  { key: "additional_notes", label: "Additional notes", type: "textarea", id: "edit-field-additional-notes-und-0-value" },
  { key: "technical_notes", label: "Technical notes", type: "textarea", id: "edit-field-technical-notes-und-0-value" },
  { key: "pick_me_up", label: "Pick me up", type: "checkbox", id: "edit-field-pick-me-up-und" },
  { key: "log", label: "Revision log message", type: "textarea", id: "edit-log" },
];

// eslint-disable-next-line no-unused-vars
var LRTK_FORM_ID = "laptop-node-form";

// Element id of row i of a multi-value field
// eslint-disable-next-line no-unused-vars
function lrtkRowId(f, i) {
  if (f.id) return f.id;
  return `edit-field-${f.field}-und-${i}-${f.suffix || "target-id"}`;
}
