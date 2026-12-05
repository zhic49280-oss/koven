const { chromium } = require('playwright');
const path = require('path');

(async () => {
  const b = await chromium.launch({
    executablePath: 'C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe',
  });
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  await p.goto('file://' + path.resolve('.hermes/design/v3-od/index.html').replace(/\\/g, '/'));
  await p.waitForTimeout(800);
  const r = await p.evaluate(() => {
    const box = (s) => {
      const e = document.querySelector(s);
      if (!e) return null;
      const cs = getComputedStyle(e);
      const bb = e.getBoundingClientRect();
      return { w: Math.round(bb.width), h: Math.round(bb.height), gap: cs.gap, pad: cs.padding, margin: cs.margin };
    };
    const heights = (s) => [...document.querySelectorAll(s)].slice(0, 6).map((e) => Math.round(e.getBoundingClientRect().height));
    const anims = [...document.querySelectorAll('*')]
      .filter((e) => getComputedStyle(e).animationName !== 'none')
      .map((e) => {
        const cs = getComputedStyle(e);
        return { cls: typeof e.className === 'string' ? e.className : '(svg)', name: cs.animationName, dur: cs.animationDuration };
      });
    return {
      reducedMotion: matchMedia('(prefers-reduced-motion: reduce)').matches,
      threadInner: box('.thread-inner'),
      msgHeights: heights('.msg'),
      eventBox: box('.event'),
      eventCount: document.querySelectorAll('.event').length,
      mrowHeights: heights('.mrow'),
      taskRowHeights: heights('[class*=task] li, .task-row, .trow'),
      railSections: [...document.querySelectorAll('.rail-right > *')].map((e) => ({ cls: e.className, h: Math.round(e.getBoundingClientRect().height) })),
      animCount: anims.length,
      anims: anims.slice(0, 8),
    };
  });
  console.log(JSON.stringify(r, null, 1));
  await b.close();
})();
