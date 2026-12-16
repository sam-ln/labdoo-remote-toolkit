# Advanced

## Release files

- `labdoo-rtk-server-*-windows-x64.exe`, `…-macos-arm64.zip`, `…-macos-x86_64.zip`, `…-linux-x86_64`: server
- `Labtix_*_labdoo-rtk-*.iso`: Labtix with the client, boots to RAM (the server downloads and copies it to the USB drive)
- `labdoo-rtk-firefox-*.xpi`: Firefox extension, signed by Mozilla
- `labdoo-rtk-client-*-linux-x86_64.tar.gz`, `…-linux-i686.tar.gz`: client for existing antiX systems

## Client on an existing antiX system

On antiX with persistence the client can be installed without the ISO. Save a configuration from the server (Prepare USB Boot Device → Advanced → "Save as labdoo-client.ini…"), unpack the client and replace the `labdoo-client.ini` in it with yours, then:

```
tar xzf labdoo-rtk-client-*-linux-*.tar.gz
cd labdoo-rtk-client-*
cp /path/to/your/labdoo-client.ini .
sudo ./install.sh
```

The client then starts at boot as a service. Its log is `/tmp/labdoo-rtk-client.log`; every command it runs is in `/tmp/labdoo-rtk-client-debug.log`. To test only the Wi-Fi step:

```
sudo /opt/labdoo-rtk-client/labdoo-rtk-client -v --wifi-test
```

The client uses connman for Wi-Fi. With `exclude_usb = no` under `[shred]` it also wipes USB drives.

## Client configuration

The ISO contains a fixed-size file `/boot/labdoo-rtk/client.ini`. The server overwrites it in place inside the ISO file or on the USB drive, without rebuilding the image. The client reads, in this order:

1. that file (`/live/to-ram/boot/labdoo-rtk/client.ini` after booting to RAM)
2. `labdoo-client.ini` on the Ventoy or FAT partition of the USB drive
3. `/etc/labdoo-rtk/labdoo-client.ini`

Invalid values fall back to the defaults with a warning in the log.

## Server data

