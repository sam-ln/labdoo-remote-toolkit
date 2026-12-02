// Screenshot of the extension popup with made-up laptops for the README.
//   node docs/extension_screenshot.js extension docs/extension.png [docs/manual/extension-options.png]   (needs Playwright)
const { chromium } = require('playwright');
const [EXT, OUT, OPTIONS_OUT] = process.argv.slice(2);
(async () => {
  const b = await chromium.launch();
  const page = await b.newPage({ viewport: { width: 420, height: 520 }, colorScheme: 'light', deviceScaleFactor: 2 });
  page.on('pageerror', e => console.log('pageerror', String(e)));
  await page.addInitScript(() => {
    const store = { defaults: {}, language: 'en' };
    const ok = (label, msg) => ({ label, state: 'ok', msg });
    const results = [
      ok('Model', 'Lenovo ThinkPad T470 (20HD0001GE)'), ok('Serial number', 'PF0KX3LM'), ok('Device type', 'Laptop'),
      ok('CPU speed', '3500'), ok('Number of cores', '2'), ok('Memory', '8192'), ok('Hard drive', '256'),
      ok('Battery duration', '254'), ok('Volts', '16.2'), ok('Amp hours', '3720'), ok('Current operating system', 'none'),
      ok('Status', '[S2] Passed quality assurance'), ok('Source hub', 'Labdoo Hub Example (1234)'), ok('Manager', 'Jane Doe (4321)'),
      ok('City', 'Stuttgart'), ok('Country', 'Germany'), ok('Technical notes', 'Data has been securely wiped.'),
    ];
    window.browser = {
      i18n: { getUILanguage: () => 'en' },
      tabs: { query: async () => [{ id: 1 }], executeScript: async () => [], sendMessage: async (id, m) =>
        m.cmd === 'probe' ? { form: true } : m.cmd === 'fill' ? (await new Promise(r => setTimeout(r, 50)), { ok: true, results }) : {} },
      runtime: { sendNativeMessage: async () => ({ ok: true, version: '0.8.0', devices: [
        { serial: 'R9N0BX123456', model: 'Fujitsu LIFEBOOK E746', added: '2026-12-02 15:12', tests: '5/5', wiped: null, fields: {} },
        { serial: '54321087C', model: 'Sony VAIO SVF1521A1EW', added: '2026-12-02 11:02', tests: '5/5', wiped: true, fields: {} },
        { serial: 'CN0X7K2D', model: 'Dell Latitude E7470', added: '2026-12-02 10:47', tests: '4/5', wiped: null, fields: {} },
        { serial: '5CG7231ZQX', model: 'HP EliteBook 840 G3', added: '2026-12-02 10:31', tests: '5/5', wiped: null, fields: {} },
        { serial: 'PF0KX3LM', model: 'ThinkPad T470 (20HD0001GE)', added: '2026-12-02 09:58', tests: '5/5', wiped: true, fields: {} },
      ] }), openOptionsPage: async () => {}, getManifest: () => ({ version: '0.8.0' }) },
      storage: { local: { get: async () => store, set: async (v) => Object.assign(store, v) }, onChanged: { addListener() {} } },
    };
  });
  await page.goto('file://' + require('path').resolve(EXT) + '/popup.html');
  await page.waitForSelector('#list li');
  await page.click('#list li:last-child');
  await page.waitForFunction(() => !document.getElementById('results').textContent.includes('Filling'));
  await page.waitForTimeout(200);
  const h = await page.evaluate(() => document.body.scrollHeight);
  await page.setViewportSize({ width: 420, height: h });
  await page.screenshot({ path: OUT });
  if (OPTIONS_OUT) {
    // default values page with a few values filled in
    const opt = await b.newPage({ viewport: { width: 900, height: 900 }, colorScheme: 'light', deviceScaleFactor: 2 });
    await opt.addInitScript(() => {
      const store = { language: 'en', defaults: {
        status: 'S2', hub: 'Labdoo Hub Example (1234)', manager: 'Jane Doe (4321)', editors: 'John Roe (4322)',
        tagger: 'Jane Doe (4321)', city: 'Stuttgart', country: 'de', province: 'BW', keyboard: 'DE', weight: '2',
        technical_notes: 'Checked by the Example hub team', pick_me_up: 'yes',
      } };
      window.browser = {
        i18n: { getUILanguage: () => 'en' },
        storage: { local: { get: async () => store, set: async (v) => Object.assign(store, v) }, onChanged: { addListener() {} } },
      };
    });
    await opt.goto('file://' + require('path').resolve(EXT) + '/options.html');
    await opt.waitForSelector('#f-hub');
    await opt.screenshot({ path: OPTIONS_OUT });
  }
  await b.close();
})();
