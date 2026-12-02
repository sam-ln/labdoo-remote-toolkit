# Labdoo Remote Toolkit

Client and server for checking and wiping laptops donated to Labdoo.

The client runs on an antiX USB stick. It joins the Wi-Fi, finds the server, checks the hardware and reports to the server. The server shows all laptops, their details, and can send commands to the ones that are still connected.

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

The list shows serial, model and status. The status says how many tests passed (`4/5 passed`), what the laptop is doing, and shows a progress bar while it is wiped.

Clicking a laptop shows two tabs:

- Information: device and hardware. Rows with an arrow expand on click (CPU name and threads, RAM modules, battery details, the single drives). Hovering a value shows a copy button.
- Tests: drives (SMART), battery, Wi-Fi, Bluetooth, stress test, each with a check mark or a red X. Click a test for its details. Bluetooth does not count when the laptop has no adapter.

The battery fails when the firmware reports it defect, or when it is likely defect: less than 10 Wh full capacity, or no charge increase after 5 minutes on AC, or two of these: 100 % health, health not reported, 0 cycles, charging at 0 %. All laptops are used, so a battery that reports itself as new is suspicious.

## Server commands

- wipe all drives except the boot stick, optionally shut down afterwards
- run any shell command
- re-run checks, reboot, shut down

Wiping overwrites every drive with `shred`, by default 2 passes of random data. Number of passes, random data or zeros, and a final zero pass can be set in the dialog. For SSDs the drive's built-in erase can be used instead: `nvme format` (crypto erase if supported) for NVMe, ATA Secure Erase via `hdparm` for SATA SSDs, `blkdiscard --secure` for eMMC. Many BIOSes freeze ATA security at boot; the client then suspends the laptop for 5 seconds to lift it. Drives without support are overwritten. Hard disks are always overwritten.

The client refuses to wipe if it cannot tell which drive it booted from. USB drives are never wiped unless `exclude_usb = no`.

## Downloads

See the releases page.

- `labdoo-rtk-server-*-windows-x64.exe` server for Windows
- `labdoo-rtk-server-*-linux-x86_64` server for Linux
- `labdoo-rtk-client-*-linux-x86_64.tar.gz` client for 64-bit antiX
- `labdoo-rtk-client-*-linux-i686.tar.gz` client for 32-bit antiX
- `Labtix_*_labdoo-rtk-*.iso` Labtix with the client installed, boots to RAM

## Setup

### Server

Start the exe. On first start it creates `labdoo-server.ini` in `%APPDATA%\LabdooRTK\` (Linux: `~/.config/labdoo-rtk/`) with a random access token and opens "Configure USB stick". A `labdoo-server.ini` next to the exe is used instead if present.

Allow the server through the Windows firewall (TCP 47810 incoming).

### USB stick

1. Download `Labtix_*_labdoo-rtk-*.iso` from the release.
2. Put it on a USB stick: copy it to a Ventoy stick, or write it directly (Etcher, Rufus in DD mode, `dd`).
3. Plug the stick into the server machine, open "Configure USB stick" in the server, enter the Wi-Fi name and password and press "Write to selected".

The server finds ISO files on mounted drives (Ventoy) and USB sticks the ISO was written to directly. Writing to a directly written stick needs administrator rights; the dialog offers "Restart as administrator". An ISO file can also be configured before it goes onto a stick ("Add ISO file").

Laptops boot the stick with "Labdoo Remote Toolkit (load to RAM)", the default entry. The whole ISO including the configuration is copied to RAM, so the stick can be pulled once the desktop appears and used on the next laptop.

The client finds the server via mDNS and UDP broadcast. If that fails it uses the server address from the configuration. It retries forever.

### How the configuration is stored

The ISO contains a fixed-size file `/boot/labdoo-rtk/client.ini`. The server overwrites it in place inside the .iso file or on the stick, without rebuilding the image. The client reads, in this order:

1. that file from the ISO (`/live/to-ram/boot/labdoo-rtk/client.ini` after booting to RAM)
2. `labdoo-client.ini` on the Ventoy or FAT partition of the stick ("Save as labdoo-client.ini" in the server)
3. `/etc/labdoo-rtk/labdoo-client.ini`

### Log on the laptop

When the Labtix desktop starts, a terminal window shows the client log live (`/tmp/labdoo-rtk-client.log`): every step, every command the client runs, and for Wi-Fi the networks in range, the connection state and the reason when it fails (not in range, wrong password, switched off, no driver). Closing the window does not stop the client; `labdoo-rtk-log` opens it again.

To check only the Wi-Fi step by hand:

```
sudo /opt/labdoo-rtk-client/labdoo-rtk-client -v --wifi-test
```

The client uses connman for Wi-Fi and never starts its own wpa_supplicant.

## Labtix ISO build

`packaging/labtix/build-iso.sh` takes the Labtix ISO from the Labdoo FTP (https://ftp.labdoo.org/download/install-disk/Labtix/), adds the client, bluez and nvme-cli, the empty configuration file, and a default boot entry that boots with `toram` after 5 seconds.

```
sudo packaging/labtix/build-iso.sh Labtix_3.01.iso labdoo-rtk-client-0.4.0-linux-x86_64.tar.gz Labtix_3.01_labdoo-rtk.iso [labdoo-client.ini]
```

CI downloads the newest Labtix from the FTP, builds the ISO and attaches it to the release on `v*` tags.

The build has two stages. The base root filesystem (Labtix, extra packages, Broadcom `wl` driver, client service) takes about 5 minutes and is cached (`BASE_CACHE`, and the GitHub Actions cache in CI); it is only rebuilt when the Labtix ISO or the packaging scripts change. The client binary goes into `/antiX/xtra.tgz`, which antiX unpacks over the root filesystem at boot, so a client change only repacks the ISO (seconds).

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

GitHub Actions (`.github/workflows/build.yml`) runs the tests and builds the client and server binaries on every push. The Labtix ISO is built on `main`, on tags and on manual runs. Pushing a `v*` tag creates a draft release with the binaries and the Labtix ISO attached. The Linux client is built in a Debian 11 container so it runs on antiX 21 and newer.

A manual run (Actions, build, Run workflow) can also write the ISO to a virtual disk on Windows and configure it through the raw device like the server does (`stick_test`).

## License

MIT
