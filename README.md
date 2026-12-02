# Labdoo Remote Toolkit

Check, wipe and register laptops donated to [Labdoo](https://www.labdoo.org): boot each laptop from a USB stick, see its hardware and test results on one computer, wipe its drives from there, and copy its data into the Labdoo form with one click.

An independent tool for Labdoo volunteers, not an official Labdoo product.

## Components

### Server

The program you run on your own computer (Windows or Linux). It prepares the USB stick, lists every laptop that boots from it with its hardware and test results (drives, battery, Wi-Fi, Bluetooth, stress test), and wipes the laptops' drives remotely.

![Server window with laptops, their test results and one laptop being wiped](docs/server.png)

### USB boot stick (Labtix with the client)

Labtix, Labdoo's antiX-based system, with the toolkit's client added. A laptop started from the stick joins the Wi-Fi, finds the server, runs the hardware checks and waits for the wipe. Its screen shows what it is doing. The whole stick is loaded into memory, so it can be pulled once the desktop appears and used on the next laptop.

![Log window on a laptop: Wi-Fi, server found, hardware checks, wipe progress](docs/laptop.png)

### Firefox extension

Fills the "Create Dootronic" form on platform.labdoo.org with a laptop's data from the server: model, serial number, CPU, memory, drive, battery and more, plus your default values for the other fields.

<img src="docs/extension.png" width="420" alt="Extension popup with the laptops and the fields it filled in">

## Quick start

1. **Server.** Download `labdoo-rtk-server-…-windows-x64.exe` from the [releases page](https://github.com/sam-ln/labdoo-remote-toolkit/releases) and start it. Allow it through the Windows firewall when asked.
2. **USB stick.** Plug in a stick and click **Prepare USB Boot Device…**. Click **Flash…** (this erases the stick), then enter the Wi-Fi name and password and click **Write configuration**. One stick works for any number of laptops.

   <img src="docs/usb.png" width="560" alt="Prepare USB Boot Device dialog">

3. **Laptops.** Start a laptop from the stick (boot menu key, often F12, F9 or Esc). It appears in the server's list after a minute. When the tests are done, select it and click **Wipe drives…**. The server computer and the laptops must be in the same Wi-Fi.
4. **Labdoo.org.** Install the extension (Help → Get browser extension… in the server). Open "Create Dootronic" on platform.labdoo.org, click the orange laptop in the Firefox toolbar and pick the laptop. Add a photo, check the values and save.

## More

- [User manual](docs/MANUAL.md): the server window, tests, wiping, the USB dialog, the extension and its default values
- [Advanced](docs/ADVANCED.md): installing the client on an existing antiX system, running from source, building the ISO, releases

The server and the extension are in English and German.

## License

MIT (`LICENSE`). The icon is based on the Labdoo logo, © Labdoo.org, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/), with the globe removed and redrawn; the icon files are CC BY-SA 3.0 as well. "Labdoo" is a trademark of Labdoo, Inc.
