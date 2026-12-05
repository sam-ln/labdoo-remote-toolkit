"""German texts of the server. Keys are the English texts in the code."""

DE = {
    # main window
    "Serial": "Seriennummer",
    "Model": "Modell",
    "Status": "Status",
    "online": "online",
    "offline": "offline",
    "Filter (serial, model, status ...)": "Filter (Seriennummer, Modell, Status …)",
    "Prepare USB Boot Device…": "USB-Bootmedium vorbereiten…",
    "Prepare USB Boot Device": "USB-Bootmedium vorbereiten",
    "Wipe drives…": "Laufwerke löschen…",
    "Stop wipe": "Löschen abbrechen",
    "Run": "Ausführen",
    "{path} is not an export of the Labdoo Remote Toolkit.": "{path} ist kein Export des Labdoo Remote Toolkit.",
    "Run command…": "Befehl ausführen…",
    "Re-run checks": "Tests wiederholen",
    "Re-run all checks": "Alle Tests wiederholen",
    "Reboot": "Neu starten",
    "Shut down": "Herunterfahren",
    "Delete record": "Eintrag löschen",
    "&File": "&Datei",
    "Open data folder": "Datenordner öffnen",
    "Quit": "Beenden",
    "&Settings": "&Einstellungen",
    "Language": "Sprache",
    "System language": "Systemsprache",
    "The language changes after a restart of the server.": "Die Sprache wechselt nach einem Neustart des Servers.",
    "&Help": "&Hilfe",
    "Get browser extension…": "Browser-Erweiterung holen…",
    "About": "Über",
    "Opened the extension download in Firefox. Open the file there to install it.": (
        "Der Download der Erweiterung wurde in Firefox geöffnet. Datei dort öffnen, um sie zu installieren."
    ),
    "Download the extension and open it in Firefox to install it.": (
        "Erweiterung herunterladen und in Firefox öffnen, um sie zu installieren."
    ),
    "Independent tool for Labdoo volunteers, not an official Labdoo product.": (
        "Unabhängiges Werkzeug für Labdoo-Freiwillige, kein offizielles Labdoo-Produkt."
    ),
    "Config: {path}": "Konfiguration: {path}",
    "Database: {path}": "Datenbank: {path}",
    "Icon based on the Labdoo logo, © Labdoo.org, CC BY-SA 3.0 (globe removed, redrawn).": (
        "Symbol nach dem Labdoo-Logo, © Labdoo.org, CC BY-SA 3.0 (ohne Weltkugel, neu gezeichnet)."
    ),
    "Listening on {ips} port {port} - {online} online / {total} devices": (
        "Erreichbar unter {ips} Port {port} - {online} online / {total} Geräte"
    ),
    "⚠ {serial} runs client {client}, server {server} is outdated": (
        "⚠ {serial} nutzt Client {client}, Server {server} ist veraltet"
    ),
    "Download the matching server from the releases page.": "Passenden Server von der Release-Seite herunterladen.",
    "{n} selected device(s) are offline and are skipped": "{n} ausgewählte(s) Gerät(e) offline, werden übersprungen",
    "Not sent": "Nicht gesendet",
    "Could not send to:": "Konnte nicht senden an:",
    "Stop the wipe on {n} device(s)?": "Löschen auf {n} Gerät(en) abbrechen?",
    "The drives are left partly wiped. A running built-in SSD erase finishes first.": (
        "Die Laufwerke bleiben teilweise gelöscht. Ein laufendes SSD-internes Löschen läuft noch zu Ende."
    ),
    "Delete": "Löschen",
    "Delete the stored records of {n} device(s)?": "Gespeicherte Einträge von {n} Gerät(en) löschen?",
    "Could not write {path}:": "{path} konnte nicht geschrieben werden:",
    "Exported to {path}": "Exportiert nach {path}",
    "Copied: {text}": "Kopiert: {text}",
    "(drive list not reported yet)": "(Laufwerksliste noch nicht gemeldet)",
    # detail panel
    "No device selected": "Kein Gerät ausgewählt",
    "Unknown model": "Unbekanntes Modell",
    "Copy": "Kopieren",
    "Copy value": "Wert kopieren",
    "Copied": "Kopiert",
    "Information": "Informationen",
    "Tests": "Tests",
    "Events": "Ereignisse",
    "Command log": "Befehlsprotokoll",
    "{passed} of {counted} tests passed": "{passed} von {counted} Tests bestanden",
    ", {n} running": ", {n} laufen",
    "Wiping": "Löscht",
    "Wiping {pct} %": "Löscht {pct} %",
    "{t} left": "noch {t}",
    "about to estimate the time left": "Restzeit wird gleich geschätzt",
    ", then shut down": ", danach herunterfahren",
    "zeros": "Nullen",
    "random data": "Zufallsdaten",
    " + zero pass": " + Nulldurchgang",
    ", built-in erase on SSDs": ", SSD-internes Löschen",
    # wipe dialog
    "Wipe drives": "Laufwerke löschen",
    "All drives except the boot USB stick will be wiped on:": "Alle Laufwerke außer dem USB-Bootmedium werden gelöscht auf:",
    "Method": "Verfahren",
    "Passes:": "Durchgänge:",
    "Random data": "Zufallsdaten",
    "Zeros": "Nullen",
    "Write:": "Schreiben:",
    "Finish with a pass of zeros": "Zum Schluss einmal mit Nullen überschreiben",
    "Use the drive's built-in erase on SSDs (may cause a restart)": (
        "Bei SSDs das laufwerksinterne Löschen verwenden (kann einen Neustart auslösen)"
    ),
    "SATA SSDs: the laptop may suspend for a few seconds to unlock the drive. Some laptops restart instead.": (
        "SATA-SSDs: Der Laptop geht eventuell für ein paar Sekunden in den Ruhezustand, um das Laufwerk freizugeben. "
        "Manche Laptops starten stattdessen neu."
    ),
    "SSDs:": "SSDs:",
    "NVMe format, ATA Secure Erase or eMMC secure discard; also clears spare areas.\n"
    "Falls back to overwriting. Hard disks are always overwritten.": (
        "NVMe Format, ATA Secure Erase oder eMMC Secure Discard; löscht auch Reservebereiche.\n"
        "Sonst wird überschrieben. Festplatten werden immer überschrieben."
    ),
    "This cannot be undone.": "Das kann nicht rückgängig gemacht werden.",
    "Shut down after the wipe": "Nach dem Löschen herunterfahren",
    "Type SHRED to confirm:": "Zur Bestätigung SHRED eingeben:",
    "Wipe": "Löschen",
    # USB boot device dialog
    "New access token created. Prepare a stick so the laptops can connect.": (
        "Neuer Zugangsschlüssel erstellt. Einen Stick vorbereiten, damit sich die Laptops verbinden können."
    ),
    "1. Flash image": "1. Image schreiben",
    "Download from GitHub (Labtix ISO for server {v})": "Von GitHub laden (Labtix-ISO für Server {v})",
    "ISO file:": "ISO-Datei:",
    "Browse…": "Durchsuchen…",
    "Image:": "Image:",
    "Write directly to the stick": "Direkt auf den Stick schreiben",
    "Ventoy (the stick can hold other ISOs too)": "Ventoy (der Stick kann weitere ISOs enthalten)",
    "Method:": "Verfahren:",
    "Refresh": "Aktualisieren",
    "Eject": "Auswerfen",
    "Safely remove the selected USB stick": "Ausgewählten USB-Stick sicher entfernen",
    "USB stick:": "USB-Stick:",
    "Flash…": "Schreiben…",
    "2. Configure client": "2. Client einrichten",
    "network name": "Netzwerkname",
    "Wi-Fi name (SSID):": "WLAN-Name (SSID):",
    "leave empty for an open network": "leer lassen bei offenem Netz",
    "show": "anzeigen",
    "Wi-Fi password:": "WLAN-Passwort:",
    "Sticks found:": "Gefundene Sticks:",
    "Write configuration": "Konfiguration schreiben",
    "Advanced": "Erweitert",
    "Fallback address, used if the server is not found automatically": (
        "Ersatzadresse, falls der Server nicht automatisch gefunden wird"
    ),
    "Server address:": "Serveradresse:",
    "Server port:": "Serverport:",
    "0 disables the stress test": "0 schaltet den Belastungstest ab",
    "Stress test:": "Belastungstest:",
    "Token:": "Schlüssel:",
    "Configure an ISO file…": "ISO-Datei einrichten…",
    "Save as labdoo-client.ini…": "Als labdoo-client.ini speichern…",
    "Cancel": "Abbrechen",
    "Restart as administrator": "Als Administrator neu starten",
    "Close": "Schließen",
    "ISO image (*.iso)": "ISO-Image (*.iso)",
    "Ventoy found: the image is added next to the other ISOs, nothing is erased.": (
        "Ventoy gefunden: Das Image kommt zu den anderen ISOs, nichts wird gelöscht."
    ),
    "Ventoy found: writing directly erases it and all its ISOs.": (
        "Ventoy gefunden: Direktes Schreiben löscht Ventoy und alle ISOs darauf."
    ),
    "no USB stick found - plug one in and press Refresh": "kein USB-Stick gefunden - einstecken und Aktualisieren drücken",
    "Select an ISO file first.": "Zuerst eine ISO-Datei auswählen.",
    'Needs administrator rights. Use "Restart as administrator".': (
        'Braucht Administratorrechte. "Als Administrator neu starten" verwenden.'
    ),
    "Needs root. Start the server with sudo.": "Braucht Root-Rechte. Den Server mit sudo starten.",
    "Add to Ventoy stick": "Zum Ventoy-Stick hinzufügen",
    "This Ventoy stick has a Labtix RTK image already:\n\n{files}\n\nReplace it, or keep it and add the new one next to it?": (
        "Auf diesem Ventoy-Stick ist schon ein Labtix-RTK-Image:\n\n{files}\n\n"
        "Ersetzen, oder behalten und das neue daneben hinzufügen?"
    ),
    "Replace": "Ersetzen",
    "Keep both": "Beide behalten",
    "Reading {disk}": "{disk} wird gelesen",
    "Add the Labtix image to this Ventoy stick?\n\n    {disk}\n\nOther ISOs stay.": (
        "Das Labtix-Image zu diesem Ventoy-Stick hinzufügen?\n\n    {disk}\n\nAndere ISOs bleiben erhalten."
    ),
    "Erase this device?\n\n    {disk}\n\nAll data on it is lost.": (
        "Dieses Gerät löschen?\n\n    {disk}\n\nAlle Daten darauf gehen verloren."
    ),
    "\n\nThis includes Ventoy and its ISOs.": "\n\nDas betrifft auch Ventoy und seine ISOs.",
    "\n\nLarger than 256 GB: is this really not an external hard disk?": (
        "\n\nGrößer als 256 GB: Ist das wirklich keine externe Festplatte?"
    ),
    "Erase USB stick": "USB-Stick löschen",
    "Erase and flash": "Löschen und schreiben",
    "Download Ventoy": "Ventoy herunterladen",
    "Download Ventoy from github.com/ventoy/Ventoy (about 20 MB)?\nIt is kept in {path}": (
        "Ventoy von github.com/ventoy/Ventoy herunterladen (etwa 20 MB)?\nEs wird in {path} abgelegt"
    ),
    "downloading image": "Image wird geladen",
    "downloading Ventoy": "Ventoy wird geladen",
    "ejecting": "wird ausgeworfen",
    "Flashing {disk}": "Schreibe auf {disk}",
    "Ejecting {disk}": "Werfe {disk} aus",
    "Eject failed: {error}": "Auswerfen fehlgeschlagen: {error}",
    "{disk} can be removed now.": "{disk} kann jetzt entfernt werden.",
    "Flashing failed: {error}": "Schreiben fehlgeschlagen: {error}",
    "The stick is flashed. Now write the configuration (step 2).": (
        "Der Stick ist beschrieben. Jetzt die Konfiguration schreiben (Schritt 2)."
    ),
    "Cancelling …": "Wird abgebrochen …",
    "Cancelled.": "Abgebrochen.",
    "No Labtix stick found. Flash one in step 1 or plug one in.": (
        "Kein Labtix-Stick gefunden. In Schritt 1 einen beschreiben oder einen einstecken."
    ),
    "This ISO has no configuration slot. Use the Labtix ISO from the release.": (
        "Diese ISO hat keinen Konfigurationsplatz. Die Labtix-ISO aus dem Release verwenden."
    ),
    "Could not restart as administrator.": "Neustart als Administrator nicht möglich.",
    "Writing failed: {error}": "Schreiben fehlgeschlagen: {error}",
    "Written to {target}. Eject the stick and boot the laptops from it.": (
        "Auf {target} geschrieben. Stick auswerfen und die Laptops davon starten."
    ),
    "Save client config": "Client-Konfiguration speichern",
    "Could not write file: {error}": "Datei konnte nicht geschrieben werden: {error}",
    "Saved {path}": "{path} gespeichert",
    "ISO file": "ISO-Datei",
    "USB stick (ISO written directly)": "USB-Stick (ISO direkt geschrieben)",
    "USB stick (files copied)": "USB-Stick (Dateien kopiert)",
    "configured (Wi-Fi: {ssid})": "eingerichtet (WLAN: {ssid})",
    "not configured": "nicht eingerichtet",
    "needs administrator rights": "braucht Administratorrechte",
    "needs root": "braucht Root-Rechte",
    "asks for your password": "fragt nach dem Passwort",
    "Ventoy cannot be installed on macOS. Write the image directly, or use a stick that has Ventoy already.": "Ventoy lässt sich unter macOS nicht installieren. Das Abbild direkt schreiben oder einen Stick verwenden, auf dem Ventoy schon ist.",
    "read-only": "schreibgeschützt",
    # command dialog
    "Run command": "Befehl ausführen",
    "Runs as root via /bin/sh on {n} device(s).": "Läuft als root über /bin/sh auf {n} Gerät(en).",
    "e.g. lsusb; uptime": "z. B. lsusb; uptime",
    "Command:": "Befehl:",
    "Timeout:": "Zeitlimit:",
    # status
    "connected": "verbunden",
    "testing": "Test läuft",
    "system information": "Systeminformationen",
    "drives and SMART": "Laufwerke und SMART",
    "Wi-Fi and Bluetooth": "WLAN und Bluetooth",
    "drive self-test": "Laufwerks-Selbsttest",
    "drive self-test {pct} %": "Laufwerks-Selbsttest {pct} %",
    "all checks finished": "alle Prüfungen fertig",
    "information read, tested before": "Informationen gelesen, schon getestet",
    "stress test": "Belastungstest",
    "tests done": "Tests fertig",
    "wiping": "löscht",
    "wiped": "gelöscht",
    "wipe stopped": "Löschen abgebrochen",
    "wipe failed": "Löschen fehlgeschlagen",
    "shutting down": "fährt herunter",
    "{passed}/{counted} passed": "{passed}/{counted} bestanden",
    "Connection lost during {stage}": "Verbindung verloren bei: {stage}",
    "data not readable (different version?)": "Daten nicht lesbar (andere Version?)",
    # tests
    "Drives": "Laufwerke",
    "Battery": "Akku",
    "Stress test": "Belastungstest",
    "OK": "OK",
    "FAILED": "FEHLER",
    "WARNING": "WARNUNG",
    "STOPPED": "ABGEBROCHEN",
    "running": "läuft",
    "stopped": "abgebrochen",
    "not run": "nicht gelaufen",
    "n/a": "entfällt",
    "waiting": "wartet",
    "check failed: ": "Prüfung fehlgeschlagen: ",
    "not checked on this system": "auf diesem System nicht geprüft",
    "no internal drive found": "kein internes Laufwerk gefunden",
    "1 drive OK": "1 Laufwerk OK",
    "{n} drives OK": "{n} Laufwerke OK",
    "disk": "Laufwerk",
    "{n} serial": "{n} Seriennummer",
    "{n} power-on hours": "{n} Betriebsstunden",
    "{n} power cycles": "{n} Einschaltvorgänge",
    "{n} temperature": "{n} Temperatur",
    "{n} reallocated sectors": "{n} umgelagerte Sektoren",
    "{n} pending sectors": "{n} schwebende Sektoren",
    "{n} uncorrectable": "{n} nicht korrigierbar",
    "{n} media errors": "{n} Medienfehler",
    "{n} wear used": "{n} Verschleiß",
    "{n} spare left": "{n} Reserve übrig",
    "{n} warnings": "{n} Warnungen",
    "{n} notes": "{n} Hinweise",
    "no battery installed": "kein Akku eingebaut",
    "defect": "defekt",
    "unverified": "nicht bestätigt",
    "unplug the charged laptop from the power adapter to test the battery": (
        "Entferne den Laptop bei ausreichender Ladung vom Netzteil, um den Akku zu testen."
    ),
    "{t} °C under load, over the limit of {limit} °C but within the tolerance: clean the cooling if possible": (
        "{t} °C unter Last, über der Grenze von {limit} °C, aber in der Toleranz: Kühlung möglichst reinigen"
    ),
    "estimated runtime only {v} min": "geschätzte Laufzeit nur {v} min",
    "Charge on battery": "Ladung im Akkubetrieb",
    "very low capacity ({v} Wh)": "sehr geringe Kapazität ({v} Wh)",
    "does not charge (no increase in {v} min on AC)": "lädt nicht (kein Anstieg in {v} min am Netz)",
    "charging but at 0 %": "lädt, steht aber bei 0 %",
    "Note": "Hinweis",
    "Capacity now (full)": "Kapazität jetzt (voll)",
    "Design capacity": "Nennkapazität",
    "Health": "Zustand",
    "Energy full": "Energie voll",
    "Est. runtime": "Geschätzte Laufzeit",
    "Charge": "Ladung",
    "Cycles": "Ladezyklen",
    "Charge on AC": "Laden am Netz",
    "{delta} % in {minutes} min": "{delta} % in {minutes} min",
    "Firmware health": "Zustand laut Firmware",
    "AC connected": "Netzteil angeschlossen",
    " % health": " % Zustand",
    "Result": "Ergebnis",
    "Interface": "Schnittstelle",
    "Driver": "Treiber",
    "Connected to": "Verbunden mit",
    "Networks seen": "Gefundene Netze",
    "Hardware without driver": "Hardware ohne Treiber",
    "Error": "Fehler",
    "works": "funktioniert",
    "not working": "funktioniert nicht",
    "Adapter": "Adapter",
    "Address": "Adresse",
    "Devices seen": "Gefundene Geräte",
    "USB hardware": "USB-Hardware",
    "Kernel log": "Kernel-Protokoll",
    "no Bluetooth adapter": "kein Bluetooth-Adapter",
    "connection lost during the stress test (crash or overheating?)": (
        "Verbindung beim Belastungstest verloren (Absturz oder Überhitzung?)"
    ),
    "OK, max {t} °C": "OK, max. {t} °C",
    "Duration": "Dauer",
    "CPU temp idle": "CPU-Temperatur im Leerlauf",
    "CPU temp max": "CPU-Temperatur max.",
    "CPU temp average under load": "CPU-Temperatur unter Last (Mittel)",
    "Average clock under load": "Mittlerer Takt unter Last",
    "Lowest clock under load": "Niedrigster Takt unter Last",
    "Throttle events": "Drosselungen",
    "Worker processes": "Arbeitsprozesse",
    # information
    "Device": "Gerät",
    "Hardware": "Hardware",
    "Serial number": "Seriennummer",
    "Manufacturer": "Hersteller",
    "Product name": "Produktname",
    "Product version": "Produktversion",
    "Manufacturing year": "Baujahr",
    "IP address": "IP-Adresse",
    "Date added": "Hinzugefügt am",
    "Client version": "Client-Version",
    "client outdated, server is {v}": "Client veraltet, Server ist {v}",
    "newer than this server ({v}), update the server": "neuer als dieser Server ({v}), Server aktualisieren",
    " cores": " Kerne",
    "({gen}th gen)": "({gen}. Generation)",
    "Full name": "Vollständiger Name",
    "Threads": "Threads",
    "Module {n}": "Modul {n}",
    "integrated": "integriert",
    "dedicated": "eigene Grafikkarte",
    "Design voltage": "Nennspannung",
    "Highest measured voltage": "Höchste gemessene Spannung",
    "Power draw": "Leistungsaufnahme",
    "Source": "Quelle",
    "Storage": "Speicher",
    "none": "keins",
    "yes": "ja",
    "no": "nein",
    # introduction
    "Welcome to the Labdoo Remote Toolkit": "Willkommen beim Labdoo Remote Toolkit",
    "Check, wipe and register donated laptops in three steps.": "Gespendete Laptops in drei Schritten prüfen, löschen und erfassen.",
    "Flash and configure a USB stick with Labtix": "USB-Stick mit Labtix beschreiben und einrichten",
    "Plug a USB stick into this computer and click the button. Labtix (the system the laptops start from) "
    "and your Wi-Fi name and password are written to it. Everything on the stick is erased. "
    "One stick is enough for any number of laptops.": (
        "Einen USB-Stick an diesen Computer stecken und auf den Knopf klicken. Labtix (das System, von dem die Laptops "
        "starten) sowie WLAN-Name und Passwort werden darauf geschrieben. Alles auf dem Stick wird gelöscht. "
        "Ein Stick reicht für beliebig viele Laptops."
    ),
    "Collect laptop information and shred the data": "Laptopdaten erfassen und Daten löschen",
    "Start a laptop from the stick: switch it on and press the boot menu key (often F12, F9 or Esc). "
    "The laptop connects to this computer by itself and shows up in the list with its test results. "
    "This computer and the laptops must be in the same Wi-Fi. "
    "When the tests are done, select the laptop and click <b>Wipe drives…</b> to erase its disks.": (
        "Einen Laptop vom Stick starten: einschalten und die Taste für das Bootmenü drücken (oft F12, F9 oder Esc). "
        "Der Laptop verbindet sich von selbst mit diesem Computer und erscheint mit seinen Testergebnissen in der Liste. "
        "Dieser Computer und die Laptops müssen im selben WLAN sein. "
        "Wenn die Tests fertig sind, den Laptop auswählen und auf <b>Laufwerke löschen…</b> klicken."
    ),
    "Import laptop information to Labdoo.org": "Laptopdaten in Labdoo.org übernehmen",
    'Install the Firefox extension. Then open <a href="{url}">Create Dootronic</a> on platform.labdoo.org, '
    "click the orange laptop symbol in the Firefox toolbar and pick the laptop. The form is filled in; "
    "add a photo, check the values and save.": (
        'Die Firefox-Erweiterung installieren. Dann auf platform.labdoo.org <a href="{url}">Dootronic erstellen</a> öffnen, '
        "in der Firefox-Symbolleiste auf das orange Laptop-Symbol klicken und den Laptop wählen. Das Formular wird ausgefüllt; "
        "ein Foto hinzufügen, die Werte prüfen und speichern."
    ),
    "Don't show this again": "Nicht mehr anzeigen",
    "Get started": "Los geht's",
    "Introduction": "Einführung",
    # Labdoo IDs
    "Labdoo ID": "Labdoo-ID",
    "Labdoo status": "Labdoo-Status",
    "untagged": "ungetaggt",
    "not connected yet": "noch nicht verbunden",
    "Imported from labdoo.org, not connected yet": "Von labdoo.org importiert, noch nicht verbunden",
    "View on Labdoo website": "Auf der Labdoo-Website ansehen",
    "A Labdoo ID is a number with up to 9 digits.": "Eine Labdoo-ID ist eine Zahl mit bis zu 9 Ziffern.",
    "Update Labdoo data": "Labdoo-Daten aktualisieren",
    "Labdoo data updated: {n} Labdoo ID(s) found, {m} status(es) updated.": (
        "Labdoo-Daten aktualisiert: {n} Labdoo-ID(s) gefunden, {m} Status aktualisiert."
    ),
    "Tag on labdoo.org": "Auf labdoo.org taggen",
    "Opens Create Dootronic on labdoo.org; with the Firefox extension the form is filled in with this laptop": (
        "Öffnet „Dootronic erstellen“ auf labdoo.org; mit der Firefox-Erweiterung wird das Formular mit diesem Laptop ausgefüllt"
    ),
    "Opened Create Dootronic. With the Firefox extension the form is filled in with {serial}, also after logging in.": (
        "„Dootronic erstellen“ geöffnet. Mit der Firefox-Erweiterung wird das Formular mit {serial} ausgefüllt, auch nach dem Anmelden."
    ),
    "Load information from labdoo.org": "Informationen von labdoo.org laden",
    "Load the Labdoo ID and status of your laptops from labdoo.org?\n\nThe server then downloads the public list of dootronics from platform.labdoo.org (about 6 MB) and can import dootronics. You can change this in the settings.": (
        "Labdoo-ID und Status der Laptops von labdoo.org laden?\n\n"
        "Der Server lädt dann die öffentliche Liste der Dootronics von platform.labdoo.org (etwa 6 MB) "
        "und kann Dootronics importieren. Das lässt sich in den Einstellungen ändern."
    ),
    'Several dootronics have the same serial number. Use "Import from Labdoo…" with the right ID:': (
        'Mehrere Dootronics haben dieselbe Seriennummer. "Von Labdoo importieren…" mit der richtigen ID verwenden:'
    ),
    "Load the list of dootronics from labdoo.org and fill in the IDs by serial number": "Liste der Dootronics von labdoo.org laden und die IDs anhand der Seriennummer eintragen",
    "Import from Labdoo": "Von Labdoo importieren",
    "One or more Labdoo IDs, separated by spaces, commas or new lines. Leading zeros are optional.": (
        "Eine oder mehrere Labdoo-IDs, getrennt durch Leerzeichen, Kommas oder Zeilen. Führende Nullen sind optional."
    ),
    "Labdoo IDs": "Labdoo-IDs",
    "All of a user": "Alle eines Benutzers",
    "User ID:": "Benutzer-ID:",
    "Load": "Laden",
    "The number in the link to the user's profile, e.g. 0001 in platform.labdoo.org/user/0001.": (
        "Die Nummer im Link zum Profil, z. B. 0001 in platform.labdoo.org/user/0001."
    ),
    "Created": "Erstellt",
    "Select all": "Alle auswählen",
    "Select none": "Keine auswählen",
    "All newer than this": "Alle neueren als diese",
    "All older than this": "Alle älteren als diese",
    "Selects this dootronic and all with a higher Labdoo ID": "Wählt diese Dootronic und alle mit höherer Labdoo-ID",
    "Selects this dootronic and all with a lower Labdoo ID": "Wählt diese Dootronic und alle mit niedrigerer Labdoo-ID",
    "Shift+click selects a range, Ctrl+click adds single ones.": "Umschalt+Klick wählt einen Bereich, Strg+Klick einzelne dazu.",
    "Import": "Importieren",
    "Import {n}": "{n} importieren",
    "Loading the dootronics of user {id} from labdoo.org …": "Lade die Dootronics von Benutzer {id} von labdoo.org …",
    "Already in the list; importing updates its Labdoo ID and status": "Schon in der Liste; Importieren aktualisiert Labdoo-ID und Status",
    "{n} dootronics of user {id}. Select the ones to import.": "{n} Dootronics von Benutzer {id}. Die zu importierenden auswählen.",
    "No dootronics found for user {id}.": "Keine Dootronics für Benutzer {id} gefunden.",
    "Not a Labdoo ID: {value}": "Keine Labdoo-ID: {value}",
    "Loading {n} dootronic(s) from labdoo.org …": "Lade {n} Dootronic(s) von labdoo.org …",
    "{n} laptop(s) imported. They appear in grey until they connect.": "{n} Laptop(s) importiert. Sie bleiben grau, bis sie sich verbinden.",
    "{n} already in the list; Labdoo ID and status updated.": "{n} schon in der Liste; Labdoo-ID und Status aktualisiert.",
    "No serial number on labdoo.org: {ids}": "Keine Seriennummer auf labdoo.org: {ids}",
    "Not found: {ids}": "Nicht gefunden: {ids}",
    "Nothing imported.": "Nichts importiert.",
    "Could not load the data from labdoo.org.": "Die Daten von labdoo.org konnten nicht geladen werden.",
    "No connection to labdoo.org. Check the internet connection and try again.": (
        "Keine Verbindung zu labdoo.org. Internetverbindung prüfen und erneut versuchen."
    ),
    "labdoo.org did not answer in time. Try again later.": "labdoo.org hat nicht rechtzeitig geantwortet. Später erneut versuchen.",
    "The connection to labdoo.org broke off. Try again.": "Die Verbindung zu labdoo.org ist abgebrochen. Erneut versuchen.",
    "labdoo.org answered with error {code}. The site may be down; try again later.": (
        "labdoo.org hat mit Fehler {code} geantwortet. Die Seite ist eventuell nicht erreichbar; später erneut versuchen."
    ),
    "labdoo.org sent a page this version cannot read. The site may have changed; please report it.": (
        "labdoo.org hat eine Seite geschickt, die diese Version nicht lesen kann. Die Seite hat sich eventuell geändert; bitte melden."
    ),
    "Don't ask again": "Nicht mehr fragen",
    "Ask before deleting records": "Vor dem Löschen von Einträgen fragen",
    "You can turn the question back on in Settings → Ask before deleting records.": (
        "Die Frage lässt sich unter Einstellungen → Vor dem Löschen von Einträgen fragen wieder einschalten."
    ),
    "Removes the selected laptops from the list (Del key)": "Entfernt die ausgewählten Laptops aus der Liste (Entf-Taste)",
    "Personal notes": "Persönliche Notizen",
    # markers (the user's own, only local)
    "Markers": "Markierungen",
    "Wiped": "Gelöscht",
    "Save as PDF…": "Als PDF speichern…",
    "Print…": "Drucken…",
    "Select the laptops whose labels you want to print.": "Laptops auswählen, deren Etiketten gedruckt werden sollen.",
    "Loading the labels from labdoo.org …": "Etiketten werden von labdoo.org geladen …",
    "labdoo.org returned no labels for these IDs.": "labdoo.org hat für diese IDs keine Etiketten geliefert.",
    "Saved the labels of {n} laptop(s) to {path}": "Etiketten von {n} Laptop(s) in {path} gespeichert",
    "Sent the labels of {n} laptop(s) to the printer": "Etiketten von {n} Laptop(s) an den Drucker gesendet",
    "{n} not found on labdoo.org.": "{n} auf labdoo.org nicht gefunden.",
    "Print the Labdoo labels or save them as PDF": "Labdoo-Etiketten drucken oder als PDF speichern",
    "By sam-ln. Published under the MIT license.": "Von sam-ln. Veröffentlicht unter der MIT-Lizenz.",
    "Check for updates": "Nach Aktualisierungen suchen",
    "Choose the laptops to export. CSV is for spreadsheets; JSON keeps everything and can be imported again.": (
        "Laptops für den Export auswählen. CSV ist für Tabellen, JSON enthält alles und kann wieder importiert werden."
    ),
    "Could not reach GitHub: {error}": "GitHub nicht erreichbar: {error}",
    "Could not read {path}:": "{path} konnte nicht gelesen werden:",
    "Do you want to overwrite the values of existing devices?": "Möchtest du die Werte bestehender Geräte überschreiben?",
    "Export": "Exportieren",
    "Export as CSV": "Als CSV exportieren",
    "Export as JSON": "Als JSON exportieren",
    "Export…": "Exportieren…",
    "Import failed: {error}": "Import fehlgeschlagen: {error}",
    "Imported: {added} added, {updated} updated, {skipped} skipped": (
        "Importiert: {added} hinzugefügt, {updated} aktualisiert, {skipped} übersprungen"
    ),
    "Import…": "Importieren…",
    "Keep existing": "Bestehende behalten",
    "Overwrite": "Überschreiben",
    "Source code on GitHub": "Quellcode auf GitHub",
    "Uses:": "Verwendet:",
    "Version {new} is available (you have {old}). Open the download page on GitHub?": (
        "Version {new} ist verfügbar (installiert: {old}). Downloadseite auf GitHub öffnen?"
    ),
    "You have the latest version ({version}).": "Die neueste Version ist installiert ({version}).",
    "{n} of the laptops are already in the list.": "{n} der Laptops sind schon in der Liste.",
    "{n} of {total} selected": "{n} von {total} ausgewählt",
    "Add marker…": "Markierung hinzufügen…",
    "Remove this marker": "Markierung entfernen",
    "Type to add a marker, or a new name to create one. Edit all markers under File → Manage markers…": (
        "Tippen, um eine Markierung hinzuzufügen, oder einen neuen Namen, um eine anzulegen. "
        "Alle Markierungen unter Datei → Markierungen verwalten… bearbeiten"
    ),
    "Copy all information": "Alle Informationen kopieren",
    "Copy as JSON": "Als JSON kopieren",
    "Copied the information of {n} device(s)": "Informationen von {n} Gerät(en) kopiert",
    "Copied the report of {n} device(s) as JSON": "Bericht von {n} Gerät(en) als JSON kopiert",
    "&Markers": "&Markierungen",
    "Manage markers": "Markierungen verwalten",
    "Manage markers…": "Markierungen verwalten…",
    "Waiting for pickup": "Wartet auf Abholung",
    "Needs power adapter": "Benötigt Netzteil",
    "Needs replacement battery": "Benötigt Ersatzakku",
    "e.g. Waiting for pickup": "z. B. Wartet auf Abholung",
    "A marker with this name exists already.": "Eine Markierung mit diesem Namen gibt es schon.",
    "All markers": "Alle Markierungen",
    "Without marker": "Ohne Markierung",
    "Show only laptops with this marker": "Nur Laptops mit dieser Markierung zeigen",
    "Click to set or remove this marker": "Klicken, um die Markierung zu setzen oder zu entfernen",
    "Colour:": "Farbe:",
    "Name:": "Name:",
    "Other…": "Andere…",
    "Marker colour": "Farbe der Markierung",
    "Could not save the markers: {error}": "Die Markierungen konnten nicht gespeichert werden: {error}",
    "Create a marker and set it on this laptop. Edit all markers under Markers → Manage markers…": (
        "Eine Markierung anlegen und bei diesem Laptop setzen. Alle Markierungen unter Markierungen → Markierungen verwalten… bearbeiten"
    ),
    "Delete marker": "Markierung löschen",
    "Delete the marker “{name}”?": "Die Markierung „{name}“ löschen?",
    "It is removed from {n} laptop(s).": "Sie wird bei {n} Laptop(s) entfernt.",
    "Edit marker": "Markierung bearbeiten",
    "Edit…": "Bearbeiten…",
    "New marker": "Neue Markierung",
    "New marker…": "Neue Markierung…",
    "New…": "Neu…",
    "Your own markers for laptops, e.g. what is still missing. They are only stored on this computer.": (
        "Eigene Markierungen für Laptops, z. B. was noch fehlt. Sie werden nur auf diesem Computer gespeichert."
    ),
    "Personal note, only stored on your computer": "Persönliche Notiz, die nur auf deinem Computer gespeichert wird",
    "Could not save the notes: {error}": "Notizen konnten nicht gespeichert werden: {error}",
    "Quick start": "Schnellstart",
    "User manual": "Handbuch",
    # Labdoo minimum requirements, manufacturing year
    "32-bit CPU: the Labdoo system needs 64-bit": "32-Bit-CPU: Das Labdoo-System braucht 64 Bit",
    "About {n} years old: Labdoo takes laptops up to 12 years": "Etwa {n} Jahre alt: Labdoo nimmt Laptops bis 12 Jahre",
    "Less than 3 GB: Labdoo needs at least 3 GB, better 4 GB": "Weniger als 3 GB: Labdoo braucht mindestens 3 GB, besser 4 GB",
    "No internal drive": "Kein internes Laufwerk",
    "Single-core CPU: too old for Labdoo": "Single-Core-CPU: zu alt für Labdoo",
    "Smaller than 120 GB: Labdoo needs at least 120 GB": "Kleiner als 120 GB: Labdoo braucht mindestens 120 GB",
    "Sold with Windows 7 or older: Labdoo takes laptops sold with Windows 8 or newer": (
        "Mit Windows 7 oder älter verkauft: Labdoo nimmt Laptops, die mit Windows 8 oder neuer verkauft wurden"
    ),
    "Below Labdoo's minimum requirements": "Unter den Mindestanforderungen von Labdoo",
    "Based on": "Grundlage",
    "BIOS date": "BIOS-Datum",
    "Battery made": "Akku hergestellt",
    "CPU launched": "CPU erschienen",
    "Display panel made": "Display hergestellt",
    "week {n}": "Woche {n}",
    "{year} or later": "{year} oder später",
    "Original Windows": "Windows ab Werk",
    "Windows 8 or newer": "Windows 8 oder neuer",
    "Windows 7 or older": "Windows 7 oder älter",
    "display panel": "Display",
    "battery": "Akku",
    "CPU launch, earliest possible": "Erscheinen der CPU, frühestens",
    "BIOS date, rough": "BIOS-Datum, grob",
    # stress test, battery
    "{t} °C under load, more than {limit} °C": "{t} °C unter Last, mehr als {limit} °C",
    "{t} °C under load: the cooling needs cleaning or new thermal paste (limit {limit} °C)": (
        "{t} °C unter Last: Kühlung reinigen oder Wärmeleitpaste erneuern (Grenze {limit} °C)"
    ),
    "only {v} % of its original capacity left": "nur noch {v} % der ursprünglichen Kapazität",
    # speaker test
    "Speakers": "Lautsprecher",
    "Play sound": "Ton abspielen",
    "Plays a short sound at 35 % volume, first on the left, then on the right speaker": (
        "Spielt einen kurzen Ton mit 35 % Lautstärke, erst auf dem linken, dann auf dem rechten Lautsprecher"
    ),
    "Audible": "Hörbar",
    "Not audible": "Nicht hörbar",
    "Optional: play a sound and say whether it was audible": "Optional: Ton abspielen und angeben, ob er hörbar war",
    "Checked on": "Geprüft am",
    "{serial} plays a sound: first left, then right.": "{serial} spielt einen Ton: erst links, dann rechts.",
    "Print labels": "Etiketten drucken",
    "Print labels…": "Etiketten drucken…",
    "Print labels of {n}": "Etiketten von {n} drucken",
    "Print the Labdoo labels of the selected laptops. With none selected, choose them in a list.": (
        "Druckt die Labdoo-Etiketten der ausgewählten Laptops. Ist keiner ausgewählt, werden sie in einer Liste ausgewählt."
    ),
    "Select the laptops whose labels you want to print. The labels open on labdoo.org in the browser; print them from there.": (
        "Laptops auswählen, deren Etiketten gedruckt werden sollen. Die Etiketten öffnen sich auf labdoo.org im Browser und werden dort gedruckt."
    ),
    "{n} laptop(s) without Labdoo ID are not listed.": "{n} Laptop(s) ohne Labdoo-ID werden nicht angezeigt.",
    "None of the selected laptops has a Labdoo ID yet. Tag them on labdoo.org first.": (
        "Keiner der ausgewählten Laptops hat schon eine Labdoo-ID. Zuerst auf labdoo.org taggen."
    ),
    "Opened the labels of {n} laptop(s) in the browser. Print them from there.": (
        "Etiketten von {n} Laptop(s) im Browser geöffnet. Von dort drucken."
    ),
    "{n} without Labdoo ID skipped.": "{n} ohne Labdoo-ID übersprungen.",
    "Import from Labdoo…": "Von Labdoo importieren…",
    "Add a laptop from labdoo.org by its Labdoo ID": "Laptop anhand seiner Labdoo-ID von labdoo.org hinzufügen",
    "Loading the list of dootronics from labdoo.org …": "Liste der Dootronics wird von labdoo.org geladen …",
    "{n} Labdoo ID(s) found, {m} status(es) updated.": "{n} Labdoo-ID(s) gefunden, {m} Status aktualisiert.",
    "{n} laptop(s) not found on labdoo.org (untagged).": "{n} Laptop(s) nicht auf labdoo.org gefunden (ungetaggt).",
    # Labdoo statuses (names as on the German Labdoo site)
    "Tagged with a Labdoo ID": "Unter einer Labdoo-ID registriert (getagged)",
    "Donated, waiting to pass quality assurance": "Gespendet, Installation und Qualitätskontrolle laufen",
    "Passed quality assurance": "Installation und Qualitätskontrolle abgeschlossen",
    "Assigned to an edoovillage, waiting to be shipped": "Einem Edoovillage zugeordet, wartet auf den Transport",
    "Deployed and being used": "Ausgeliefert und im Einsatz",
    "Waiting to be repaired or recycled": "Wartet auf Reparatur oder Recycling",
    "Recycled": "Recycled",
    "(Library) Checked out": "(Geräteverzeichnis) ausgeliehen",
    "(Library) Available": "(Geräteverzeichnis) verfügbar",
    "Deployed but not working": "Ausgeliefert, aber funktioniert nicht",
    "In transit going to an edoovillage": "Im Transit, auf dem Weg zu einem Edoovillage",
    "In transit going to a recycling factory": "Im Transit, auf dem Weg zum Recycling",
    "Dootronic was lost": "Laptop ging verloren",
    # drives
    "SMART attribute {n} below its limit": "SMART-Wert {n} unter dem Grenzwert",
    "SMART health check failed": "SMART-Gesundheitsprüfung fehlgeschlagen",
    "SMART not available": "SMART nicht verfügbar",
    "failed": "fehlgeschlagen",
    "interrupted": "unterbrochen",
    "not available": "nicht verfügbar",
    "not finished": "nicht beendet",
    "not supported by the drive": "vom Laufwerk nicht unterstützt",
    "passed": "bestanden",
    "self-test failed": "Selbsttest fehlgeschlagen",
    "self-test running": "Selbsttest läuft",
    "the drive reports a critical condition": "das Laufwerk meldet einen kritischen Zustand",
    "the drive reports a warning": "das Laufwerk meldet eine Warnung",
    "trouble spinning up ({n} retries)": "Probleme beim Anlaufen ({n} Wiederholungen)",
    "very slow: {v} MB/s while wiping": "sehr langsam: {v} MB/s beim Löschen",
    "worn out, {n} % of its rated life used": "verschlissen, {n} % der Lebensdauer verbraucht",
    "{n} % of its rated life used": "{n} % der Lebensdauer verbraucht",
    "{n} ({m} before the wipe)": "{n} ({m} vor dem Löschen)",
    "{n} I/O errors during the wipe": "{n} Ein-/Ausgabefehler beim Löschen",
    "{n} errors in the drive's error log": "{n} Fehler im Fehlerprotokoll des Laufwerks",
    "{n} error log": "{n} Fehlerprotokoll",
    "{n} problems": "{n} Probleme",
    "{n} reallocated sectors, {new} new during the wipe": "{n} umgelagerte Sektoren, {new} neu beim Löschen",
    "{n} self-test": "{n} Selbsttest",
    "{n} transfer errors": "{n} Übertragungsfehler",
    "{n} transfer errors (connector or cable)": "{n} Übertragungsfehler (Stecker oder Kabel)",
    "{n} uncorrectable errors": "{n} nicht korrigierbare Fehler",
    "{n} unreadable sectors": "{n} unlesbare Sektoren",
    "{n} unreadable sectors left after the wipe": "{n} unlesbare Sektoren nach dem Löschen",
    "{n} wipe speed": "{n} Geschwindigkeit beim Löschen",
    # photo page on the phone
    "Choose picture": "Bild auswählen",
    "Could not put the picture into the form: {error}": "Das Bild konnte nicht in das Formular eingefügt werden: {error}",
    "Done: the picture is in the form. Save the form on the computer.": "Fertig: Das Bild ist im Formular. Das Formular am Computer speichern.",
    "Laptop photo": "Laptop-Foto",
    "No picture received": "Kein Bild empfangen",
    "Only JPEG or PNG pictures": "Nur JPEG- oder PNG-Bilder",
    "Photo of": "Foto von",
    "Sending…": "Sende…",
    "Sent. Waiting for the form on the computer…": "Gesendet. Warte auf das Formular am Computer…",
    "Take photo": "Foto aufnehmen",
    "The picture is too large": "Das Bild ist zu groß",
    "The web server on the computer has stopped.": "Der Webserver auf dem Computer wurde beendet.",
    "Use this picture": "Dieses Bild verwenden",
    "Take or choose a picture of the laptop": "Foto des Laptops aufnehmen oder auswählen",
    "Waiting for the computer": "Warten auf den Computer",
    "Open “Create Dootronic” or the edit page of a dootronic in Firefox on the computer.": (
        "Auf dem Computer in Firefox „Dootronic erstellen“ oder die Bearbeiten-Seite eines Dootronics öffnen."
    ),
    "The form has a picture already": "Das Formular hat schon ein Bild",
    "To add another one, remove the picture in the form on the computer.": "Für ein weiteres Bild das Bild im Formular auf dem Computer entfernen.",
    "No form open on the computer.": "Auf dem Computer ist kein Formular geöffnet.",
    "The form on the computer has a picture already.": "Das Formular auf dem Computer hat schon ein Bild.",
    "Labtix by Labdoo volunteers (installers by thomsen, sanitize scripts by Javier Prieto Sabugo), based on antiX Linux by anticapitalista and the antiX team.": (
        "Labtix von Labdoo-Helfern (Installer von thomsen, Sanitize-Skripte von Javier Prieto Sabugo), basiert auf antiX Linux von anticapitalista und dem antiX-Team."
    ),
    "The laptop on the computer has changed. Check the name above and try again.": "Der Laptop auf dem Computer hat sich geändert. Namen oben prüfen und noch einmal versuchen.",
    "The laptop on the computer has changed. Check the name above before you use the picture.": "Der Laptop auf dem Computer hat sich geändert. Vor dem Verwenden des Bildes den Namen oben prüfen.",
    "Upload failed: {error}": "Hochladen fehlgeschlagen: {error}",
    "the laptop in the form on the computer": "dem Laptop im Formular am Computer",
}
