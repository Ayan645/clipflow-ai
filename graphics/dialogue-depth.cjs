const fs = require('node:fs');
const path = require('node:path');
const { once } = require('node:events');
const { chromium } = require('playwright-core');

async function main() {
  const job = JSON.parse(fs.readFileSync(0, 'utf8'));
  const vendor = path.dirname(require.resolve('three'));
  const root = path.resolve(__dirname, '..');
  const files = {
    '/three.module.js': [path.join(vendor, 'three.module.js'), 'text/javascript'],
    '/three.core.js': [path.join(vendor, 'three.core.js'), 'text/javascript'],
    '/scene.mjs': [path.join(__dirname, 'dialogue-scene.mjs'), 'text/javascript'],
    '/display.ttf': [path.join(root, 'assets/fonts/BebasNeue-Regular.ttf'), 'font/ttf'],
    '/body.ttf': [path.join(root, 'assets/fonts/Inter.ttf'), 'font/ttf'],
  };
  const gpu = process.platform === 'darwin' ? ['--use-angle=metal'] : [];
  const browser = await chromium.launch({
    channel: 'chrome', headless: true, chromiumSandbox: true,
    args: ['--disable-background-networking', '--disable-component-update', '--disable-sync',
      ...gpu],
    env: { HOME: process.env.HOME, TMPDIR: process.env.TMPDIR, LANG: 'en_US.UTF-8' },
  });
  try {
    const page = await browser.newPage({ viewport: { width: job.width, height: job.height }, serviceWorkers: 'block' });
    page.on('pageerror', error => process.stderr.write(error.message + '\n'));
    await page.route('**/*', async route => {
      const url = new URL(route.request().url());
      if (url.origin !== 'http://clipflow-render.test') return route.abort();
      if (url.pathname === '/') return route.fulfill({
        contentType: 'text/html', body: '<canvas></canvas><script type="module" src="/scene.mjs"></script>',
        headers: { 'Content-Security-Policy': "default-src 'none'; script-src 'self'; font-src 'self'; style-src 'none'; base-uri 'none'" },
      });
      const file = files[url.pathname];
      return file ? route.fulfill({ path: file[0], contentType: file[1] }) : route.abort();
    });
    await page.goto('http://clipflow-render.test/');
    await page.waitForFunction(() => typeof window.setupDepth === 'function', { timeout: 10000 });
    await page.evaluate(data => window.setupDepth(data), job);
    for (let i = 0; i < job.frames.length; i += 5) {
      const rendered = await page.evaluate(times => times.map(window.depthFrame), job.frames.slice(i, i+5));
      for (const data of rendered) {
        if (!process.stdout.write(Buffer.from(data.split(',')[1], 'base64'))) await once(process.stdout, 'drain');
      }
    }
  } finally {
    await browser.close();
  }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
