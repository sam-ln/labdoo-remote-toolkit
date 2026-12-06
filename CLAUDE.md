# CLAUDE.md

Notes for working on the Labdoo Remote Toolkit (`sam-ln/labdoo-remote-toolkit`).

## What it is

A tool for Labdoo volunteers to check, wipe and register many donated laptops at once. Independent, not an official Labdoo product.

- **Server** (`src/labdoo_rtk/server/`, PySide6): runs on the volunteer's computer (Windows, macOS, Linux). Lists the laptops with hardware and test results, wipes their drives remotely, prepares the USB stick (flash the Labtix ISO, write the client config), exports CSV.
- **Client** (`src/labdoo_rtk/client/`): headless, Linux only, runs on the laptops from a Labtix (antiX) live USB that loads to RAM. Joins Wi-Fi (connman), finds the server, sends reports, runs checks (drives/SMART, battery, Wi-Fi, Bluetooth, stress test) and wipes on command. Its log window on the laptop shows progress.
- **Firefox extension** (`extension/`): fills the "Create Dootronic" form on platform.labdoo.org with a laptop's data, read from the server's database through a native messaging helper (`labdoo_rtk`, `server/firefox.py`, bundled into the server binary).
  Photo with phone: the native helper runs a small web server (`server/photo.py`, stdlib `http.server` + `segno` for the QR code) while the extension's persistent background page holds `connectNative`; random token in the path, pictures in memory only, sent to the extension in base64 parts (1 MB message limit), follows the form in the active tab (`photo_page` from `photo.js`, `target_id` on the phone, 409 for a picture of the previous laptop), target `state` ready/no_form/no_slot (phone shows a waiting page and refuses pictures), stops on Stop, Firefox closing (helper ends with the connection, checked in `tests/host_check.py`) or 30 min idle; works with the server window closed. `extension/photo.js` puts the file into `files[field_picture_und_0]` and fires mousedown on Drupal's upload button. Create and edit page (`/node/N/edit`, same form id).
- **Markers** (not "tags": tagging means registering on labdoo.org): the user's own markers per laptop, only local. `markers` table (name, colour, position), `devices.markers` JSON id list, `meta.markers_seeded` (examples created once, in the language of that start, never translated later). GUI: first column with dots and no title (`MarkerDelegate`, width for the most markers on a laptop, hidden with the filter box while none is set), filter box (`DeviceProxy`), Zotero-like field between the information tabs and the notes (`MarkerField`: chips with ×, completer, a new name creates a marker), "File → Manage markers…", 10 pastel colours (`MARKER_COLORS`) or any colour; CSV column `markers`.
- **Export / import** (`server/transfer.py`): File → Export… picks laptops (`DevicePickDialog`), CSV (`present.csv_row`) or JSON (`format` "labdoo-rtk-devices", `format_version`, devices with the stored fields and marker names); File → Import… reads that JSON and asks whether to overwrite existing laptops (`Database.put_device`). When a stored field or the report changes, adapt `transfer.FIELDS`/export/import and `tests/test_transfer.py` too.
- **Labels**: Print labels… always opens the selection (list selection preselected), loads the tag-one-dooject page (`labdoo.parse_labels`, `html` = the page's table) and prints its label tables unchanged (`server/labels.py`: only the pictures are local, logo from labdoo.org, QR via segno with the link from the page's QR URL; style widths become attributes for Qt; Bootstrap's 14px/20px line height; 780 px scaled to the paper width like a browser, `gui.print_label_document`) with QPrinter or as PDF.
- **Network installer** ("Install Educational Content"): Educational Content Manager (`contentgui.ContentManagerDialog`, File menu) mirrors ftp.labdoo.org/download/install-disk in its layout into `content_dir` (`server/content.Store`: manifest/catalog in `.labdoo-rtk/`, `.part` + Range downloads, MD5/ZIM/gzip checks, update, delete, move/copy folder, write to a non-FAT drive, one background job thread, notifications). `ContentServer` (HTTP, `X-Labdoo-Token`, Range, port `content_port` = port+2) serves it. `InstallDialog`: disk, hostname (`labdoo-` + last 8 ID digits), image and/or language package (only downloaded ones, or found on a laptop drive via `install_probe` media), fragment size (`fragment_mb`, min 64), estimate (`server/estimate.py`), warnings (UEFI, RAM, disk size). Client `client/install.py`: fragments in RAM, partclone restore in Python with gzip restart points (`common/clonezilla.py`), state sent as `install_state` after each fragment (server keeps it in `devices.install_state`; "Resume installation"), otherwise Labdoo's own steps (ocs-expand-gpt-pt, ocs-resize-part, update-efi-nvram-boot-entry, hostname sed, tar+pigz, prefs.js, Kiwix copy, chmod/chown). `devices.installed` → `present.installed_text` → extension OS field "OS (lists)". Images put into the content folder by hand (any folder with a Clonezilla image, `layout.find_images`; state "manual", "added manually"/"manuell hinzugefügt"): old Labdoo images for legacy BIOS and own images; MBR via ocs-expand-mbr-pt, boot code (446 bytes of `sda-mbr`) and hidden data after the MBR, swap with UUID, raw `dd` partitions (`clonezilla.Raw`); boot mode from `sda-pt.sf` (`layout.image_boot`) for warnings; LVM, non-gzip and pre-partclone images listed but not installable. Write to drive puts images into `GENERIC_images/`. tar.gz content resumes per archive. Content lists: empty `none.txt` (Labdoo's "no content" choice) hidden, leading `/` in entries dropped, a Kiwix pattern takes only the newest date in the name (`layout.newest`); a newer date on the server is an update and replaces the old file.
- **Labtix ISO** (`packaging/labtix/build-iso.sh`): Labtix plus the client, bluez, nvme-cli, Atheros firmware, an empty config slot and a boot entry that loads to RAM; antiX's `network-check-antix` is commented out in the desktop startup files, so the connman window does not open at start.

