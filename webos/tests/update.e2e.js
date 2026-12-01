// Updates of the Android TV app from zono.be/apk, seen from the page: the app (window.ZonoAndroid) is faked here.
//   node tests/update.e2e.js
// The real download, the checks (GitHub only, size, same package, newer, same signing key) and Android's installer
// are in android/app/src/site/java/be/zono/tv/SelfUpdate.kt.
const http = require("http");
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const ROOT = path.join(__dirname, "..");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
function check(ok, what) { console.log((ok ? "ok   " : "FAIL ") + what); if (!ok) failures++; }
let latest = "9.9.9";

const server = http.createServer((req, res) => {
  const url = new URL(req.url, "http://x");
  res.setHeader("Access-Control-Allow-Origin", "*");
  if (url.pathname === "/version.json") return res.end(JSON.stringify({ version: latest, apk: 31415926 }));
  if (url.pathname === "/player_api.php") {
    const action = url.searchParams.get("action");
    const body = !action ? { user_info: { auth: 1 } } : action.endsWith("_categories") ? [{ category_id: "1", category_name: "BE" }]
      : action === "get_live_streams" ? [{ name: "VRT 1", stream_id: 1, category_id: "1" }]
      : action === "get_vod_streams" ? [{ name: "Noorderlicht", stream_id: 100, category_id: "1" }] : [];
    return res.end(JSON.stringify(body));
  }
  if (url.pathname.startsWith("/api/")) return res.end('{"ok":true}');
  const file = path.join(ROOT, decodeURIComponent(url.pathname === "/" ? "/index.html" : url.pathname));
  if (!file.startsWith(ROOT) || !fs.existsSync(file)) { res.statusCode = 404; return res.end(); }
  const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml" };
  res.setHeader("Content-Type", types[path.extname(file)] || "application/octet-stream");
  fs.createReadStream(file).pipe(res);
});

async function open(browser, base, android) {
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.addInitScript(([b, android]) => {
    window.ZONO_API = b + "/api"; window.ZONO_TV_VERSION = b + "/version.json";
    localStorage.setItem("zono.source", JSON.stringify({ type: "xtream", server: b, user: "demo", password: "x" }));
    localStorage.setItem("zono.language", JSON.stringify("nl"));
    if (android) {
      window.installs = [];
      const nothing = () => {};
      window.ZonoAndroid = { canUpdate: () => true, installUpdate: (url, size) => window.installs.push([url, size]),
        load: nothing, play: nothing, pause: nothing, seek: nothing, stop: nothing, rect: nothing, exit: nothing };
    }
  }, [base, android]);
  await page.goto(base + "/index.html");
  await page.waitForFunction(() => window.Zono && Zono.state.items.length > 0, null, { timeout: 10000 });
  await sleep(300);
  return { page, errors };
}

(async () => {
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = "http://127.0.0.1:" + server.address().port;
  const browser = await chromium.launch();

  // ---- Android TV from zono.be: a newer version is offered, "Nu bijwerken" hands it to the app
  let { page, errors } = await open(browser, base, true);
  await page.evaluate(() => Zono.checkTvUpdate());
  await sleep(500);
  check((await page.textContent("#sheet")).includes("Zono 9.9.9 is er"), "a newer version is offered");
  await page.keyboard.press("Enter"); await sleep(200);
  const installs = await page.evaluate(() => window.installs);
  check(installs.length === 1 && /tv\/Zono-TV\.apk$/.test(installs[0][0]) && installs[0][1] === 31415926,
    "'Nu bijwerken' downloads the APK from GitHub with the announced size");
  await page.evaluate(() => ZonoUpdateEvent("downloading", 45)); await sleep(100);
  check((await page.textContent("#toast")).includes("45"), "the download progress is shown");
  await page.evaluate(() => ZonoUpdateEvent("permission", 100)); await sleep(200);
  check((await page.textContent("#sheet")).includes("Toestaan van deze bron"), "explains the one-time Android permission");
  await page.keyboard.press("Escape"); await sleep(150);

  // ---- "Later": not asked again for this version, but for the next one
  await page.evaluate(() => Zono.checkTvUpdate()); await sleep(400);
  await page.keyboard.press("ArrowDown"); await page.keyboard.press("Enter"); await sleep(150);
  await page.evaluate(() => Zono.checkTvUpdate()); await sleep(400);
  check(await page.isHidden("#sheet"), "after 'Later' the same version is not offered again");
  latest = "9.9.10";
  await page.evaluate(() => Zono.checkTvUpdate()); await sleep(400);
  check((await page.textContent("#sheet")).includes("Zono 9.9.10 is er"), "the next version is offered again");
  await page.keyboard.press("Escape"); await sleep(150);

  // ---- asked in Settings, while up to date
  latest = "1.0.0";
  await page.evaluate(() => Zono.checkTvUpdate(true)); await sleep(400);
  check((await page.textContent("#toast")).includes("nieuwste versie"), "'Zoeken naar updates' says when Zono is up to date");
  await page.evaluate(() => { Zono.state.page = "settings"; Zono.render(); }); await sleep(200);
  check(!!(await page.$('[data-key="update"]')), "Settings has 'Zoeken naar updates' in the zono.be edition");
  check(errors.length === 0, "no script errors " + errors.join(" | "));
  await page.close();

  // ---- LG TV and the Play Store edition: never (their store updates them)
  latest = "9.9.9";
  ({ page, errors } = await open(browser, base, false));
  await page.evaluate(() => Zono.checkTvUpdate()); await sleep(500);
  check(await page.isHidden("#sheet"), "LG TV: no update offer (the LG store updates the app)");
  await page.evaluate(() => { Zono.state.page = "settings"; Zono.render(); }); await sleep(200);
  check(!(await page.$('[data-key="update"]')), "LG TV: no update button in Settings");
  check(errors.length === 0, "no script errors " + errors.join(" | "));

  await browser.close();
  server.close();
  console.log(failures ? failures + " failed" : "all passed");
  process.exit(failures ? 1 : 0);
})();
