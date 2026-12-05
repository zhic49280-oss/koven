// 像素精灵预览页截图
const { chromium } = require('playwright');
const path = require('path');

(async () => {
  const browser = await chromium.launch({
    executablePath: 'C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe',
  });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
  const file = 'file://' + path.resolve('docs/design/sprite_preview/index.html').replace(/\\/g, '/');
  await page.goto(file, { waitUntil: 'load' });
  await page.evaluate(() => document.fonts && document.fonts.ready);
  await page.waitForTimeout(600);
  const h = await page.evaluate(() => Math.min(document.body.scrollHeight, 2200));
  await page.setViewportSize({ width: 1440, height: h });
  await page.waitForTimeout(300);
  await page.screenshot({ path: '.hermes/design/sprite-preview.png', fullPage: false });
  console.log(JSON.stringify(await page.evaluate(() => ({
    w: document.body.scrollWidth, h: document.body.scrollHeight,
    sprites: document.querySelectorAll('svg, canvas, .sprite').length,
    title: document.title,
  }))));
  await browser.close();
})();