## Layout

- `src/labdoo_rtk/common/`: protocol, discovery (mDNS + UDP beacon), config slot in the ISO, formatting, battery evaluation, `clonezilla.py` (partclone/gzip restore with resume), `content.py` (install-disk layout, content lists, plans).
- `src/labdoo_rtk/server/`: `gui.py` (window, USB dialog, intro), `backend.py` (WebSocket server), `db.py` (SQLite, WAL), `present.py` (texts for list/details/CSV), `flash.py` (USB disks, flashing, Ventoy), `stick.py` (find sticks/ISOs, write config), `firefox.py` (helper + registration), `photo.py` (phone photo web server), `transfer.py` (JSON export/import), `labels.py` (label sheet), `content.py` (content store, FTP, content web server), `contentgui.py` (content manager, install dialog), `estimate.py` (install time), `i18n.py` / `i18n_de.py`, `config.py`.
- `src/labdoo_rtk/client/`: `main.py`, `collectors/`, `shred.py`, `install.py` (network installer), `wifi.py` (incl. Broadcom `wl` build via DKMS).
- `tests/`: pytest (`content_fixture.py` makes partclone images and a fake FTP server); `tests/windows/raw_stick_check.py` and `tests/macos/stick_check.py` run in CI on real OSes.
- `docs/`: `MANUAL.md` (user manual with pictures), `ADVANCED.md` (install on antiX, from source, ISO, releases), screenshot scripts with mock data (`mock_server.py`, `*_screenshot.py/js`).
- `ci/web-ext/`: pinned web-ext with lockfile (`npm ci`), because `npx web-ext@8` once broke on a freshly published dependency.

## Commands

```
pip install ".[client,server]" pytest
QT_QPA_PLATFORM=offscreen pytest -q
python -m labdoo_rtk.server            # server from source
labdoo-rtk-client --report             # client checks once, JSON
web-ext lint --source-dir extension --warnings-as-errors
```

