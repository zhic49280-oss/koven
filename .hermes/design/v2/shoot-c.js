// Screenshot variant-c (right rail: compact member rows) at 1440x900.
// Uses the locally installed Playwright Chromium; no network access, no CDN.
const path = require("path");
const { chromium } = require("C:/Users/35337/AppData/Roaming/npm/node_modules/playwright");

const EXEC = "C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe";
const DIR = __dirname;
const FILE = "file:///" + path.join(DIR, "variant-c.html").replace(/\\/g, "/");
const OUT = path.join(DIR, "variant-c.png");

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
  await page.waitForTimeout(1200);
  // Freeze entry/attention animations so repeated runs produce the same PNG.
  await page.addStyleTag({ content: "*, *::before, *::after { animation: none !important; transition: none !important; }" });
  await page.waitForTimeout(100);

  const metrics = await page.evaluate(() => {
    const rect = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: +r.x.toFixed(1), y: +r.y.toFixed(1), w: +r.width.toFixed(1), h: +r.height.toFixed(2) };
    };
    const rows = Array.from(document.querySelectorAll("#members .member"));
    const rail = document.querySelector(".rail-right");
    const center = document.querySelector(".chat-main");
    const acts = Array.from(document.querySelectorAll("#members .member-act"));
    return {
      viewport: { w: innerWidth, h: innerHeight },
      rowCount: rows.length,
      rowHeights: rows.map((r) => +r.getBoundingClientRect().height.toFixed(2)),
      rowWidths: rows.map((r) => +r.getBoundingClientRect().width.toFixed(1)),
      rail: { rect: rect(rail), background: rail ? getComputedStyle(rail).backgroundColor : null, borderLeft: rail ? getComputedStyle(rail).borderLeftWidth + " " + getComputedStyle(rail).borderLeftColor : null },
      center: { background: center ? getComputedStyle(center).backgroundColor : null },
      eyebrow: (document.querySelector(".rail-head .eyebrow") || {}).textContent || null,
      activitySingleLine: acts.map((a) => a.scrollWidth <= a.clientWidth),
      activityOverflow: acts.filter((a) => a.scrollWidth > a.clientWidth).length,
      servicesPresent: !!(document.querySelector(".rail-svc") || document.querySelector(".svc")),
      bodyScroll: { w: document.body.scrollWidth, h: document.body.scrollHeight }
    };
  });

  await page.screenshot({ path: OUT, fullPage: false });
  console.log(JSON.stringify({ out: OUT, metrics, errors: errors.length ? errors.slice(0, 6) : "none" }, null, 2));
  await browser.close();
})();
