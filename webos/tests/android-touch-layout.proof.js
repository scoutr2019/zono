// Android WebView touch layout contract, using Chromium mobile viewport emulation and a fake native bridge.
// No provider or account data leaves the test process.
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const root = path.resolve(process.env.ZONO_ROOT || path.join(__dirname, ".."));
const mime = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png" };

(async () => {
  const server = http.createServer((req, res) => {
    const file = path.resolve(root, "." + new URL(req.url, "http://localhost").pathname);
    if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
      res.writeHead(404); return res.end();
    }
    res.setHeader("Content-Type", mime[path.extname(file)] || "application/octet-stream");
    res.end(fs.readFileSync(file));
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  let browser;
  try {
    browser = await chromium.launch({ headless: true });
    const dimensions = [[360, 780, 3], [600, 960, 2], [800, 480, 2], [962, 600, 2], [1280, 720, 1]];
    for (const [width, height, dpr] of dimensions) {
      const context = await browser.newContext({
        viewport: { width, height }, deviceScaleFactor: dpr, isMobile: true, hasTouch: true, locale: "nl-BE"
      });
      try {
        await context.route("**/*", route => route.request().url().startsWith(origin + "/") ? route.continue() : route.abort());
        await context.addInitScript(() => {
          window.ZonoAndroid = { rect() {}, stop() {}, load() {}, play() {}, pause() {}, seek() {}, canUpdate() { return false; } };
        });
        const page = await context.newPage();
        await page.goto(origin + "/index.html?touch");
        await page.locator(".login input").first().waitFor();
        async function verify(w, h) {
          await page.waitForFunction(({w,h}) => {
            const b = document.body.getBoundingClientRect();
            return Math.abs(b.width - w) < 2 && Math.abs(b.height - h) < 2;
          }, {w,h});
          const geometry = await page.evaluate(() => {
            const root = document.documentElement;
            const form = document.querySelector(".login .form").getBoundingClientRect();
            const boxes = Array.from(document.querySelectorAll(".login input")).map(el => el.getBoundingClientRect());
            return {
              touch: root.classList.contains("touch"),
              viewport: document.querySelector('meta[name=viewport]').content,
              rootWidth: root.clientWidth,
              visualWidth: window.visualViewport.width,
              formLeft: form.left, formRight: form.right,
              boxes: boxes.map(b => ({left: b.left, right: b.right, width: b.width})),
              rootScroll: root.scrollLeft
            };
          });
          assert(geometry.touch && geometry.viewport.includes("width=device-width"), JSON.stringify(geometry));
          assert(Math.abs(geometry.rootWidth - w) < 2 && Math.abs(geometry.visualWidth - w) < 2, JSON.stringify(geometry));
          assert(geometry.formLeft >= -1 && geometry.formRight <= w + 1, JSON.stringify(geometry));
          assert(geometry.boxes.length === 3 && geometry.boxes.every(b => b.left >= -1 && b.right <= w + 1 && b.width > 100), JSON.stringify(geometry));
          assert.equal(geometry.rootScroll, 0);
          const connect = page.locator('[data-key="connect"]');
          await connect.scrollIntoViewIfNeeded();
          const rect = await connect.boundingBox();
          assert(rect && rect.x >= -1 && rect.x + rect.width <= w + 1 && rect.y >= -1 && rect.y + rect.height <= h + 1, JSON.stringify(rect));
        }
        await verify(width, height);
        await page.locator('[data-key="in-user"]').fill("synthetic-demo");
        // Rotation / resizable windows and a shorter viewport like the on-screen keyboard.
        await page.setViewportSize({width: height, height: width});
        await verify(height, width);
        assert.equal(await page.locator('[data-key="in-user"]').inputValue(), "synthetic-demo");
        await page.setViewportSize({width, height: Math.max(300, height - 220)});
        await verify(width, Math.max(300, height - 220));
        // Switching source types must stay usable.
        await page.locator('[data-key="tab-m"]').click();
        await page.locator('[data-key="in-m3u"]').waitFor();
        const field = await page.locator('[data-key="in-m3u"]').boundingBox();
        assert(field && field.x >= -1 && field.x + field.width <= width + 1);
        console.log("ok Android touch viewport", width, height, "DPR", dpr, "+ rotation / keyboard / source switch");
      } finally { await context.close(); }
    }
    // Genuine TV mode still uses the original 1920-wide layout and remote navigation.
    const tv = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
    await tv.route("**/*", route => route.request().url().startsWith(origin + "/") ? route.continue() : route.abort());
    await tv.goto(origin + "/index.html");
    await tv.locator(".login input").first().waitFor();
    assert.equal(await tv.locator("html").evaluate(el => el.classList.contains("touch")), false);
    assert.equal(await tv.locator('meta[name=viewport]').getAttribute("content"), "width=1920");
    await tv.keyboard.press("ArrowRight");
    console.log("ok TV layout unchanged");
  } finally { if (browser) await browser.close(); await new Promise(resolve => server.close(resolve)); }
})().catch(err => { console.error(err); process.exitCode = 1; });
