// 角色形象草图截图：1440 宽，高度按内容自适应
const { chromium } = require('playwright');
const path = require('path');

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe',
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  const file = 'file://' + path.resolve('.hermes/design/sessions-quality.html').replace(/\\/g, '/');
  await page.goto(file, { waitUntil: 'load' });
  await page.evaluate(() => document.fonts && document.fonts.ready);
  await page.waitForTimeout(300);
  const h = await page.evaluate(() => document.body.scrollHeight);
  await page.setViewportSize({ width: 1440, height: h });
  await page.waitForTimeout(150);
  await page.screenshot({ path: '.hermes/design/sessions-quality.png', fullPage: false });
  const dims = await page.evaluate(() => ({ w: document.body.scrollWidth, h: document.body.scrollHeight }));
  console.log(JSON.stringify(dims));
  await browser.close();
})();
