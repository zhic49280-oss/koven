// Screenshot variant-c at 1440x900 + left rail (260x900) + right rail (300x900).
// Every layout claim in the report is measured here, not asserted by hand:
// session row height / status bar width / icon box / usage item widths / strip height.
const path = require("path");
const { chromium } = require("C:/Users/35337/AppData/Roaming/npm/node_modules/playwright");

const EXEC = "C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe";
const DIR = __dirname;
const FILE = "file:///" + path.join(DIR, "variant-c.html").replace(/\\/g, "/");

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
    const rect = (el) => el.getBoundingClientRect();
    const px = (v) => +parseFloat(v).toFixed(1);
    const cs = (el, prop) => getComputedStyle(el)[prop];

    const rows = Array.from(document.querySelectorAll("#session-list .session-row"));
    const sessionRows = rows.map((row) => {
      const icon = row.querySelector(".row-icon");
      const name = row.querySelector(".row-name");
      const id = row.querySelector(".row-id");
      const branch = row.querySelector(".row-branch");
      const ir = rect(icon);
      return {
        id: id.textContent,
        status: row.dataset.status,
        current: row.getAttribute("aria-current"),
        h: px(rect(row).height),
        bar: px(cs(row, "borderLeftWidth")),
        barColor: cs(row, "borderLeftColor"),
        bg: cs(row, "backgroundColor"),
        icon: { w: px(ir.width), h: px(ir.height), radius: cs(icon, "borderRadius"), tone: cs(icon, "color") },
        title: { fs: cs(name, "fontSize"), fw: cs(name, "fontWeight") },
        idFont: cs(id, "fontSize") + " / " + cs(id, "fontFamily").split(",")[0],
        branchFont: cs(branch, "fontSize") + " / " + cs(branch, "fontFamily").split(",")[0],
        subItems: Array.from(row.querySelectorAll(".row-sub > span")).map((s) => s.textContent)
      };
    });

    const groups = Array.from(document.querySelectorAll("#session-list .sess-group")).map((g) => ({
      label: g.textContent, h: px(rect(g).height), fs: cs(g.querySelector(".eyebrow"), "fontSize"),
      color: cs(g.querySelector(".eyebrow"), "color"), ls: cs(g.querySelector(".eyebrow"), "letterSpacing")
    }));

    const railHead = document.querySelector(".rail-left .rail-head");
    const usage = document.querySelector("#usage-strip");
    const items = Array.from(document.querySelectorAll("#usage-strip .u-item"));
    const usageData = {
      h: px(rect(usage).height),
      bg: cs(usage, "backgroundColor"),
      borderTop: cs(usage, "borderTopWidth") + " " + cs(usage, "borderTopColor"),
      borderBottom: cs(usage, "borderBottomWidth") + " " + cs(usage, "borderBottomColor"),
      padding: cs(usage, "padding"),
      itemWidths: items.map((it) => px(rect(it).width)),
      itemLefts: items.map((it) => px(rect(it).x)),
      labels: items.map((it) => {
        const l = it.querySelector(".u-label");
        return { text: l.textContent, fs: cs(l, "fontSize"), fw: cs(l, "fontWeight"), ls: cs(l, "letterSpacing"), color: cs(l, "color") };
      }),
      values: items.map((it) => {
        const v = it.querySelector(".u-value");
        const b = v.querySelector("b");
        const em = v.querySelector("em");
        return {
          text: v.textContent.trim(),
          valFs: cs(v, "fontSize"),
          numFs: b ? cs(b, "fontSize") : null,
          numFont: b ? cs(b, "fontFamily").split(",")[0] : null,
          numColor: b ? cs(b, "color") : null,
          unitFs: em ? cs(em, "fontSize") : null,
          rightEdge: px(rect(v).right),
          align: cs(v, "justifyContent")
        };
      }),
      meters: items.map((it) => {
        const m = it.querySelector(".u-meter");
        return { w: px(rect(m).width), h: px(rect(m).height), bg: cs(m, "backgroundColor"), fill: m.querySelector("i") ? cs(m.querySelector("i"), "backgroundColor") : null, empty: m.classList.contains("is-empty") };
      }),
      alertItem: items.filter((it) => it.classList.contains("u-alert")).map((it) => ({
        labelColor: cs(it.querySelector(".u-label"), "color"),
        numColor: cs(it.querySelector("b"), "color")
      })),
      tools: (() => {
        const t = document.querySelector("#usage-strip .u-tools");
        if (!t) return null;
        const pill = t.querySelector(".u-fail");
        const tr = rect(t);
        return {
          cells: t.querySelectorAll(".u-label, .u-tools-val, .u-fail").length,
          h: px(tr.height),
          right: px(tr.right),
          label: t.querySelector(".u-label").textContent,
          value: t.querySelector(".u-tools-val").textContent,
          pill: pill ? { text: pill.textContent, fs: cs(pill, "fontSize"), radius: cs(pill, "borderRadius"), bg: cs(pill, "backgroundColor"), color: cs(pill, "color"), right: px(rect(pill).right) } : null
        };
      })()
    };

    const chatHead = document.querySelector(".chat-head");
    const boardBar = document.querySelector(".board-bar");
    const rr = rect(document.querySelector(".rail-right"));
    const lr = rect(document.querySelector(".rail-left"));

    return {
      viewport: { w: innerWidth, h: innerHeight },
      grid: { app: cs(document.querySelector(".app"), "gridTemplateRows") },
      railLeft: { w: px(lr.width), h: px(lr.height), x: px(lr.x) },
      railHeadH: px(rect(railHead).height),
      railHeadText: railHead.textContent.trim(),
      railHeadEyebrow: (() => { const e = railHead.querySelector(".eyebrow"); return { fs: cs(e, "fontSize"), ls: cs(e, "letterSpacing"), fw: cs(e, "fontWeight"), color: cs(e, "color") }; })(),
      groups,
      sessionRows,
      usage: usageData,
      chatHead: { h: px(rect(chatHead).height), text: chatHead.textContent.replace(/\s+/g, " ").trim() },
      boardBar: { h: px(rect(boardBar).height), text: boardBar.textContent.replace(/\s+/g, " ").trim() },
      railRight: { x: px(rr.x), w: px(rr.width) },
      bodyScroll: { w: document.body.scrollWidth, h: document.body.scrollHeight }
    };
  });

  const shot = (name) => path.join(DIR, name);
  await page.screenshot({ path: shot("variant-c.png") });
  await page.screenshot({ path: shot("variant-c-sessions.png"), clip: { x: 0, y: 0, width: 260, height: 900 } });
  await page.screenshot({ path: shot("variant-c-rail.png"), clip: { x: metrics.railRight.x, y: 0, width: 300, height: 900 } });

  // board view shares the top bar + usage band — regenerate so the set stays consistent
  await page.click('[data-view="board"]');
  await page.waitForTimeout(500);
  await page.screenshot({ path: shot("variant-c-board.png") });
  const boardMetrics = await page.evaluate(() => {
    const bar = document.querySelector(".board-bar");
    const cs = (el, p) => getComputedStyle(el)[p];
    return {
      barH: +bar.getBoundingClientRect().height.toFixed(1),
      barText: bar.textContent.replace(/\s+/g, " ").trim(),
      eyebrow: (() => { const e = bar.querySelector(".eyebrow"); return e ? { fs: cs(e, "fontSize"), ls: cs(e, "letterSpacing"), color: cs(e, "color") } : null; })(),
      pills: Array.from(bar.querySelectorAll(".bb-pill")).map((p) => ({
        text: p.textContent, bg: cs(p, "backgroundColor"), color: cs(p, "color"), radius: cs(p, "borderRadius")
      })),
      cards: document.querySelectorAll("#lanes .card").length,
      laneCounts: Array.from(document.querySelectorAll(".lane-head .lane-count")).map((c) => ({ text: c.textContent, font: cs(c, "fontFamily").split(",")[0] }))
    };
  });
  await page.click('[data-view="chat"]');
  await page.waitForTimeout(200);

  console.log(JSON.stringify({ metrics, boardMetrics, errors: errors.length ? errors.slice(0, 6) : "none" }, null, 2));
  await browser.close();
})();
