const { chromium } = require('playwright');
const path = require('path');

(async () => {
  const b = await chromium.launch({
    executablePath: 'C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe',
  });
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  const url = 'file://' + path.resolve('.hermes/design/v3-od/index.html').split(path.sep).join('/');
  await p.goto(url);
  await p.waitForTimeout(600);
  const r = await p.evaluate(() => {
    const rail = document.querySelector('.rail-right');
    const parts = [...rail.children].map((e) => ({
      cls: (typeof e.className === 'string' ? e.className : '').slice(0, 20),
      h: Math.round(e.getBoundingClientRect().height),
    }));
    const mrowEls = document.querySelectorAll('.mrow');
    const last = mrowEls[mrowEls.length - 1];
    return {
      railClientH: rail.clientHeight,
      railScrollH: rail.scrollHeight,
      overflow: rail.scrollHeight - rail.clientHeight,
      railOverflowY: getComputedStyle(rail).overflowY,
      mrowCount: mrowEls.length,
      lastMrowBottom: last ? Math.round(last.getBoundingClientRect().bottom) : null,
      parts,
    };
  });
  console.log(JSON.stringify(r, null, 1));
  await b.close();
})();
