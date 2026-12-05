// Screenshot variant-c at 1440x900 + a 300x900 crop of the right rail.
// Also reports how many elements inside member rows carry a background or border,
// so the "layering" claim is measured, not asserted.
const path = require("path");
const { chromium } = require("C:/Users/35337/AppData/Roaming/npm/node_modules/playwright");

const EXEC = "C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe";
const DIR = __dirname;
const FILE = "file:///" + path.join(DIR, "variant-c.html").replace(/\\/g, "/");
const OUT = path.join(DIR, "variant-c.png");
const RAIL_OUT = path.join(DIR, "variant-c-rail.png");

(async () => {
  const browser = await chromium.launch({ executablePath: EXEC, headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  const errors = [];
  page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text()); });
  page.on("requestfailed", (r) => errors.push("requestfailed: " + r.url()));

  await page.goto(FILE, { waitUntil: "load" });
  await page.evaluate(async () => {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    await Promise.all(Array.from(document.images).map((img) => img.complete ? null : new Promise((res) => {
      img.onload = img.onerror = res;
    })));
  });
  await page.waitForTimeout(1000);
  await page.addStyleTag({ content: "*, *::before, *::after { animation: none !important; transition: none !important; }" });
  await page.waitForTimeout(150);

  const metrics = await page.evaluate(() => {
    const transparent = (c) => !c || c === "rgba(0, 0, 0, 0)" || c === "transparent";
    const rows = Array.from(document.querySelectorAll("#members .member"));
    const rail = document.querySelector(".rail-right");
    const rr = rail.getBoundingClientRect();
    const memberStats = rows.map((row) => {
      const inRow = [row, ...Array.from(row.querySelectorAll("*"))];
      let bg = 0, border = 0;
      inRow.forEach((el) => {
        const cs = getComputedStyle(el);
        if (!transparent(cs.backgroundColor)) bg += 1;
        if (parseFloat(cs.borderTopWidth) + parseFloat(cs.borderRightWidth) +
            parseFloat(cs.borderBottomWidth) + parseFloat(cs.borderLeftWidth) > 0 &&
            (!transparent(cs.borderTopColor) || !transparent(cs.borderLeftColor))) border += 1;
      });
      return {
        name: (row.querySelector(".member-name") || {}).textContent,
        presence: row.dataset.presence,
        h: +row.getBoundingClientRect().height.toFixed(1),
        bgEls: bg,
        borderEls: border,
        rowBg: getComputedStyle(row).backgroundColor
      };
    });
    const actRows = Array.from(document.querySelectorAll("#members .act"));
    return {
      viewport: { w: innerWidth, h: innerHeight },
      rail: { x: +rr.x.toFixed(1), y: +rr.y.toFixed(1), w: +rr.width.toFixed(1), h: +rr.height.toFixed(1) },
      memberRows: memberStats,
      memberTotals: {
        rows: memberStats.length,
        bgEls: memberStats.reduce((a, b) => a + b.bgEls, 0),
        borderEls: memberStats.reduce((a, b) => a + b.borderEls, 0)
      },
      memberListH: +document.querySelector("#members .member-list").getBoundingClientRect().height.toFixed(1),
      actBlockH: +document.querySelector("#members .act-block").getBoundingClientRect().height.toFixed(1),
      actRows: actRows.length,
      actTimeWidths: actRows.map((a) => +a.querySelector(".act-time").getBoundingClientRect().width.toFixed(1)),
      actKindColors: actRows.map((a) => {
        const k = a.querySelector(".act-kind");
        return { label: k.textContent, bg: getComputedStyle(k).backgroundColor, color: getComputedStyle(k).color };
      }),
      usage: Array.from(document.querySelectorAll("#usage-strip .u-item")).map((it) => ({
        label: it.querySelector(".u-label").textContent,
        value: it.querySelector(".u-value").textContent,
        fs: getComputedStyle(it.querySelector(".u-value")).fontSize,
        color: getComputedStyle(it.querySelector(".u-value")).color,
        meterH: it.querySelector(".u-meter") ? getComputedStyle(it.querySelector(".u-meter")).height : null
      })),
      toolRows: Array.from(document.querySelectorAll("#thread .tool, .tool")).map((t) => ({
        name: (t.querySelector(".tool-name") || {}).textContent,
        cls: t.className,
        bg: getComputedStyle(t).backgroundColor
      })),
      events: Array.from(document.querySelectorAll(".event")).map((e) => ({
        cls: e.className,
        tag: (e.querySelector(".evtag") || {}).textContent,
        bg: getComputedStyle(e).backgroundColor
      })),
      bodyScroll: { w: document.body.scrollWidth, h: document.body.scrollHeight }
    };
  });

  await page.screenshot({ path: OUT, fullPage: false });
  await page.screenshot({ path: RAIL_OUT, clip: { x: metrics.rail.x, y: 0, width: 300, height: 900 } });

  // board view shares the top usage strip — regenerate it so the set stays consistent
  await page.click('[data-view="board"]');
  await page.waitForTimeout(500);
  await page.screenshot({ path: path.join(DIR, "variant-c-board.png") });
  await page.click('[data-view="chat"]');
  await page.waitForTimeout(200);

  console.log(JSON.stringify({ out: OUT, rail: RAIL_OUT, metrics, errors: errors.length ? errors.slice(0, 6) : "none" }, null, 2));
  await browser.close();
})();
