// Screenshot of the client's log window on the laptop (made-up laptop and network).
//   node docs/laptop_screenshot.js docs/laptop.png   (needs Playwright)
const { chromium } = require('playwright');
const OUT = process.argv[2];
const log = `09:58:09 INFO    Wi-Fi connected: 'Labdoo-Hub' on wlan0, IP address 192.168.0.121
09:58:09 INFO
09:58:09 INFO    ========== Find server ==========
09:58:09 INFO    looking for the server on the network (mDNS and broadcast, 6 s)
09:58:10 INFO    discovered server at 192.168.0.35:47810 (mdns)
09:58:10 INFO
09:58:10 INFO    ========== Connect to server ==========
09:58:10 INFO    connecting to wss://192.168.0.35:47810/ws (attempt 1)
09:58:10 INFO    registered with server as PF0KX3LM
09:58:10 INFO
09:58:10 INFO    ========== Hardware checks ==========
09:58:11 INFO    report: model ThinkPad T470 (20HD0001GE); CPU i5-7300U 3.5 GHz 2 cores; RAM 8192 MB
09:58:11 INFO    report: battery 3720 mAh, defect False; keyboard QWERTZ; year 2017
09:58:14 INFO    report: drives nvme0n1 256.1 GB NVMe SSD SMART OK, sda 32.0 GB SSD (boot) SMART skipped (boot device)
09:58:26 INFO    report: wifi works=True (connected via wlan0); bluetooth works=True (powered, 3 devices seen)
10:01:27 INFO    report: stress test OK
10:01:27 INFO    stage: done all checks finished
10:02:40 INFO    command 3f1c2a9e81b4: shred
10:02:40 INFO
10:02:40 INFO    ========== Wipe ==========
10:02:40 INFO    wipe: targets: nvme0n1 (NVMe SSD, 256.1 GB)
10:02:40 INFO    wipe: method: 2x random data
10:02:40 INFO    wipe: [nvme0n1] start: NVMe SSD SAMSUNG MZVLW256HEHP 256.1 GB
10:02:40 INFO    wipe: [nvme0n1] $ shred -v -n 2 /dev/nvme0n1
10:03:10 INFO    wipe progress: 6 % (nvme0n1 6%), ~8 min left
10:03:40 INFO    wipe progress: 12 % (nvme0n1 12%), ~7 min left
10:04:10 INFO    wipe progress: 18 % (nvme0n1 18%), ~7 min left`;
(async () => {
  const b = await chromium.launch();
  const page = await b.newPage({ viewport: { width: 1000, height: 600 }, deviceScaleFactor: 2 });
  const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');
  const lines = esc(log).replace(/(=+ [^=]+ =+)/g, '<b>$1</b>');
  await page.setContent(`<!doctype html><html><head><style>
    body { margin: 0; background: linear-gradient(135deg, #3b5b7a, #20324a); font: 13px/1.35 "DejaVu Sans Mono", monospace; }
    .win { position: absolute; left: 24px; top: 20px; right: 24px; bottom: 20px; border-radius: 6px; overflow: hidden; box-shadow: 0 10px 30px rgba(0,0,0,.45); background: #1d1f21; }
    .bar { background: #dfe3e8; color: #222; font: bold 13px sans-serif; padding: 6px 10px; text-align: center; }
    .menu { background: #eceff2; color: #333; font: 12px sans-serif; padding: 3px 10px; border-bottom: 1px solid #c8cdd3; }
    pre { margin: 0; padding: 8px 10px; color: #e6e6e6; white-space: pre-wrap; word-break: break-all; }
    b { color: #ffb36b; font-weight: normal; }
  </style></head><body><div class="win"><div class="bar">Labdoo Remote Toolkit</div><div class="menu">File&nbsp;&nbsp;&nbsp;Edit&nbsp;&nbsp;&nbsp;Tabs&nbsp;&nbsp;&nbsp;Help</div><pre>${lines}</pre></div></body></html>`);
  await page.screenshot({ path: OUT });
  await b.close();
})();
