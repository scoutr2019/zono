const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const root = path.resolve(process.env.ZONO_ROOT || path.join(__dirname, ".."));
const original = '#EXTM3U\n#EXTINF:-1 tvg-id="live1" group-title="TV",Primary TV\n/live.webm\n' +
  Array.from({ length: 140 }, (_, i) => '#EXTINF:-1 group-title="Feature Films",Film ' + i + '\n/movie/film' + i + '.webm\n').join('');
const secondary = '#EXTM3U\n#EXTINF:-1 tvg-id="live1" group-title="TV",Secondary TV\n/live.webm\n';
let holdPrimary;
const server = http.createServer((req, res) => {
  const pathname = new URL(req.url, "http://localhost").pathname;
  const mediaUrls = input => input.replace(/\n\//g, "\nhttp://" + req.headers.host + "/");
  if (pathname.startsWith("/api/")) { res.end("{}"); return; }
  if (pathname === "/primary.m3u" && holdPrimary) {
    const wait = holdPrimary;
    holdPrimary = null;
    wait.then(() => { res.end(mediaUrls(original)); });
    return;
  }
  if (pathname === "/primary.m3u" || pathname === "/secondary.m3u") { res.end(mediaUrls(pathname === "/primary.m3u" ? original : secondary)); return; }
  const file = path.resolve(root, "." + pathname);
  if (!file.startsWith(root + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { res.writeHead(404).end(); return; }
  const type = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png" }[path.extname(file)];
  res.writeHead(200, { "Content-Type": type || "application/octet-stream" }); res.end(fs.readFileSync(file));
});
(async () => {
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const origin = "http://127.0.0.1:" + server.address().port;
  const browser = await chromium.launch(process.env.ZONO_CHROMIUM ? { executablePath: process.env.ZONO_CHROMIUM } : {});
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  page.setDefaultTimeout(9000);
  const errors = [], failures = [];
  page.on("pageerror", e => errors.push(e.message));
  try {
    let allowPrimary;
    holdPrimary = new Promise((r) => { allowPrimary = r; });
    await page.addInitScript((base) => {
      const storage = localStorage;
      window.ZONO_API = base + "/api";
      if (!storage.getItem("test-seeded")) {
        storage.setItem("test-seeded", "1");
        storage.setItem("zono.language", '"en"');
        storage.setItem("zono.source", JSON.stringify({ type: "m3u", m3u: base + "/primary.m3u" }));
        storage.setItem("zono.sync", "false");
        storage.setItem("zono.progress", JSON.stringify([{ item: { id: "legacy-film", kind: "movie", title: "Original progress", url: base + "/movie/cached.webm" }, pos: 100, dur: 300 }]));
      }
      const nativeTimeout = window.setTimeout.bind(window);
      window.setTimeout = (fn, delay, ...args) => nativeTimeout(fn, delay === 900000 ? 40 : delay, ...args);
      const events = {}, shadow = { src: "", paused: true, duration: 300, currentTime: 0, loads: 0,
        getAttribute() { return this.src || null; }, removeAttribute() { this.src = ""; },
        addEventListener(type, fn) { (events[type] ||= []).push(fn); },
        removeEventListener(type, fn) { events[type] = (events[type] || []).filter(x => x !== fn); },
        load() { this.loads++; },
        play() { this.paused = false; if (this.src) this.emit("loadedmetadata"); return Promise.resolve(); },
        pause() { this.paused = true; },
        emit(type) { (events[type] || []).slice().forEach(fn => fn({ type })); }
      };
      window.ZonoNativeVideo = shadow;
    }, origin);
    await page.goto(origin + "/index.html");
    const key = value => page.evaluate(code => Zono.key(code), value);
    const press = async sel => { await page.locator(sel).focus(); await page.keyboard.press("Enter"); };
    const attempt = async (label, run) => {
      try { await run(); console.log("PASS " + label); }
      catch (error) { failures.push(label + ": " + error.stack); console.error("FAIL " + label + ": " + error.message); }
    };
    await attempt("cached Continue Watching, explicit hardware Play/Pause, and countdown sleep", async () => {
      const movieShelf = page.locator(".continue-first");
      await movieShelf.getByText("Original progress").waitFor();
      assert.equal(await page.locator(".main .spinner").count(), 1, "cached progress is actionable before the catalogue responds");
      await press('.continue-first .card');
      assert.match(await page.evaluate(() => ZonoNativeVideo.src), /cached/);
      await key(19); await key(19); assert.equal(await page.evaluate(() => ZonoNativeVideo.paused), true);
      await key(415); await key(415); assert.equal(await page.evaluate(() => ZonoNativeVideo.paused), false);
      await key(40); await page.locator("#sheet").getByText("Sleep timer", { exact: true }).click();
      await page.locator("#sheet").getByText("15 minutes", { exact: true }).click();
      await page.locator("#player").waitFor({ state: "hidden" });
      assert.match(await page.locator("#toast").textContent(), /sleep timer/i);
    });
    allowPrimary();
    if (await page.locator("#sheet").isVisible()) await key(461);
    if (await page.locator("#player").isVisible()) await key(461);
    await page.waitForFunction(() => Zono.state.shelves.movies.length === 140);
    await attempt("preserved exact browsing focus, scroll and lazy rows", async () => {
      await page.mouse.move(0, 0);
      await press('[data-key="menu-movies"]');
      await press('.main .pill[data-key="p-Feature Films"]');
      const card = page.locator(".grid .poster");
      await page.evaluate(() => {
        const grid = document.querySelector(".grid"); grid._more();
        const target = grid.children[71];
        target.scrollIntoView({ block: "center" });
        target.focus({ preventScroll: true });
      });
      const before = await page.evaluate(() => ({ key: document.activeElement.getAttribute("data-key"), scroll: document.querySelector(".main .scroll-y").scrollTop, count: document.querySelector(".grid").children.length, filter: document.querySelector(".main .pill.sel").textContent }));
      assert.match(before.key, /film71\.webm$/);
      await page.keyboard.press("Enter"); await page.locator(".detail").waitFor();
      assert.equal(await page.locator(".detail h1").textContent(), "Film 71");
      await key(461); await card.first().waitFor();
      const after = await page.evaluate(() => ({ key: document.activeElement.getAttribute("data-key"), scroll: document.querySelector(".main .scroll-y").scrollTop, count: document.querySelector(".grid").children.length, filter: document.querySelector(".main .pill.sel").textContent }));
      assert.deepEqual(after, before);
    });
    await attempt("clean live stream end, visible recovery, remote retry, recovered UI", async () => {
      await press('[data-key="menu-live"]');
      // Play using real UI, then simulate an interrupted clean live native end before retry.
      await page.locator(".channels .row-item").filter({ hasText: "Primary TV" }).first().click();
      if (await page.locator("#player").evaluate(el => el.classList.contains("mini"))) await page.locator(".channels .row-item").filter({ hasText: "Primary TV" }).first().click();
      await page.waitForFunction(() => !document.getElementById("player").hidden && !Zono.P.mini);
      await page.evaluate(() => ZonoNativeVideo.emit("ended"));
      await page.locator("#recovery").getByText(/reconnecting/i).waitFor();
      const loads = await page.evaluate(() => ZonoNativeVideo.loads);
      await key(13);
      assert.ok(await page.evaluate(() => ZonoNativeVideo.loads) > loads, "remote OK retries immediately");
      await page.evaluate(() => ZonoNativeVideo.emit("playing"));
      await page.locator("#recovery").waitFor({ state: "hidden" });
      await key(461);
    });
    if (await page.locator("#sheet").isVisible()) await key(461);
    if (await page.locator("#player").isVisible()) await key(461);
    await attempt("sources added and switched through remote UI with independent data", async () => {
      await press('[data-key="menu-settings"]');
      await press('[data-key="sources"]');
      await page.locator("#sheet").getByText("Add source", { exact: false }).click();
      await page.fill('[data-key="source-name"]', "Second");
      await page.fill('[data-key="source-m3u"]', origin + "/secondary.m3u");
      await press('[data-key="source-connect"]');
      await page.waitForFunction(() => Zono.state.shelves.live.some(x => x.title === "Secondary TV"));
      assert.deepEqual(await page.evaluate(() => Zono.state.progress), []);
      await press('[data-key="menu-settings"]');
      await press('[data-key="sources"]');
      await page.locator("#sheet").getByText("Original source", { exact: true }).click();
      await page.waitForFunction(() => Zono.state.shelves.movies.length === 140);
      assert.equal(await page.evaluate(() => Zono.state.progress[0].item.title), "Original progress");
    });
    if (await page.locator("#sheet").isVisible()) await key(461);
    if (await page.locator("#player").isVisible()) await key(461);
    await attempt("end-of-episode sleep prevents autoplay", async () => {
      await press('[data-key="menu-discover"]');
      await page.evaluate(() => {
        Zono.state.progress = [{ item: { id: "ep-here", kind: "episode", title: "Test episode", url: location.origin + "/series/one.webm", group: "1" }, pos: 100, dur: 300 }];
        Zono.render();
      });
      await press(".continue-first .card");
      await key(40); await page.locator("#sheet").getByText("Sleep timer", { exact: true }).click();
      await page.locator("#sheet").getByText("End of the current episode", { exact: true }).click();
      await page.evaluate(() => {
        Zono.P.queue.push({ kind: "episode", id: "ep-next", title: "Unwanted autoplay", url: location.origin + "/series/two.webm" });
        ZonoNativeVideo.currentTime = ZonoNativeVideo.duration;
        ZonoNativeVideo.emit("ended");
      });
      await page.locator("#player").waitFor({ state: "hidden" });
      assert.match(await page.locator("#toast").textContent(), /sleep timer/i);
      assert.equal(await page.evaluate(() => Zono.P.index), 0);
    });
    assert.deepEqual(errors, []);
    assert.deepEqual(failures, []);
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; }).finally(() => server.close());
