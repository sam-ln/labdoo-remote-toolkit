# Labdoo Remote Toolkit

The Labdoo Remote Toolkit helps you check, wipe and register several laptops donated to [Labdoo](https://www.labdoo.org) at the same time.

You run the server on your own computer. Each laptop starts from a USB drive with a modified version of Labtix, connects to the server on its own and reports its model, serial number, hardware and test results. From the server you wipe the laptops' drives remotely, install the Labdoo system with its learning content, and follow the progress. A Firefox extension then copies each laptop's data into the Labdoo form.

The server also prepares the USB drive. The drive is only needed to start a laptop: once it is running, pull the drive and start the next one, so one drive is enough for many laptops at once.

An independent tool by and for Labdoo volunteers, not officially endorsed by Labdoo.

## Components

### Server

The program you run on your own computer (Windows, macOS or Linux). It prepares the USB drive, lists every laptop that boots from it with its hardware and test results (drives, battery, Wi-Fi, Bluetooth, stress test), wipes the laptops' drives remotely and installs Labdoo's base system and language packages over the network (downloaded once from the Labdoo FTP server). Your own markers ("Waiting for pickup", "Needs power adapter", ...) show what is left to do.

![Server window with laptops, their test results and one laptop being wiped](docs/server.png)

### USB boot drive (Labtix with the client)

Labtix, Labdoo's antiX-based system, with the toolkit's client added. A laptop started from the drive joins the Wi-Fi, finds the server, runs the hardware checks and waits for the wipe. Its screen shows what it is doing. The whole drive is loaded into memory, so it can be pulled once the desktop appears and used on the next laptop.

![Log window on a laptop: Wi-Fi, server found, hardware checks, wipe progress](docs/laptop.png)

### Firefox extension

Fills the "Create Dootronic" form on platform.labdoo.org with a laptop's data from the server: model, serial number, CPU, memory, drive, battery and more, plus your default values for the other fields. Photos of the laptop can be taken with a phone: scan the QR code in the popup, take the picture, and it lands in the form's image field.

<img src="docs/extension.png" width="420" alt="Extension popup with the laptops and the fields it filled in">

## Quick start

1. **Server.** Download `labdoo-rtk-server-…-windows-x64.exe` from the [releases page](https://github.com/sam-ln/labdoo-remote-toolkit/releases) and start it. Allow it through the Windows firewall when asked.
2. **USB drive.** Plug in a USB drive and click **Prepare USB Boot Device…**. Click **Write to USB drive** (this erases the drive), then enter the Wi-Fi name and password and click **Write configuration to USB drive**. One drive works for any number of laptops.

   <img src="docs/usb.png" width="560" alt="Prepare USB Boot Device dialog">

3. **Laptops.** Start a laptop from the USB drive (boot menu key, often F12, F9 or Esc). It appears in the server's list after a minute. When the tests are done, select it and click **Wipe drives…**. The server computer and the laptops must be in the same Wi-Fi.
4. **Labdoo.org.** Install the extension (Help → Get browser extension… in the server). Open "Create Dootronic" on platform.labdoo.org, click the orange laptop in the Firefox toolbar and pick the laptop. Add a photo (Smartphone image upload tab in the popup), check the values and save.

## More

- [User manual](docs/MANUAL.md): the server window, tests, wiping, the USB dialog, the extension and its default values
- [Advanced](docs/ADVANCED.md): installing the client on an existing antiX system, running from source, building the ISO, releases

The server and the extension are in English and German.

## Credits

- [Labtix](https://platform.labdoo.org/node/135938), the system on the USB drive, is made by Labdoo volunteers: the Labdoo installers in Labtix 3 by thomsen, the sanitize and content scripts by Javier Prieto Sabugo (Labdoo Hub München).
- Labtix is based on [antiX Linux](https://antixlinux.com) by anticapitalista and the antiX team, which is based on Debian.
- Libraries in the programs: [Qt for Python (PySide6)](https://doc.qt.io/qtforpython/) (LGPL-3.0), [websockets](https://github.com/python-websockets/websockets) (BSD-3-Clause), [python-zeroconf](https://github.com/python-zeroconf/python-zeroconf) (LGPL-2.1), [ifaddr](https://github.com/ifaddr/ifaddr) (MIT), [psutil](https://github.com/giampaolo/psutil) (BSD-3-Clause), [segno](https://github.com/heuer/segno) (BSD-3-Clause, QR codes), [Python](https://www.python.org) (PSF License), bundled with [PyInstaller](https://pyinstaller.org) (GPL-2.0 with bootloader exception).
- [Ventoy](https://www.ventoy.net) (GPL-3.0) is downloaded from its GitHub releases only when chosen in the USB dialog.
- The ISO adds Debian packages to Labtix: bluez, nvme-cli and firmware-atheros, under their own licences.

## License

MIT (`LICENSE`), by sam-ln. The icon is based on the Labdoo logo, © Labdoo.org, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/), with the globe removed and redrawn; the icon files are CC BY-SA 3.0 as well. "Labdoo" is a trademark of Labdoo, Inc.
