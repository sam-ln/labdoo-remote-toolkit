# Labdoo Remote Toolkit

Client and server for checking and wiping laptops donated to Labdoo.

An independent tool for Labdoo volunteers, not an official Labdoo product.

The client runs on an antiX USB stick. It joins the Wi-Fi, finds the server, checks the hardware and reports to the server. The server shows all laptops, their details, and can send commands to the ones that are still connected.

![Server window: laptops with their test results, one being wiped, details of the selected laptop](docs/server.png)

## What the client reports

- serial number, model, manufacturing year (estimate)
- CPU speed and cores, RAM
- GPU: integrated or the name of the dedicated one
- drives: size, SSD/HDD/NVMe, SMART status (boot stick excluded)
- battery: capacity in mAh and Wh, health, cycles, voltage, runtime estimate, whether it charges
- Wi-Fi and Bluetooth function
- 3 minute CPU load test with temperature and throttling

Nothing is stored on the stick. The same stick can be used on any number of laptops.

## Server

The list shows serial, model and status. The status says how many tests passed (`4/5 passed`) and what the laptop is doing. While a laptop is wiped it shows a progress bar with the estimated time left (from the speed so far; the slowest drive decides) and the test score.

Clicking a laptop shows two tabs:

- Information: device and hardware. Rows with an arrow expand on click (CPU name and threads, RAM modules, battery details, the single drives). Hovering a value shows a copy button.
- Tests: drives (SMART), battery, Wi-Fi, Bluetooth, stress test, each with a check mark or a red X. Click a test for its details. Bluetooth does not count when the laptop has no adapter. It fails when Bluetooth hardware is found but has no driver or firmware, or is switched off; the details list the USB IDs and kernel messages.

The battery fails when the firmware reports it defect, or when it is likely defect: less than 10 Wh full capacity, or no charge increase after 5 minutes on AC, or two of these: 100 % health, health not reported, 0 cycles, charging at 0 %. All laptops are used, so a battery that reports itself as new is suspicious.

## Server commands

- wipe all drives except the boot stick, optionally shut down afterwards
- stop a running wipe ("Stop wipe" replaces "Wipe drives…" while the laptop wipes). Overwriting stops at once; a running built-in SSD erase finishes first, because interrupting it can leave the drive locked. The laptop then shows "wipe stopped" and is not shut down.
- run any shell command
- re-run checks, reboot, shut down

At start an introduction explains the three steps (prepare a USB stick, check and wipe the laptops, import them to Labdoo.org) with buttons for the USB stick and the extension. "Don't show this again" turns it off; Help → Introduction opens it again.

Help → "Get browser extension…" opens the Firefox extension of the same release in Firefox (or the default browser).

The server and the Firefox extension are in English and German. They follow the system (browser) language; Settings → Language in the server and the language choice on the extension's options page override it. The server applies a change after a restart. The client on the laptops is English only.

Wiping overwrites every drive with `shred`, by default 2 passes of random data. Number of passes, random data or zeros, and a final zero pass can be set in the dialog. For SSDs the drive's built-in erase can be used instead: `nvme format` (crypto erase if supported) for NVMe, ATA Secure Erase via `hdparm` for SATA SSDs, `blkdiscard --secure` for eMMC. Many BIOSes freeze ATA security at boot; the client then suspends the laptop for 5 seconds to lift it. Drives without support are overwritten. Hard disks are always overwritten.

The client refuses to wipe if it cannot tell which drive it booted from. USB drives are never wiped unless `exclude_usb = no`.

## Downloads

See the releases page.

- `labdoo-rtk-server-*-windows-x64.exe` server for Windows
- `labdoo-rtk-server-*-linux-x86_64` server for Linux
- `labdoo-rtk-client-*-linux-x86_64.tar.gz` client for 64-bit antiX
- `labdoo-rtk-client-*-linux-i686.tar.gz` client for 32-bit antiX
- `Labtix_*_labdoo-rtk-*.iso` Labtix with the client installed, boots to RAM
- `labdoo-rtk-firefox-*.xpi` Firefox extension that fills the Labdoo form

## Setup

### Server