Python 3.9+. Server data: `%APPDATA%\LabdooRTK\`, `~/Library/Application Support/LabdooRTK/`, `~/.config/labdoo-rtk/` (a `labdoo-server.ini` next to the exe wins: portable mode).

## Build and release

- `.github/workflows/build.yml`: tests, client (Linux x86_64/i686 in Debian 11 containers), server (Windows exe, Linux binary, macOS `.app` zip for arm64 on `macos-15` and x86_64 on `macos-15-intel`), extension (lint, pack, sign on tags), ISO (main, tags, manual runs), release.
- Version lives in `src/labdoo_rtk/__init__.py` and `extension/manifest.json` (must match).
- `tag.yml`: when the version changes on main, it creates tag `v<version>` and dispatches `build.yml` on the tag.
- The release job publishes the release directly (not a draft), marks it latest, and writes notes: links to Quick start and the manual, plus the non-merge commits since the previous tag.
- Extension signing: unlisted on AMO with secrets `AMO_JWT_ISSUER` / `AMO_JWT_SECRET`; waits up to 15 minutes for Mozilla's approval (web-ext, then `ci/amo_fetch.py` asks the AMO API); without approval the release goes out without the XPI and with an `<!-- extension-pending -->` notice linking the last signed XPI, and `extension-sign.yml` (every 30 min, or by hand with a tag) adds the signed XPI and removes the notice; a rejected or missing upload fails the build; extension ID `labdoo-remote-toolkit@sam-ln`.
- macOS app is ad-hoc signed only (no Apple developer account); users click "Open Anyway" once.
- Never bump the version, merge a version change or start a release unless the user explicitly asks for it in that message; proposing one is fine, doing it is not. A merge of a PR with a version change starts a release (`tag.yml`).
- Usual flow when asked: "bump X and merge" means bump the version in both files, open a PR, merge it (merge commit), then watch the tag + release build.

## Conventions and preferences

- Texts in the app, README and docs: short, concise, plain, no AI tone. README in English.
- Separators in texts: " - " (hyphen) or a tab, never "·" or an em dash.
- Server and extension in English and German (`_()` with the English text as key, German in `i18n_de.py`; a test checks completeness and placeholders). Extension: `i18n.js` (`LRTK_DE`, `lrtkT`) and `_locales`. Client stays English only.
- Accent colour Labdoo orange `#f14e00` (extension `#d84600`). Icon: Labdoo laptop without the globe (CC BY-SA 3.0 attribution in README/About).
- No guessing in data: e.g. battery voltage shows design and highest measured voltage and uses the higher one; Labdoo IDs are only set automatically when exactly one dootronic has the serial.
- Only legally redistributable drivers/firmware in the ISO (Debian `non-free-firmware` firmware-atheros is fine; Broadcom `wl` is built on the laptop via DKMS, never shipped as a module).
- Labdoo form field names follow the English "Create Dootronic" page; the link stays `https://platform.labdoo.org/de/node/add/laptop`.
- Server, client and extension tolerate each other's missing or extra fields, so mixed versions keep working.
- Until 1.0.0: no explicit compatibility with older versions (no code for their data or behaviour, no re-judging old reports, no old field names or settings). Keep the structure that allows it later: optional fields, defaults for missing values, unknown actions answered, a version note. Database migrations for existing user data stay.
- When the user says "just locally", don't commit or push.

## Testing notes

- GUI tests run offscreen (`QT_QPA_PLATFORM=offscreen`).
- The extension was tested in a real Firefox (ESR + geckodriver + selenium) against a mock of the Labdoo form served via `network.dns.localDomains`; the popup is driven through a chrome-context toolbar click.
- CI checks flashing and configuring on a VHD (Windows, manual `stick_test` input) and on a disk image (macOS, every build; `authopen` is exercised as root).
- Screenshots in docs use made-up laptops (`docs/mock_server.py`); Qt at `QT_SCALE_FACTOR=1.5`.

## Labdoo website facts

- Labdoo ID: 9 digits with leading zeros (`000067212`); page `https://platform.labdoo.org/content/000067212` (404 if unknown).
- Public dashboard `https://platform.labdoo.org/content/dootronics-dashboard` (no login, ~66 MB, ~6 MB gzip) holds every dootronic: ID, status, hub, country, serial, model, date. Rows end with a free-text column `id:… status:… serialnumber:… pickmeup:… model:… createddate:…`. About 67,000 entries; ~7,000 placeholder serials ("unknown", "NA", …); ~1,000 serials on several IDs.
- `robots.txt` disallows crawlers, so downloads only happen on user request and only when "Allow connections to labdoo.org" is on.
- Labels: `https://platform.labdoo.org/content/tag-one-dooject?id=000067212&id=000067220` shows three labels (device, adapter, battery compartment) per ID on one page; repeated `id` keeps the order, unknown IDs are skipped, no login. `id_first`/`id_last` gives a range. Comma lists don't work.
- Statuses: S0 Tagged, S1 Donated (QA pending), S2 Passed QA, S3 Assigned to an edoovillage, S4 Deployed, S5 Waiting for repair/recycling, S6 Recycled, S7/S8 Library, S9 Deployed but not working, T1/T2 In transit, L1 Lost. German names are in `i18n_de.py`.

## History (main decisions)

