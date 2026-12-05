// Screenshot both design variants at 1440x900 using the locally installed Chromium.
const { chromium } = require("C:/Users/35337/AppData/Roaming/npm/node_modules/playwright");

const EXEC = "C:/Users/35337/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe";
const DIR = "E:/vscode/koven-agent/.worktrees/subagent-sa-0-02ff5a54/.hermes/design/v2";

(async () => {
  const browser = await chromium.launch({ executablePath: EXEC, headless: true });
  for (const v of ["a", "b"]) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
    const errors = [];
    page.on("pageerror", (e) => errors.push("pageerror: " + e.message));
    page.on("console", (m) => { if (m.type() === "error") errors.push("console: " + m.text()); });
    await page.goto("file:///" + DIR + "/variant-" + v + ".html", { waitUntil: "load" });
    await page.waitForTimeout(2500);
    const info = await page.evaluate(() => ({
      screenA: document.getElementById("screen-a") ? !document.getElementById("screen-a").hidden : null,
      screenB: document.getElementById("screen-b") ? !document.getElementById("screen-b").hidden : null,
      title: document.title,
      bodyH: document.body.scrollHeight,
      docW: document.documentElement.clientWidth
    }));
    await page.screenshot({ path: DIR + "/variant-" + v + ".png", fullPage: false });
    console.log(v, JSON.stringify(info), "errors:", errors.length ? errors.slice(0, 5) : "none");
    await page.close();
  }
  await browser.close();
})();