Start the exe. On first start it creates `labdoo-server.ini` in `%APPDATA%\LabdooRTK\` (Linux: `~/.config/labdoo-rtk/`) with a random access token and opens "Prepare USB Boot Device". A `labdoo-server.ini` next to the exe is used instead if present.

Allow the server through the Windows firewall (TCP 47810 incoming).

### USB stick

Plug the stick into the server machine and open "Prepare USB Boot Device…". Flashing needs administrator rights (Linux: root); the dialog offers "Restart as administrator".

1. Flash image. Choose the image: download the Labtix ISO matching the server version from the GitHub releases (tag `v0.5` or `v0.5.0`), or pick an ISO file. Choose the method: write it directly to the stick, or install Ventoy and copy the ISO onto it. Ventoy is not bundled; it is downloaded from github.com/ventoy/Ventoy when first needed, after asking. Only USB disks are listed, never the system disk, and the stick is erased only after confirming. A direct write is read back and compared.
2. Configure client. Enter the Wi-Fi name and password, select the stick and press "Write configuration".

Under "Advanced" are the server address used when discovery fails, port, stress test duration, token, "Configure an ISO file…" (before it goes onto a stick) and "Save as labdoo-client.ini…".

Sticks prepared elsewhere (Etcher, Rufus in DD mode, `dd`, an existing Ventoy stick with the ISO copied on) work too: they show up in step 2.

Laptops boot the stick with "Labdoo Remote Toolkit (load to RAM)", the default entry. The whole ISO including the configuration is copied to RAM, so the stick can be pulled once the desktop appears and used on the next laptop.

The client finds the server via mDNS and UDP broadcast. The server announces only connected network adapters, not virtual ones (Hyper-V/WSL, VirtualBox, VMware, Docker), VPN tunnels or adapters without a DHCP address (169.254.x.x), with the one that has the default route first. The client tries the addresses in its own subnet first, then the others, then the server address from the configuration. It retries forever.

### How the configuration is stored

The ISO contains a fixed-size file `/boot/labdoo-rtk/client.ini`. The server overwrites it in place inside the .iso file or on the stick, without rebuilding the image. The client reads, in this order:

1. that file from the ISO (`/live/to-ram/boot/labdoo-rtk/client.ini` after booting to RAM)
2. `labdoo-client.ini` on the Ventoy or FAT partition of the stick ("Save as labdoo-client.ini" in the server)
3. `/etc/labdoo-rtk/labdoo-client.ini`

### Data

Everything the laptops report is kept in `devices.sqlite3` in the app data folder (`%APPDATA%\LabdooRTK\`, Linux: `~/.config/labdoo-rtk/`), together with the command history. The database uses WAL mode, so other programs can read it while the server runs. Downloaded ISOs and Ventoy are kept in `images\` and `ventoy\` there. File > "Open data folder" opens the folder.

### Firefox extension

The extension copies a laptop's data into the "Create Dootronic" form on platform.labdoo.org. Open the form, click the toolbar button and pick the laptop from the list.

<img src="docs/extension.png" width="420" alt="Extension popup: the list of laptops and the fields it filled in">

It fills Model, Serial number, Device type, CPU speed, Number of cores, Memory, Hard drive, Battery duration (the server's runtime estimate), Volts (the power adapter's voltage: read from USB-C chargers, otherwise the usual value for the brand, e.g. 19.5 V for HP, so check the adapter label) and Amp hours. A battery the server marks as defect or likely defect is entered with 0 minutes and 0 mAh. For a wiped laptop, Current operating system is set to `none` and "Data has been securely wiped." is added to the Technical notes; otherwise Current operating system stays empty.

Every other field except the photo can have a default value (Add-ons > Labdoo RTK > Options). The quickest way to set them is to fill one form by hand and press "Save form as defaults" in the toolbar popup. For search fields like Source hub, Manager or Additional editors, the extension types the name, waits for the results and picks the matching entry, so the field ends up as `Name (id)`. If there is no result or more than one match, the field is marked in the summary and has to be picked by hand.

Firefox cannot read files, so the server installs a small helper (`firefox\` in the app data folder) and registers it with Firefox every time it starts. The helper only reads the database. Start the server once on the computer before using the extension.

Unsigned extensions only stay installed in Firefox Developer Edition, Nightly or ESR with `xpinstall.signatures.required` set to `false`; regular Firefox can load them until the next restart via `about:debugging`. When the repository has `AMO_JWT_ISSUER` and `AMO_JWT_SECRET` secrets (an addons.mozilla.org API key), tagged builds are signed as an unlisted add-on and install everywhere.

### Versions

Server, client and extension can run different versions. Unknown fields are ignored and missing ones are left empty. The device details show the client version and note when it is older than the server. When a client is newer than the server, the status bar says so. The extension popup notes when it is older than the server.

### Log on the laptop

When the Labtix desktop starts, a terminal window shows the client log live (`/tmp/labdoo-rtk-client.log`): each step and its result, for Wi-Fi the networks in range and the reason when connecting fails (not in range, wrong password, switched off, no driver), and during a wipe the drives, the progress every 30 seconds with the estimated time left, and the result. Lines that repeat (the battery state, retries) appear once. Every command the client runs is in `/tmp/labdoo-rtk-client-debug.log`. Closing the window does not stop the client; `labdoo-rtk-log` opens it again.

To check only the Wi-Fi step by hand:

```
sudo /opt/labdoo-rtk-client/labdoo-rtk-client -v --wifi-test
```

The client uses connman for Wi-Fi and never starts its own wpa_supplicant.

## Labtix ISO build

`packaging/labtix/build-iso.sh` takes the Labtix ISO from the Labdoo FTP (https://ftp.labdoo.org/download/install-disk/Labtix/), adds the client, bluez, nvme-cli and the Atheros/Qualcomm firmware, the empty configuration file, and a default boot entry that boots with `toram` after 5 seconds.

Only redistributable packages from Debian go into the image. Labtix already has firmware for most Wi-Fi and Bluetooth chips; `firmware-atheros` (Debian non-free-firmware) adds the missing Atheros/Qualcomm one. Broadcom's `wl` driver is not shipped as a built module: the image has the source (from Labtix) and the kernel headers, and the client builds `wl` with DKMS on the laptop when it finds a Broadcom card (a few seconds to a minute).

```
sudo packaging/labtix/build-iso.sh Labtix_3.01.iso labdoo-rtk-client-0.5.0-linux-x86_64.tar.gz Labtix_3.01_labdoo-rtk.iso [labdoo-client.ini]
```

CI downloads the newest Labtix from the FTP, builds the ISO and attaches it to the release on `v*` tags.

The build has two stages. The base root filesystem (Labtix, extra packages, kernel headers, client service) takes about 5 minutes and is cached (`BASE_CACHE`, and the GitHub Actions cache in CI); it is only rebuilt when the Labtix ISO or the packaging scripts change. The client binary goes into `/antiX/xtra.tgz`, which antiX unpacks over the root filesystem at boot, so a client change only repacks the ISO (seconds).

### Existing antiX installs

On an antiX system with persistence the client can also be installed without the ISO:

```
tar xzf labdoo-rtk-client-*-linux-*.tar.gz
cd labdoo-rtk-client-*
sudo ./install.sh
```

## Running from source

```
pip install ".[client]"      # client
pip install ".[server]"      # server
labdoo-rtk-client --report   # run the checks once and print JSON
labdoo-rtk-server
```

Python 3.9 or newer. The client needs root for serial number, SMART and shred.

## Build

GitHub Actions (`.github/workflows/build.yml`) runs the tests and builds the client and server binaries on every push. The Labtix ISO is built on `main`, on tags and on manual runs. Pushing a `v*` tag creates a draft release with the binaries, the Firefox extension and the Labtix ISO attached. When the version in `src/labdoo_rtk/__init__.py` changes on `main`, `.github/workflows/tag.yml` creates the tag `v<version>` and starts that release build; it can also be started by hand (Actions, tag, Run workflow) to tag the current version. The Linux client is built in a Debian 11 container so it runs on antiX 21 and newer.

A manual run (Actions, build, Run workflow) can also write the ISO to a virtual disk on Windows and configure it through the raw device like the server does (`stick_test`).

## License

The code is under the MIT license (`LICENSE`).

The icon (`extension/icon.svg`, `packaging/icon.ico`, `src/labdoo_rtk/server/icon.py`) is based on the Labdoo logo, © Labdoo.org, licensed under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) ([Labdoo logos](https://platform.labdoo.org/content/labdoo-logos)). Changes: the globe was removed and the laptop redrawn as a vector graphic. The icon is licensed under CC BY-SA 3.0 as well. "Labdoo" is a trademark of Labdoo, Inc.