- 0.7.x: QA sweep, Bluetooth firmware (firmware-atheros), Broadcom via DKMS, real-Firefox extension test, new icon, extension signing.
- 0.8–0.9: remote "Stop wipe", wipe progress and time left on server and client, quieter client log (debug log in `/tmp/labdoo-rtk-client-debug.log`), discovery that only advertises reachable physical adapters and a client that tries every discovered address and then the configured one, German translation, intro window, README/manual rewrite with screenshots, voltage without guessing.
- 0.9.2: web-ext pinned with a lockfile after an npm 404 broke the build.
- 0.10.0: Windows client removed; macOS server added (diskutil, `/dev/rdiskN`, `authopen` password prompt, Ventoy install not possible on macOS, adding to an existing Ventoy stick works).
- 0.10.1: releases published automatically with setup links and commit list.
- 0.11.0: Labdoo ID and Labdoo status per laptop (columns, editable in the details, "Update Labdoo IDs" from the public dashboard, "Import from Labdoo…", setting "Allow connections to labdoo.org" off by default); the extension stores the new ID back after the filled form is saved.
- 0.12.0: Labdoo data only when "Load information from labdoo.org" is on (asked once at first start; columns, buttons and details hidden otherwise), Labdoo section in the Information tab, no manual ID editing, "Update Labdoo data", import by several IDs or all dootronics of a user (dashboard `?u=`), "Tag on labdoo.org" (fill request file read by the extension's autofill content script, survives the login redirect), fill result only on the page, plain error messages for labdoo.org; battery passes only when seen charging/discharging (yellow "?" otherwise), fails under 30 min runtime, no 100 %/0-cycle heuristics; USB dialog keeps its settings over "Restart as administrator", asks replace/keep both for Labtix ISOs on Ventoy, no method choice on macOS; IP and client version under Status, column order Labdoo ID, Labdoo status, model, serial, status.
- 0.13.1 (0.13.0 was tagged but not released): print labels (tag-one-dooject page with repeated `id`), Del key deletes with "Don't ask again", online dot in the status column, Labdoo block first in the details, personal notes (local only), Help links to Quick start and manual, wipe default 3x random with SSD erase only shown for SSDs. Labdoo procedures: stress test 60 s, warning above 75 °C, stop/fail at 80 °C; battery fails under 20 % health; requirement warnings per row (3 GB RAM, 120 GB disk, 2+ cores 64-bit, at most 12 years, sold with Windows 8+ via MSDM), no overall verdict; manufacturing year from panel EDID, battery, CPU launch year, BIOS date (`common/age.py`); optional manual speaker test (`manual` column). Drives: short SMART self-test during the checks, wear/error-log/CRC limits, SMART read again after the wipe plus wipe speed and kernel I/O errors, judged on the server (`present.drive_findings`). The server's welcome says `tested`; such a client then only reads information ("Re-run checks" runs the tests).
- 0.14.0: photo with the phone (QR code in the extension popup, web server in the Firefox helper, the phone follows the laptop in the active form tab, "Use this picture").
- 0.14.1: phone page uses the full screen (big preview, placeholder, bigger buttons), waiting page without a form or with a picture already, photo web server runs until Firefox closes (not on tab close).
- 0.15.0: markers per laptop (local only): chips in the details, dots in the list, filter, "Manage markers…", pastel or custom colours, three example markers in the language of the first start.
- 0.16.0: Zotero-like marker field, marker dots as first column; Wiped column (tick, spinner + %, red cross) instead of the wipe in the status; right-click menu (copy information/JSON, commands, Labdoo page, delete), commands on several selected laptops with the count on the buttons, no question before reboot/shut down; File → Export… (CSV/JSON with selection) and Import…; Help → Check for updates / Source code; About with author, MIT and library credits; labels printed or saved as PDF without the website; extension popup with tabs (device data / smartphone upload), "Switch network" dropdown, cached device list with spinner, no horizontal scrollbar; client banner and clearer log, 5 °C tolerance over the 80 °C stress limit (warn, fail above 85 °C), battery hint "unplug the charged laptop", manufacturing year import fixed; ISO boots "Labdoo RTK (load to RAM)" by default (antiX bootmenu.cfg overrode it), ISO download shows rate and time left.
- 0.17.0: QA release: client stage details translated in the status, Wipe and Stop together for mixed selections (wipe skips laptops already wiping), Run command needs a command, translated dialog buttons, import ignores values of the wrong type and names other files plainly, disabled red buttons greyed, full marker placeholder, wider filter with clear button, client log aligned and without server lines for `--report`/`--wifi-test`; tests for actions on selections (`tests/test_gui_actions.py`).
- 0.18.2: edge-case fixes: old client on the stick blocked for images it cannot install, image not written onto the content drive, resume finds a renamed disk, last install state resent after reconnect, start page added when missing, hostname checked, downloads stop when the folder is full, content folder kept until a move worked and not recreated on a missing drive, damaged database set aside at start, label PDF errors shown, import cleans serials/colours.
- 0.18.1: images and language packages added by hand (legacy BIOS/MBR, own Clonezilla images), labels printed from the page's own tables, Labtix ISO cache (no GitHub lookup, resumable, kept for the sudo user), one notification when all downloads are done.
- 0.18.0: network installer (Install Educational Content): content manager with FTP mirror, resumable fragment streaming from the server or a drive on the laptop, read-back check, time estimate with bottleneck, progress with fragments in the details, installed system per laptop and in the extension's OS field.