Settings (`labdoo-server.ini`; `content_dir`, `content_port` and `fragment_mb` for the installation), the database (`devices.sqlite3`, WAL mode, readable while the server runs), downloaded images, Ventoy and the Firefox helper live in `%APPDATA%\LabdooRTK\` (macOS: `~/Library/Application Support/LabdooRTK/`, Linux: `~/.config/labdoo-rtk/`). A `labdoo-server.ini` next to the exe is used instead if present (portable mode). `language` (`en`, `de` or empty for the system language) and `show_intro` are set from the menus.

## Network

The client finds the server via mDNS and a UDP broadcast beacon, then falls back to the address in its configuration. The server announces only connected physical adapters, not virtual ones (Hyper-V/WSL, VirtualBox, VMware, Docker), VPN tunnels or adapters without a DHCP address (169.254.x.x). The client tries every address it found (its own subnet first) and then the configured one, until a server accepts its token; a server that is unreachable, does not answer, rejects the token (for example another toolkit server in the same network) or has another certificate only moves it on to the next address. WebSocket over TLS on TCP 47810, broadcast on UDP 47811, content files for the installation over HTTPS on TCP 47812.

All connections use TLS with the server's self-signed certificate (`server.crt`/`server.key` in the data folder, created at the first start). With `fingerprint` in the client configuration (SHA-256 of the certificate, written by the USB dialog unless "Only allow connections to this server" is off) the client checks the certificate in the TLS handshake and sends nothing to another server. Discovery only proposes addresses; the fingerprint decides. Settings → Devices can find this server automatically (`advertise`) turns the announcement (mDNS and broadcast) off; the laptops then use the configured address. With `authenticate = no` in the server configuration (Settings → Authenticate connecting devices) the server and the content server accept any token.

## Network installation

`File → Educational Content Manager…` mirrors https://ftp.labdoo.org/download/install-disk/ into the content folder (`content_dir`, default `~/Labdoo content`) in the same layout: `GENERIC_images/<image>/` (Clonezilla image), `wiki-archive/content_list/*.txt` (language packages), `wiki-archive/wikis/<LANG>/*.tar.gz` and `wiki-archive/kiwix/wikis/<LANG>/*.zim`. `.labdoo-rtk/manifest.json` records which files are complete and checked, `.labdoo-rtk/catalog.json` the last list read from the FTP server. Downloads go to `.part` files and continue with HTTP range requests.

The server gives these files to the laptops over HTTPS on TCP 47812 (`content_port`, default port + 2), with the token in the `X-Labdoo-Token` header (unless authentication is off), range requests allowed. The client reads each slice of the image in fragments (`fragment_mb`, default 1024, at least 64): one fragment at a time is downloaded into RAM while the previous one is unpacked and written.

How a partition is written: each `sdaN.<fs>-ptcl-img.gz.aa, .ab, …` set is one gzip stream (pigz) holding one partclone image (header, bitmap of used blocks, the used blocks with a CRC32 after every group). The client decompresses it with zlib and writes each block to its place on the partition, checking the group checksums (`common/clonezilla.py`). pigz ends every 1 MB of input on a byte boundary (`00 00 FF FF`); after each fragment the client flushes the disk and stores such a point with the last 32 KB of output and the running checksums. The server keeps that state (`devices.install_state`), so after a crash, a lost connection or a restart the installation continues from the last stored point. Restart points are only used after a test decompression from them gave the same bytes as the real one.

The other steps are Labdoo's own: `ocs-expand-gpt-pt` (or `ocs-expand-mbr-pt` for MBR images) for the partition table, swap partitions with their saved UUID, the boot code from `sda-mbr` and on MBR disks the hidden data after the MBR (as `ocs-sr -j2`), read-back check of the written data (CRC32 with the page cache dropped), `ocs-resize-part`, `update-efi-nvram-boot-entry`, the hostname `sed` of the Labtix installer, `tar` with `pigz -d` for the collections, the Firefox `prefs.js` start pages, the Kiwix copy (checked with the ZIM file's own MD5) and the installer's `chmod`/`chown` commands. All these tools are in Labtix; a client on another antiX system needs pigz, partclone, parted, gdisk and Clonezilla's scripts for it. Image folders found anywhere in the content folder (any folder with `clonezilla-img`, or `parts` and `disk`) that were not downloaded by the server count as added by hand. Raw partitions (`sdaN.dd-ptcl-img.gz.*`, e.g. a BIOS boot partition) are written as they are. Not supported: LVM, other compression than gzip, images without partclone. The UEFI boot entry is only set on GPT disks when the laptop runs in UEFI mode.

## Running from source

```
pip install ".[client]"      # client
pip install ".[server]"      # server
labdoo-rtk-client --report   # run the checks once and print JSON
labdoo-rtk-server
pytest
```

Python 3.9 or newer. The client needs root for the serial number, SMART and wiping.

## Labtix ISO

`packaging/labtix/build-iso.sh` takes the Labtix ISO from https://ftp.labdoo.org/download/install-disk/Labtix/ and adds the client, bluez, nvme-cli, the Atheros/Qualcomm firmware, an empty configuration slot and a default boot entry that loads everything to RAM.

```
sudo packaging/labtix/build-iso.sh Labtix_3.01.iso labdoo-rtk-client-*-linux-x86_64.tar.gz Labtix_labdoo-rtk.iso [labdoo-client.ini]
```

Only redistributable Debian packages go into the image. Broadcom's `wl` driver is not shipped as a built module: the image has its source and the kernel headers, and the client builds it with DKMS on a laptop with a Broadcom card.

The base root filesystem (about 5 minutes) is cached with `BASE_CACHE` and only rebuilt when the Labtix ISO or the packaging scripts change. The client binary goes into `/antiX/xtra.tgz`, so a client change only repacks the ISO.

## Build and release

GitHub Actions (`.github/workflows/build.yml`) runs the tests and builds the binaries on every push; the ISO is built on `main`, on tags and on manual runs. A `v*` tag publishes a release with all files, links to the quick start and manual, and the commits since the previous tag (without merge commits). When the version in `src/labdoo_rtk/__init__.py` changes on `main`, `.github/workflows/tag.yml` creates the tag and starts the release build. With the `AMO_JWT_ISSUER` and `AMO_JWT_SECRET` secrets (an addons.mozilla.org API key) the extension is signed as an unlisted add-on; when Mozilla has not approved it within 15 minutes, the release goes out without it and with a note linking the previous signed version. `.github/workflows/extension-sign.yml` checks every 30 minutes, then adds the signed extension to the release and removes the note.

The extension ID is `labdoo-remote-toolkit@sam-ln`. Server, client and extension tolerate each other's missing or extra fields, so different versions keep working together.

## Screenshots

The screenshots in `docs/` and `docs/manual/` use made-up laptops (`docs/mock_server.py`). `docs/server_screenshot.py`, `docs/usb_screenshot.py` and `docs/manual_screenshots.py` make the server pictures (Qt, offscreen, `QT_SCALE_FACTOR=1.5`); `docs/extension_screenshot.js` and `docs/laptop_screenshot.js` make the extension and laptop pictures (Playwright).
