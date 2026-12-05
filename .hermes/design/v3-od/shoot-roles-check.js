const { chromium } = require('playwright');
const path = require('path');

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe',
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  const file = 'file://' + path.resolve('.hermes/design/v3-od/roles-preview.html').replace(/\\/g, '/');
  const errs = [];
  page.on('console', (m) => { if (m.type() === 'error') errs.push(m.text()); });
  page.on('pageerror', (e) => errs.push(String(e)));
  await page.goto(file, { waitUntil: 'load' });
  await page.evaluate(() => document.fonts && document.fonts.ready);
  await page.waitForTimeout(800);
  await page.screenshot({ path: '.hermes/design/v3-od/roles-check.png' });
  const rail = await page.$('.rail-right');
  if (rail) await rail.screenshot({ path: '.hermes/design/v3-od/rail.png' });
  const info = await page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const rail = q('.rail-right');
    const html = document.body.innerHTML;
    return {
      bodyW: document.body.scrollWidth,
      bodyH: document.body.scrollHeight,
      railW: rail ? Math.round(rail.getBoundingClientRect().width) : null,
      hasActivity: /最近活动/.test(document.body.innerText),
      hasPill: /999px/.test(html),
      insetInCSS: (html.match(/inset\s+box-shadow|box-shadow:\s*inset/g) || []).length,
      svgCount: document.querySelectorAll('svg').length,
      imgCount: document.querySelectorAll('img').length,
    };
  });
  console.log(JSON.stringify({ ...info, errors: errs }));
  await browser.close();
})();
