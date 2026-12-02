# User manual

## Server

On first start the server creates its settings and a random access token in `%APPDATA%\LabdooRTK\` (Linux: `~/.config/labdoo-rtk/`) and shows an introduction to the three steps. "Don't show this again" turns the introduction off; Help → Introduction opens it again. File → Open data folder opens the settings folder.

Allow the server through the Windows firewall (TCP port 47810 incoming), otherwise the laptops cannot reach it.

### The list

Each laptop that booted from the stick appears with its serial number, model and status. The status shows how many tests passed (`4/5 passed`) and what the laptop is doing. A green dot means the laptop is connected. While a laptop is wiped, a progress bar shows how far it is and the estimated time left.

### Details

Clicking a laptop shows two tabs:

- **Information:** model, manufacturing year, CPU with its generation, RAM, GPU, battery, power adapter voltage, drives. Rows with an arrow open on click. Hovering a value shows a copy button; "Copy all" copies everything as text.
- **Tests:** drives (SMART), battery, Wi-Fi, Bluetooth and a 3 minute stress test, each with a check mark or a red X. Click a test for its details.

The battery fails when the laptop reports it defect, or when it is likely defect: less than 10 Wh full capacity, no charge increase after 5 minutes on AC, or two of these: 100 % health, health not reported, 0 cycles, charging at 0 %. Laptops are used, so a battery that reports itself as new is suspicious.

Bluetooth does not count when a laptop has none. It fails when Bluetooth hardware is there but has no driver or is switched off.

The power adapter voltage is read from USB-C chargers. For other adapters it is the usual value for the brand (for example 19.5 V for HP), so check the label on the adapter.

### Commands

Select one or more connected laptops and use the buttons below the list:

- **Wipe drives…** erases every drive except the USB stick. By default each drive is overwritten twice with random data; the number of passes, zeros instead of random data and a final pass of zeros can be chosen. For SSDs the drive's own erase function can be used instead (NVMe format, ATA Secure Erase, eMMC secure discard); drives without it are overwritten, hard disks always. Type `SHRED` to confirm. "Shut down after the wipe" switches the laptop off when it is done.
- **Stop wipe** (shown while a laptop wipes) stops overwriting at once. A drive's own SSD erase that has started runs to its end, because interrupting it can lock the drive. The laptop then shows "wipe stopped" and stays on.
- **Run command…** runs a shell command as root on the laptops; the output is in the command log.
- **Re-run checks**, **Reboot**, **Shut down**.
- **Delete record** removes the laptop from the list.

The laptop refuses to wipe when it cannot tell which drive it started from. USB drives are never wiped.

File → Export CSV… saves all laptops as a table.

### Settings

Settings → Language: system language, English or Deutsch. The change applies after a restart of the server.

## USB stick

Prepare USB Boot Device has two steps. Writing to a stick needs administrator rights; the dialog offers "Restart as administrator" (Linux: start the server with `sudo`).

1. **Flash image.** The image is downloaded from the release that matches the server, or taken from an ISO file. "Write directly to the stick" erases the stick and writes the image. "Ventoy" installs [Ventoy](https://www.ventoy.net) (downloaded after asking) so the stick can hold other ISOs as well; if Ventoy is already on the stick, the image is only added and nothing is erased. Only USB drives are listed, and nothing is erased without confirming. **Eject** removes the stick safely.
2. **Configure client.** Wi-Fi name and password go onto the stick. Select the stick in the list and click "Write configuration". This can be repeated at any time, for example for another Wi-Fi, without flashing again.

Under "Advanced" are the server address used when the laptops cannot find the server on their own, the port, the stress test duration and the access token. "Configure an ISO file…" writes the configuration into an ISO file before it goes onto a stick; "Save as labdoo-client.ini…" saves it as a file.

Sticks made with other tools (Rufus in DD mode, Etcher, an existing Ventoy stick with the ISO copied on) show up in step 2 as well.

## Laptops

Start the laptop from the stick: switch it on and press the boot menu key (often F12, F9 or Esc; on some laptops F2 opens the setup where the boot order is set). The default entry "Labdoo Remote Toolkit (load to RAM)" starts after 5 seconds.

When the desktop appears, the stick can be pulled and used on the next laptop. A window shows what the laptop is doing: the Wi-Fi connection (or why it fails: not in range, wrong password, switched off, no driver), finding the server, the hardware checks and, during a wipe, the progress with the time left. Closing the window does not stop anything; `labdoo-rtk-log` in a terminal opens it again.

The laptop finds the server by itself in the same network and keeps trying until it does. Nothing is stored on the stick.

## Firefox extension

Install it from Help → Get browser extension… in the server, or download `labdoo-rtk-firefox-….xpi` from the releases page and open it in Firefox. The server must have been started once on the same computer: it installs the small helper the extension uses to read the laptop data.

Open "Create Dootronic" on platform.labdoo.org, click the orange laptop in the toolbar (it may be under the puzzle piece) and pick the laptop. A summary shows each field; fields that need attention are red.

Filled from the laptop: Model, Serial number, Device type, CPU speed, Number of cores, Memory, Hard drive, Battery duration, Volts and Amp hours. A defect battery is entered as 0 minutes and 0 mAh. For a wiped laptop, Current operating system is set to `none` and "Data has been securely wiped." is added to the Technical notes.

All other fields except the photo can have default values: open "Default values…" in the popup, or fill one form by hand and click "Save form as defaults". Search fields such as Source hub, Manager or Additional editors take the entry as the site shows it after picking it, for example `Labdoo Hub Example (1234)`. The extension types the name and picks the matching result; when there is none or more than one, the field is marked and has to be picked by hand.

The extension is in English and German; the language can be chosen at the top of the default values page.

## Versions

Use the server, extension and USB image of the same release. Different versions still work together, but some values may be missing: the server notes an outdated or newer client in the laptop's details and in the status bar, and the extension notes when it is older than the server.
