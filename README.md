# Labdoo Remote Toolkit

Client and server for checking and wiping laptops donated to Labdoo.

The client runs on an antiX USB stick. It joins the Wi-Fi, finds the server, checks the hardware and reports to the server. The server shows all laptops, their details, and can send commands to the ones that are still connected.

## What the client reports

- serial number, model, manufacturing year (estimate)
- CPU speed and cores, RAM
- dedicated GPU yes/no
- drives: size, SSD/HDD/NVMe, SMART status (boot stick excluded)
- battery: installed, defect, capacity in mAh, voltage, runtime estimate
- Wi-Fi and Bluetooth function
- 3 minute CPU load test with temperature and throttling
- keyboard layout (QWERTY/QWERTZ), only when the firmware contains a region code (HP, Lenovo)

Nothing is stored on the stick. The same stick can be used on any number of laptops.

## Server commands

- shred all drives except the boot stick, optionally shut down afterwards
- run any shell command
- re-run checks, reboot, shut down

Shredding: NVMe drives get `nvme format --ses=1`, SSDs `blkdiscard --secure`, everything else (and any fallback) `shred -n 1 -z`. The client refuses to shred if it cannot tell which drive it booted from. USB drives are never shredded unless `exclude_usb = no`.

## Downloads

See the releases page.

- `labdoo-rtk-server-*-windows-x64.exe` server for Windows
- `labdoo-rtk-server-*-linux-x86_64` server for Linux
- `labdoo-rtk-client-*-linux-x86_64.tar.gz` client for 64-bit antiX
- `labdoo-rtk-client-*-linux-i686.tar.gz` client for 32-bit antiX

## Setup

### Server

Start the exe. On first start it writes `labdoo-server.ini` to `%APPDATA%\LabdooRTK\` (Linux: `~/.config/labdoo-rtk/`). Set `token` there and restart. A `labdoo-server.ini` next to the exe is used instead if present.

Allow the server through the Windows firewall (TCP 47810 incoming, UDP 47811 outgoing broadcast, mDNS).

### Client stick

Boot the antiX stick with root persistence, copy the client archive onto it, then:

```
tar xzf labdoo-rtk-client-*-linux-*.tar.gz
cd labdoo-rtk-client-*
sudo ./install.sh
sudo nano /etc/labdoo-rtk/labdoo-client.ini   # wifi ssid/psk, token, server host
```

`install.sh` installs smartmontools, dmidecode, iw, bluez, nvme-cli and a few other packages, copies the client to `/opt/labdoo-rtk-client` and registers it as a sysvinit (or runit) service. After a reboot the client starts on its own.

The client finds the server via mDNS and UDP broadcast. If that fails it uses `host` from the config. It retries forever.

## Running from source

```
pip install ".[client]"      # client
pip install ".[server]"      # server
labdoo-rtk-client --report   # run the checks once and print JSON
labdoo-rtk-server
```

Python 3.9 or newer. The client needs root for serial number, SMART and shred.

## Build

GitHub Actions builds all binaries on every push (`.github/workflows/build.yml`). Pushing a `v*` tag creates a draft release with the binaries attached. The Linux client is built in a Debian 11 container so it runs on antiX 21 and newer.

## License

MIT
