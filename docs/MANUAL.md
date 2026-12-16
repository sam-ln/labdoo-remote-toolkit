# User manual

1. [Overview](#overview)
2. [Prepare the USB drive](#prepare-the-usb-drive)
3. [Start the laptops](#start-the-laptops)
4. [The server window](#the-server-window)
5. [Wipe the drives](#wipe-the-drives)
6. [Install the Labdoo system and content](#install-the-labdoo-system-and-content)
7. [Other commands](#other-commands)
8. [Fill the Labdoo form with the Firefox extension](#fill-the-labdoo-form-with-the-firefox-extension)
9. [Labdoo IDs](#labdoo-ids)
10. [Settings, data and versions](#settings-data-and-versions)
11. [Troubleshooting](#troubleshooting)

All pictures use made-up laptops.

## Overview

Download the server for your computer from the [releases page](https://github.com/sam-ln/labdoo-remote-toolkit/releases) and start it (no installation needed). On Windows, allow it through the firewall when Windows asks, for private networks.

On macOS, unzip `labdoo-rtk-server-…-macos-arm64.zip` (Apple silicon) or `…-macos-x86_64.zip` (Intel) and move the app to Applications. The app is not signed by Apple, so macOS blocks the first start: open System Settings → Privacy & Security and click **Open Anyway**. Allow incoming connections and access to the local network when asked.

At start, an introduction shows the three steps with a button for each. Tick "Don't show this again" to skip it; Help → Introduction opens it again.

![Introduction with the three steps](manual/intro.png)

## Prepare the USB drive

Click **Prepare USB Boot Device…** (top right of the main window, or File menu). You need a USB drive or SD card of 4 GB or more. On Windows, the server first restarts with administrator rights.

![Prepare USB Boot Device](usb.png)

Pick the drive at the top; both steps use it. Only USB drives and SD cards are listed, never your computer's own disks. Drives over 128 GB get a yellow notice, because they may be an external hard disk. **Refresh** looks again, **Eject** removes the drive safely. Plugged-in drives also show up by themselves.

### 1. Copy image

1. **Image:** "Download Labtix for server … from GitHub" takes the Labtix image that belongs to this server version (about 1.3 GB, downloaded once and kept for the next drives; an interrupted download goes on where it stopped; an older version is removed). "ISO file" uses an image you already have. An ISO that is not a Labtix image with the Remote Toolkit can still be copied after a warning.
2. **Method:**
   - *Write directly* - the usual choice. The drive then only holds Labtix. A direct write is read back and checked.
   - *Install Ventoy* - installs [Ventoy](https://www.ventoy.net), a boot menu that can hold several ISO files, and copies Labtix onto it. Ventoy is downloaded once after asking.
   - *Add to Ventoy* - shown and preselected when the drive already has Ventoy. Only the image is added; your other ISOs stay. If it already holds a Labtix image, you choose whether to replace it or keep both. Ventoy starts the copied image after 5 seconds (set in `ventoy/ventoy.json` on the drive; other settings there stay).
3. Click **Write to USB drive** and confirm that the drive is erased. The server checks that the image fits before it writes.

On macOS you are asked for your password, and there is no Ventoy install (adding to an existing Ventoy drive works). On Linux, start the server with `sudo`.

### 2. Configure image

- **Use LAN only:** the laptops use a network cable; no Wi-Fi is written.
- **Wi-Fi name (SSID)** and **Wi-Fi password** of the network the laptops should use (leave the password empty for an open network).
- **Only allow connections to this server (recommended in shared networks):** on by default. The drive then holds the fingerprint of this server's certificate, and the laptops refuse every other server. Turn it off only if the same drives should also work with other servers. The connection is always encrypted.
- **Configure server connection manually:** off by default, so the addresses of this computer, its port and its token are written. Tick it to enter another server's address, port and token.
- **Eject USB device after configuring:** on by default.

Click **Write configuration to USB drive**. If the drive holds more than one Labtix image (Ventoy), the button reads **Select target…** and lists them. A configured drive asks before its configuration is replaced. The line at the bottom confirms it. You can write a new configuration at any time, for example for another Wi-Fi, without copying the image again. Drives made with other tools (Rufus in DD mode, Etcher, an existing Ventoy drive with the Labtix ISO on it) work too.

![Settings for another server](manual/usb-other-server.png)

The ☰ button next to it holds:

- **Save configuration to file…:** saves it as `labdoo-client.ini` (for installing the client on an existing antiX system, see [Advanced](ADVANCED.md)).
- **Configure existing ISO file…:** writes the configuration into an ISO file, for example before you copy it to a drive yourself.

Copying and writing go on when you close the dialog; a notification tells you when they are done. **Cancel** stops them. Quitting the server while a drive is being prepared asks first.

## Start the laptops

1. Plug the USB drive into the laptop and switch it on.
2. Press the boot menu key right away, several times. Common keys:

   | Brand | Key |
   |---|---|
   | Lenovo | F12 (ThinkPad: Enter, then F12) |
   | HP | F9 (or Esc, then F9) |
   | Dell, Acer, Toshiba, Fujitsu | F12 |
   | ASUS | Esc or F8 |
   | Sony VAIO | F11, or the ASSIST button with the laptop off |
   | Samsung | F10 or Esc |

3. Choose the USB drive. The entry **Labdoo Remote Toolkit (load to RAM)** starts after 5 seconds.
4. When the desktop appears, everything is in memory: pull the USB drive and use it for the next laptop.

A window on the laptop shows what it is doing: connecting to the Wi-Fi, finding the server, the hardware checks and, later, the wipe with the time left. If something fails, the reason is written there (Wi-Fi not in range, wrong password, Wi-Fi switched off, no driver).

![Log window on a laptop](laptop.png)

### Commands on the laptop

The window has a status line at the top (server connection, and what runs: "testing: stress test 30/60s", "wiping 50 %, 1 h left", "installing 19 %"), the log in the middle and an input line (`labdoo>`) at the bottom. Commands typed there run on this laptop, also without a server. Tab completes, the line below shows the parameters of the command you type, and missing parameters are asked for. Commands run in the background, so the tests can run during a wipe. A wipe and an installation never run at the same time. Ctrl+C cancels a question, PageUp and PageDown scroll the log.

| Command | What it does |
|---|---|
| `help` | lists the commands; `help shred` explains one |
| `status` | connection to the server, what runs on the laptop, results |
| `test` | runs all hardware checks and tests |
| `shred` | wipes drives: `shred [all\|<drive>...] [random\|zeros] [<passes>] [shutdown\|stay-on] [ssd-erase]` |
| `install` | installs a Labdoo image and language package from a drive plugged into the laptop |
| `pause` | pauses the wipe or installation; `resume` goes on from there |
| `resume` | goes on with the paused wipe or installation |
| `cancel` | cancels the running or paused wipe or installation (asks first for a wipe) |
| `stop` | stops the running tests |
| `connect` | uses the server at this address: `connect 192.168.1.10` or `connect 192.168.1.10:47810`; `connect auto` finds it on the network again |
| `disconnect`, `reconnect` | leave the server (the laptop works on its own), connect to it again |
| `shutdown`, `restart` | switch the laptop off or restart it (asks first while a wipe or installation runs) |
| `exit` | closes the window; the client keeps running (reopen it with `labdoo-rtk-log` in a terminal) |

Program names open the program: `connman` (network and Wi-Fi), `zzzfm` (files), `terminal`, `gparted`, `gsmartcontrol`, `htop`, `sound`, `browser`, `debuglog` (the full client log). Other programs, such as `lsblk`, run with their output in the log.

`shred` alone asks which drives (Enter = all drives that may be wiped, never the boot drive), random data or zeros, how many passes (Labdoo standard: 3), whether to use an SSD's built-in erase, whether to shut down afterwards, and then for a last confirmation. With everything given, for example `shred sda random 3 stay-on`, it starts at once.

`install` alone looks on the drives plugged into the laptop for Labdoo images and language packages (in the folder layout of Labdoo's install disk, or an image folder anywhere) and lets you choose the drive, the image and the language package, then the disk to install on, the hostname and whether to shut down. You can also name everything: `install /media/USB/GENERIC_images/<image> /media/USB/wiki-archive/content_list/<package>.txt to sda hostname labdoo-000067212 stay-on`. Use `no-image` or `no-package` to install only one of them, `no-check` to leave out reading the image back.

What is started on the laptop shows on the server like anything started there.

**USB drive without server configuration:** when step 2 "Configure image" was skipped, the client does not look for a server. The window says so, the status line shows "Local only", and only the commands on the laptop work. To use the server, configure the USB drive in Prepare USB Boot Device, step 2.

The laptop and the server computer must be in the same network. The laptop finds the server by itself and keeps trying until it does; you can start the laptops before the server. Nothing is written to the laptop's disk or the USB drive.

## The server window

![Server window](server.png)

### The list

Each laptop appears with its serial number, model and status. The dot in the status column is green while the laptop is connected and grey when it is off or gone. The **Wiped** column shows a tick when the drives were wiped, a spinner with the percentage while they are being wiped and a red cross when a wipe failed or was stopped (hover it for details). The list keeps every laptop until you delete it, also after a restart of the server. Type in the filter field to search by serial number, model or status; click a column header to sort.

| Status | Meaning |
|---|---|
| `5/5 passed` | all checks done and passed (green) |
| `4/5 passed` (red) | a check failed; hover the line to see which |
| `testing: …` (blue) | the checks are running |
| `Wiping - ~1 h 6 min left` | the drives are being wiped |
| `Connection lost during stress test` | the connection broke during a check — often a sign of overheating or a crash |

Select several laptops with Ctrl or Shift to send a command to all of them; the buttons show how many laptops they act on. Right-click a laptop for the same commands and for **Copy all information**, **Copy as JSON**, the Labdoo page and **Delete record**.

### Markers

![Markers in the list and in the details](manual/markers.png)

Markers are your own notes on the state of a laptop, for example "Waiting for pickup", "Needs power adapter" or "Needs replacement battery". They are only stored on this computer and never sent to labdoo.org.

- **Set:** select a laptop; the **Markers** field between the information and the personal notes shows its markers. Click into the field to pick a marker from the list, or type its name and press Enter. A new name creates a new marker. The × on a marker removes it from the laptop.
- **List:** the first column shows one coloured dot per marker; hover it to see the names. It appears as soon as a laptop has a marker and is as wide as the most markers on one laptop.
- **Filter:** the box next to the filter field (shown while markers are in use) lists only the laptops with one marker, or those **Without marker**. The filter field also finds marker names.
- **File → Manage markers…** creates, edits (name and colour) and deletes markers. Deleting a marker removes it from all laptops.
- **Colour:** one of ten pastel colours or **Other…** for any colour.

A new list starts with three example markers in the language the server had at that moment; rename or delete them as you like. The export has the marker names.

### Information

The Information tab shows the device and its hardware. Rows with an arrow open on click: the model's product number and BIOS, CPU name and threads, each RAM module, battery details, each drive, and, while the laptop is connected, its IP address and client version under **Status**. Hover any value and click **Copy** to copy it. To copy everything as text or the raw data as JSON, right-click the laptop in the list.

**Labdoo's minimum requirements** are checked per value. If one is not met, a yellow ⚠ with the reason appears below it; there is no overall verdict, you decide.

- **CPU:** at least two cores and 64-bit (the Labdoo system is 64-bit only).
- **RAM:** at least 3 GB, better 4 GB.
- **Storage:** at least 120 GB internal.
- **Manufacturing year:** at most 12 years old, and sold with Windows 8 or newer. Laptops sold with Windows 8 or later carry the Windows key in the firmware; a Windows 7 key there means the laptop is older.

The **manufacturing year** comes from the production date of the built-in display panel. A panel date before the CPU came out is impossible and is skipped; then the battery's production date is used, if the battery reports one. Without either, the year the CPU came out is shown as "2016 or later", and only as a last resort the BIOS date (BIOS updates make it newer). Open the row to see all dates.

**Personal notes** below the tabs are for your own notes on the laptop. They are saved automatically, only on this computer, and are never sent to labdoo.org or put into the Labdoo form. The CSV export includes them.

Under **Battery** you find the battery's **design voltage** and the **highest voltage measured** since the laptop started (it rises while the battery charges). The higher of the two is shown in bold and goes into the Labdoo form.

### Tests

![Tests of a laptop with a failed battery](manual/tests.png)

Each test has a check mark, a red X, or a dash when it does not apply. Click a test for its details.

The tests run once when a laptop connects for the first time. When a laptop the list has tested before starts again (for example after the wipe), it only reads its information; **Re-run checks** runs the tests again.

With **Settings → Automatically test untested laptops** off (it is on by default), new laptops only send their information too; **Re-run checks** tests them. **Stop tests** (instead of "Re-run checks" while a selected laptop is testing) ends the running tests, including a drive self-test; the laptop stays untested. The tests are no task: they can run while the laptop wipes or installs, and tasks do not wait for them.

- **Drives:** every internal drive runs its short SMART self-test (1-2 minutes, while the other checks go on), and its SMART values are read. The boot USB drive is left out. The test fails when SMART or the self-test fails, the drive reports a critical condition or an SSD has used up its rated life. It warns at reallocated, unreadable or uncorrectable sectors, media errors, trouble spinning up, 90 % of an SSD's rated life used, 10 or more errors in the drive's error log, or 50 or more transfer errors (connector or cable). After a wipe the drive is judged again: SMART is read once more, I/O errors during the wipe and unreadable sectors left after it fail the drive, new reallocated sectors and an average speed under 20 MB/s (5 MB/s on eMMC) give a warning.
- **Battery:** passes only once its charge is seen rising on AC or falling on battery. Until then it shows a yellow **?**; a full battery needs the charger unplugged for a few minutes. It fails when the laptop reports it as defect, below 20 % of its original capacity (Labdoo's limit for replacing it), below 10 Wh capacity, under 30 minutes estimated runtime, or with no charge increase after 5 minutes on AC. Unplugging also gives a measured runtime instead of an estimate.
- **Wi-Fi:** the laptop connected or found networks.
- **Bluetooth:** the adapter switches on (the details show how many devices nearby it saw). Does not count when the laptop has no Bluetooth; fails when hardware is there but has no driver or is switched off.
- **Stress test:** 1 minute of full CPU load, as in Labdoo's Labtix. Up to 75 °C is fine, above that it shows a warning. 80 °C is the limit; up to 5 °C over it is tolerated with a warning, above 85 °C the test stops and fails: clean the fan or renew the thermal paste.
- **Speakers** (optional, does not count): click **Play sound**. The laptop plays a short chime at 35 % volume, first on the left, then on the right speaker. Then click **Audible** or **Not audible**.

## Wipe the drives

Select one or more connected laptops and click **Wipe drives…**.

![Wipe dialog](manual/wipe-dialog.png)

- The dialog lists every drive that will be wiped. The USB drive is never touched, and a laptop refuses to wipe when it cannot tell which drive it started from.
- **Passes / Write:** by default every drive is overwritten 3 times with random data, as Labdoo's Labtix does. More passes take longer.
- **Finish with a pass of zeros:** the drive ends up blank.
- **Use the drive's built-in erase on SSDs:** only shown when a selected laptop has an SSD. Uses the SSD's own erase command, which also reaches areas overwriting cannot. Faster and more thorough on SSDs; drives without it are overwritten instead. A laptop may go to sleep for a few seconds to unlock its SSD; some restart instead.
- **Shut down when all tasks are done:** switches the laptop off when its last task ended well (see [Tasks](#tasks)).
- Type `SHRED` to confirm. This cannot be undone.

While a laptop wipes, its progress and the estimated time left are shown in the list, above its details and on the laptop's screen. The estimate appears after about half a minute and gets better over time.

![A laptop being wiped](manual/wiping.png)

**Pause** halts the wipe; **Resume** goes on where it stopped (each pass is its own run, and a paused pass goes on from the last position the laptop reported). **Cancel task** ends it; the drives are only partly wiped and the laptop shows `WIPE CANCELLED`. An SSD's built-in erase that has already started runs to its end, because interrupting it can lock the drive. If the laptop is restarted or switched off during a wipe, the task shows as paused and resumes from the last position, as long as the same drives are in the laptop.

After the wipe, the result per drive is under **Wipe** in the Information tab, and the Labdoo form gets "Data has been securely wiped." (see below).

## Install the Labdoo system and content

The server can install Labdoo's base system (Ubuntu with the Labdoo setup) and a language package with the offline learning content on the laptops, over the network. It uses the same image and content files as Labdoo's install disk and does the same steps as the Labtix installer.

### Download the content

**File → Educational Content Manager…** lists what the Labdoo FTP server (ftp.labdoo.org) offers: the operating system images and the language packages (`EN_250`, `EN_DE_250`, ...; the number is the smallest disk in GB). Select an entry to see what it holds.

![Educational Content Manager](manual/content-manager.png)

- **Download** fetches the selected entries. The image is about 10 GB, a language package 30 to 120 GB. Downloads run in the background, also with the window closed; the status bar shows the progress, and the server tells you when they are done. An interrupted download goes on where it stopped. Every file is checked after the download (MD5 for the image, the built-in checksum of Kiwix files, a full test of the archives).
- **Check for updates** reads the list again; entries with a newer version show "update available". **Update all** downloads them.
- **Delete** removes entries from this computer. Files that another language package still uses are kept.
- **Location → Change…** picks another folder, for example on an external drive. If there is content in the old folder, the server asks whether to move it, copy it or leave it there.
- **Added by hand:** a language package works the same way: put its list into `wiki-archive/content_list/` and its files into `wiki-archive/wikis/<LANG>/` and `wiki-archive/kiwix/wikis/<LANG>/`.
- **Images added by hand:** copy a Clonezilla image folder anywhere into the content folder, for example an older Labdoo image from `22_04_LTS_archive` on the FTP server (also those for legacy BIOS) or an image you saved yourself. It shows up with the status "added manually" and can be installed like a downloaded one. The description says whether it starts in UEFI or legacy BIOS mode. Images with LVM, without gzip compression or from Clonezilla versions before partclone are listed but cannot be installed.
- **Write to drive…** copies the selected entries to a drive in the folder layout of Labdoo's install disk, next to what is on it already. The Labtix installer finds them there, and so does this toolkit (see "From a drive on the laptop" below). FAT drives are refused because they cannot hold files over 4 GB; use NTFS, exFAT or ext4.

### Install

Select one or more connected laptops and click **Install content…**.

![Install dialog](manual/install-dialog.png)

- **Disk:** the laptop's drive to install on. The USB drive is never offered.
- **Hostname:** `labdoo-` and the 9-digit Labdoo ID (`labdoo-000067212`), as Labdoo names its laptops. Without an ID the image keeps its own name.
- **Source:** *From this computer* streams the files from the server. *From a drive on the laptop* (one laptop at a time) searches the drives plugged into the laptop for Labdoo content and lists what it found; pick the drive.
- **System / Language package:** only what is downloaded or added by hand (or on the drive). **None** as system adds a language package to a laptop that already has the Labdoo system, so the system can be installed first and content added later.
- **Fragment size:** the data comes in pieces of this size (default 1024 MB, at least 64 MB). Each piece is held in the laptop's RAM, written to the disk, and then the position is saved. The installation can stop at any point and go on from the last saved piece. The dialog warns when a piece does not fit into the laptop's free RAM.
- **Estimate:** how long it takes and what limits the speed: the network (cable or Wi-Fi band on both sides, shared when several laptops install at once), the drive on the laptop (USB 2 or 3, hard disk or SSD), or the laptop's own disk (with the speed measured during the wipe, if there was one).
- **Check the written image (read back)** is on by default: after writing, the image is read back from the disk and compared. Turn it off to save a few minutes.
- Tick **All data on the selected disk will be erased** to confirm. Not needed when only adding a language package.

The current Labdoo image needs UEFI: the laptop must have started from the USB drive in UEFI mode. If it was started in legacy BIOS mode, no UEFI boot entry can be set and the dialog warns. Older images for legacy BIOS install in either mode; after the installation, switch the laptop to legacy BIOS (CSM) so it starts. The dialog warns in both cases.

While a laptop installs, the list and its details show the step (for example "Step 3 of 7: Checking partition sda2 - 40 %"), the fragment and how many are left, the speed and the time left. The percentage covers writing, the check and the language package.

![A laptop installing](manual/installing.png)

What happens on the laptop, in order:

1. The partition table of the image (GPT or MBR) is written, stretched to the size of the disk (Clonezilla's own tools).
2. Each partition is written from the image. The data is unpacked on the laptop as it arrives; nothing is stored on the USB drive.
3. Everything written is read back from the disk and compared with a checksum taken while writing (unless turned off).
4. The boot code of the image is written, the file systems are checked and enlarged to fill their partitions, and the UEFI boot entry is set (only in UEFI mode).
5. Hostname and a new machine ID are set.
6. The language package: the learning collections are unpacked to `/home/labdoo/Public/wikis/`, the Kiwix files copied to `/home/labdoo/Public/kiwix/wikis/` and checked, and the Firefox start pages set.
7. Owners and permissions of the Public folder are set as the Labtix installer does.

**Pause** halts the installation and **Resume** goes on from the last saved fragment on the same disk; **Cancel task** ends it. When the laptop restarts or is switched off during the installation, the task shows as paused and resumes the same way. A collection archive that was half unpacked is unpacked again from its start.

Afterwards, the Information tab shows the installed system and language packages under **Installation**, and the Firefox extension fills "Current operating system" with it, for example `Linux Mint 22.3 MATE (EN_250)`.

## Tasks

Wipes and installations are tasks. A laptop runs one task at a time; the others wait in its list. If a task would wait when you click **Wipe drives…** or **Install content…**, the dialog's button reads **Add task** instead of **Run**. With several laptops selected, every connected laptop gets the task. Wipes and installations started in the laptop's own window are listed too.

The **Tasks** tab in the details appears once a laptop has tasks. It has three parts:

- **Active:** the running task with its progress. **Pause** asks the laptop to pause it ("Pausing…" until the laptop has done so); **Resume** goes on from where it stopped; **Cancel task** ends it and the next task starts.
- **Scheduled:** the tasks waiting. **Up** and **Down** change the order, **Cancel task** removes one, **Clear scheduled** removes them all.
- **Previous:** ended tasks with their messages. **Retry** plans a failed or cancelled task again with the same settings (a failed installation goes on from its last state), **Run again** plans a done one again, **Remove** and **Clear** delete them.

Click a task to see its messages.

- A paused task holds the list until you resume or cancel it.
- When a task fails, the laptop waits: check the messages, then click **Continue with the next tasks** or **Retry**. The list shows "task failed, check it" in the status.
- Cancelling a task that has not started removes it. A task that ran stays in the list with its messages.
- **Shut down when all tasks are done** (off by default, only when the laptop has tasks) switches the laptop off after its last task ended well. When the last task fails or is cancelled, the box is cleared and the laptop stays on.
- With **Settings → Start tasks immediately** off, planned tasks wait until you click **Run tasks**.
- When the connection drops during a task, it shows **Connection lost**; when the laptop connects again, it tells how the task went. If the laptop was restarted or switched off meanwhile, the task is paused and can be resumed.

**File → Tasks Monitor…** lists the laptops with open tasks (and those whose tasks ended while the server runs): the active task and how many more are scheduled. Click a row to open the laptop's Tasks tab. Its buttons pause, resume or cancel the active task, clear the scheduled ones or run them; **Cancel all tasks** cancels every task of every laptop.

Rules: tasks only for connected laptops; one installation at a time; a second wipe is possible after a warning; the server warns before a wipe on a laptop that has an installation planned or running, or a system installed.

## Other commands

- **Run command…** runs a command as root on the selected laptops, for example `lsusb` to list USB devices. The output appears in the **Command log** below the details.

  ![Run command](manual/command.png)

  ![Command log with output](manual/command-log.png)

- **Re-run checks** runs all hardware checks and tests again, for example after plugging in a charger.
- **Stop tests** ends tests that are running; the laptop stays untested.
- **Reboot** / **Shut down** restart or switch off the laptops right away. If one of them is wiping or installing, the server asks first: do it anyway, only the others, or cancel.
- **Delete record** (or the Del key in the list) removes the laptops from the list (a connected laptop reappears with its next report). The question before it has a **Don't ask again** box; turn it back on in **Settings → Ask before deleting records**.
- **File → Export…** opens a list of the laptops (the selected ones are preselected, else all). **Export as CSV** saves a table for Excel or LibreOffice; **Export as JSON** saves everything the server knows about them (reports, Labdoo data, markers, notes).
- **File → Import…** reads such a JSON file, for example from another computer. If some laptops are in the list already, the server asks whether to overwrite their values or keep them.

## Fill the Labdoo form with the Firefox extension

### Install

In the server, click **Help → Get browser extension…**. Firefox opens the download; open the file and confirm the installation. (Or download `labdoo-rtk-firefox-….xpi` from the releases page and open it in Firefox.) The extension needs the server installed on the same computer and started at least once.

### Use

1. On platform.labdoo.org, open **Create Dootronic**.
2. Click the orange laptop in the Firefox toolbar (it may be under the puzzle piece).
3. Pick the laptop from the list; type in the search field to find it by serial number or model.
4. The popup closes and a box on the page shows the result ("form filled"). Fields marked red need a look.
5. Add a photo (see below), check the values and save the form on the website.

Or start from the server: select the laptop and click **Tag on labdoo.org** in the details. Firefox opens Create Dootronic, and the extension fills the form with that laptop and your default values. If the site asks you to log in first, the form is filled once it opens after the login. The request is used once and expires after an hour.

![Extension popup with the laptops from the server](extension.png)

From the laptop it fills: Model, Serial number, Device type, CPU speed, Number of cores, Memory, Hard drive, Battery duration, Volts (the higher of the battery's design and highest measured voltage) and Amp hours. A defect battery is entered as 0 minutes and 0 mAh. For a wiped laptop, Current operating system is set to `none` and "Data has been securely wiped." is added to the Technical notes.

### Photo with the phone

On Create Dootronic or on a dootronic's edit page (click **Edit** on its page first), open the **Smartphone image upload** tab in the popup.

1. The first time, the extension asks before it starts a small web server on your computer that other devices in the network can reach with the address in the QR code. Click **Start**. With **Don't ask again** ticked it starts right away next time; the question can be turned back on in **Default values…** under "Photos from the phone".
2. The popup shows a QR code and the address. Scan it with the phone's camera. Phone and computer must be in the same network; if the computer is in several networks, choose the phone's network under **Switch network**.
3. The phone shows the model and serial number of the laptop in the form. Tap **Take photo** or **Choose picture**, check the preview and tap **Use this picture**.
4. The picture goes into the form's image field, and the phone shows that it arrived. To add another picture, remove the one in the form first.

The phone always shows the laptop in the form you are working on: when you fill the form with another laptop, open the form for the next laptop or switch to another tab with the form, the name on the phone changes within a few seconds. A picture taken while the name was changing is not used; the phone asks you to check the name and try again. When no form is open in Firefox (another tab, the saved dootronic), or the form has a picture already, the phone shows that it is waiting and takes no picture.

The web server runs in the extension's helper program, a small program of its own that Firefox starts; the server window does not need to be open (the server only has to be started once after installing or updating it). The web server stops when you click **Stop web server**, close Firefox or after 30 minutes without use. The address contains a random code; pictures are only kept in memory until they are in the form. On Windows the firewall may ask once to allow the helper (`labdoo-rtk-firefox-host`) on private networks; allow it, or the phone cannot reach it.

### Default values

Everything else (status, hub, managers, address, keyboard, notes, …) can be filled with your own default values. Click **Default values…** in the popup.

![Default values](manual/extension-options.png)

The quickest way: fill one form by hand, then click **Save form as defaults** in the popup. Search fields (Source hub, Manager, Additional editors, Tagger, …) take the entry exactly as the site shows it after picking it, for example `Labdoo Hub Example (1234)`, one per line where several are allowed. The extension types the name and picks the matching result; if there is no match or more than one, the field is marked red and you pick it by hand.

The language of the extension can be chosen at the top of this page.

## Labdoo IDs

At the first start the server asks whether to load information from labdoo.org; later you change it in **Settings → Load information from labdoo.org** (off unless you said yes). The server then loads the Labdoo data right away, and the list shows each laptop's **Labdoo ID** (without the leading zeros) and its **Labdoo status** (S0, S1, …). A laptop without an ID shows "untagged". When the setting is off, the server never connects to labdoo.org, and the Labdoo columns, buttons and details are hidden.

- **In the details**, the Information tab has a Labdoo section with the ID (all 9 digits, e.g. `000067212`) and the full status name. **View on Labdoo website** opens the laptop's page. Double-clicking a laptop in the list does the same. A laptop without an ID shows **Tag on labdoo.org** instead (see [Firefox extension](#use)).
- **Update Labdoo data** loads the list of all dootronics from platform.labdoo.org (about 6 MB) and fills in the ID and status of every laptop whose serial number is on it. When a serial number belongs to several dootronics (entered twice), nothing is guessed: the message lists them, and you set the right one with **Import from Labdoo…**. The list is kept, so a laptop that connects later gets its ID right away. While the setting is on, this also happens at every start of the server, in the background; the result shows in the status bar.
- **Import from Labdoo…** adds laptops from labdoo.org with only their serial number, model, Labdoo ID and status. They stay grey until the laptop itself connects. A laptop that is already in the list gets the ID and status. Two ways:
  - **Labdoo IDs:** type or paste one or more IDs (separated by spaces, commas or new lines; links to a dootronic's page work too).
  - **All of a user:** enter a user ID (the number in the link to the profile, e.g. 0001) and click **Load**. The list shows that user's dootronics, newest first; the ones already in the server are grey. Select with click, Shift+click (range) and Ctrl+click (single ones), or with **Select all**, **All newer than this** and **All older than this** (from the clicked row, by Labdoo ID). Then click **Import**. The user ID is remembered.
- **Print labels…** opens a list of all laptops with a Labdoo ID, with the laptops selected in the list preselected. Select them the same way as in the import (Shift+click, Ctrl+click, **Select all**, **All newer than this**, **All older than this**), then **Print…** or **Save as PDF…**. The server loads the three labels (device, power adapter, battery compartment) of each laptop from labdoo.org and prints the label tables of that page as they are, without the website around them, made smaller to fit A4 as a browser does.
- **Firefox extension:** after you fill the form with the extension and save it on the website, the new Labdoo ID is stored with the laptop in the server.

## Settings, data and versions

- **Settings → Language:** system language, English or Deutsch. Takes effect after restarting the server.
- **Settings → Authenticate connecting devices (recommended in shared networks):** on by default. Laptops need the token from the USB drive. Off: any device in the network can connect as a laptop and download the educational content.
- **Settings → Devices can find this server automatically (mDNS):** on by default. The server announces itself in the network (mDNS and broadcast). Off: the laptops only use the server address written on the USB drive (USB dialog, "Configure server connection manually").
- **File → Open data folder:** settings, the list of laptops, downloaded USB images and Ventoy are kept there (`%APPDATA%\LabdooRTK\` on Windows, `~/Library/Application Support/LabdooRTK/` on macOS, `~/.config/labdoo-rtk/` on Linux). Copy the folder to keep the list when moving to another computer; it also holds the token and the server's certificate (`server.crt`, `server.key`), so the USB drives keep working. Without them, write the configuration onto the drives again. The educational content has its own folder, `Labdoo content` in your home folder unless changed in the Educational Content Manager.
- **Versions:** use the server, extension and USB image of the same release. USB drives from 0.19.0 or older cannot connect to newer servers (the connection is encrypted since then): copy the image again. Otherwise mixed versions still work, but some values may be missing; the server notes an outdated client in the laptop's Details, and the extension notes when it is older than the server. **Help → Check for updates** asks GitHub for a newer release and offers to open its page; **Help → Source code on GitHub** opens the project.

## Troubleshooting

**The laptop does not appear in the list.** Look at the laptop's screen:
- *Wi-Fi not connected* — check name and password (write the configuration again), and that the network is in range. Some old laptops only support 2.4 GHz.
- *No Wi-Fi interface / no driver* — connect a network cable instead; the laptop then uses the cable.
- *Server not found / connection timed out* — the server computer and the laptop must be in the same network. Guest networks often block devices from seeing each other. On Windows, check that the firewall allows the server (private network, TCP port 47810).
- *Server rejected us* — the USB drive was configured by another server. Write the configuration again from this server.

**The laptop does not start from the USB drive.** Try another boot menu key or USB port. In the laptop's setup (often F2 or Del), turn off Secure Boot, or turn on Legacy/CSM boot on older laptops.

**The installation does not start or stops.** "legacy BIOS mode": switch the laptop's setup to UEFI and start from the USB drive again, or use an older image for legacy BIOS. "does not fit in the free RAM": choose a smaller fragment size. "no data from the server": the laptop lost the network for several minutes; resume the installation once it is back. On Windows, the firewall must allow the server on private networks (the laptops fetch the files on TCP port 47812).

**The extension says there is no laptop data.** Start the server once on this computer, then restart Firefox.

**The phone cannot open the photo address.** Phone and computer must be in the same Wi-Fi (not a guest network). On Windows, allow the helper through the firewall (Windows Security → Firewall → Allow an app). If the popup shows **Switch network**, try the other addresses.

**A search field stays empty.** The name in your default values must match exactly one entry on the site. Open the field on the site, pick the entry by hand, then use "Save form as defaults".
