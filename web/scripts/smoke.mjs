// Headless smoke test of the built site (web/dist): loads every page, fails on any console error,
// page error or failed same-origin request, and writes screenshots to build/screenshots/ (untracked).
//
//   npm run build && npm run smoke                 (uses Google Chrome if installed, else Playwright's Chromium)
//   SMOKE_SHOTS=0 npm run smoke                     (no screenshots)
//   SMOKE_PREFIX=fixture- npm run smoke             (screenshot filename prefix)
//   SMOKE_PREFIX=real- npm run smoke                (refresh the committed real-data set in web/screenshots/)
//   SMOKE_OUT=some/dir npm run smoke                (screenshot directory override)
//   SMOKE_ROUTES="/,/qnx" npm run smoke             (only these routes)
//   SMOKE_GALLERY=1 npm run smoke                   (also regenerate the six 3:2 Devpost gallery images, scripts/gallery.mjs)
//   SMOKE_LIVE_URL=http://127.0.0.1:8765 SMOKE_ROUTES="/,/live" npm run smoke
//                                                   (against a running `make live`: the landing hero must finish a live
//                                                    run that is bit-identical to the evidence; Live run must connect)
import { createServer } from "node:http";
import { readFile, mkdir, stat } from "node:fs/promises";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const HERE = fileURLToPath(new URL("..", import.meta.url));
const DIST = join(HERE, "dist");
const PREFIX = process.env.SMOKE_PREFIX ?? "";
// Only an explicit SMOKE_PREFIX=real- (or SMOKE_OUT) writes outside build/, so a plain smoke run never touches
// tracked files.
const SHOTS = process.env.SMOKE_OUT ? resolve(process.env.SMOKE_OUT)
  : PREFIX === "real-" ? join(HERE, "screenshots") : join(HERE, "..", "build", "screenshots");
const TAKE = process.env.SMOKE_SHOTS !== "0";
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".woff2": "font/woff2", ".woff": "font/woff", ".glb": "model/gltf-binary", ".mp4": "video/mp4", ".gif": "image/gif",
  ".png": "image/png", ".py": "text/plain", ".f32": "application/octet-stream", ".jsonl": "application/x-ndjson" };

// tiny static server with Range support (videos) — mirrors what GitHub Pages serves
const server = createServer(async (req, res) => {
  try {
    let p = decodeURIComponent(new URL(req.url, "http://x").pathname);
    if (p.endsWith("/")) p += "index.html";
    const file = normalize(join(DIST, p));
    if (!file.startsWith(DIST)) { res.writeHead(403).end(); return; }
    const st = await stat(file);
    const type = TYPES[extname(file)] ?? "application/octet-stream";
    const body = await readFile(file);
    const range = req.headers.range?.match(/bytes=(\d+)-(\d*)/);
    if (range) {
      const a = +range[1], b = range[2] ? +range[2] : st.size - 1;
      res.writeHead(206, { "content-type": type, "content-range": `bytes ${a}-${b}/${st.size}`, "accept-ranges": "bytes", "content-length": b - a + 1 });
      res.end(body.subarray(a, b + 1));
    } else {
      res.writeHead(200, { "content-type": type, "content-length": st.size, "accept-ranges": "bytes" });
      res.end(body);
    }
  } catch { res.writeHead(404).end(); }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const LIVE = process.env.SMOKE_LIVE_URL?.replace(/\/+$/, "");
const origin = LIVE ?? `http://127.0.0.1:${server.address().port}`;

let browser;
try { browser = await chromium.launch({ channel: "chrome", args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }); }
catch { browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }); }

const manifest = JSON.parse(await readFile(join(DIST, "generated/data/manifest.json"), "utf8").catch(() => '{"incidents":[]}'));
const allRoutes = ["/", "/playground", "/live", "/incidents", "/gate", "/gate?view=list&split=heldout", "/detectors", "/detectors/recgate", "/faults", "/qnx", "/qnx/secure", "/qnx/faults", "/qnx/features", "/operator", "/verify",
  ...manifest.incidents.map((i) => `/incident/${encodeURIComponent(i.id)}`)];
const only = process.env.SMOKE_ROUTES?.split(",").map((r) => r.trim()).filter(Boolean);
const routes = only?.length ? allRoutes.filter((r) => only.includes(r)) : allRoutes;
// #/qnx must agree with evidence/qnx/feature_evidence.json (P0-8): read the staged copy independently.
const fe = JSON.parse(await readFile(join(DIST, "generated/data/qnx/feature_evidence.json"), "utf8").catch(() => "null"));
const feShown = fe ? `${Object.values(fe.features).filter((f) => f.status === "SHOWN [QNX]").length}/${Object.keys(fe.features).length}` : null;
const viewports = [["desktop", { width: 1440, height: 900 }], ["mobile", { width: 390, height: 844 }]];
if (TAKE) await mkdir(SHOTS, { recursive: true });

let failures = 0;
for (const [vpName, viewport] of viewports) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: vpName === "mobile" ? 2 : 1, reducedMotion: "no-preference" });
  for (const route of routes) {
    const page = await ctx.newPage();
    const errors = [];
    page.on("console", (m) => { if (m.type() === "error") errors.push(`console: ${m.text()}`); });
    page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
    // browsers abort and re-issue media requests as ranged reads; that is not an error
    page.on("requestfailed", (r) => { if (r.url().startsWith(origin) && !(/\.(mp4|gif)$/.test(r.url()) && r.failure()?.errorText === "net::ERR_ABORTED")) errors.push(`requestfailed: ${r.url()} ${r.failure()?.errorText}`); });
    page.on("response", (r) => { if (r.url().startsWith(origin) && r.status() >= 400) errors.push(`HTTP ${r.status()}: ${r.url()}`); });
    const mp4 = [];
    page.on("request", (r) => { if (/\.mp4(\?|$)/.test(r.url())) mp4.push(r.url()); });
    await page.goto(`${origin}/#${route}`, { waitUntil: "load" });
    await page.waitForSelector('main[data-loaded="1"]', { timeout: 20000 }).catch(() => errors.push("page never finished loading"));
    if (LIVE && route === "/") {
      const ok = await page.waitForFunction(() => /BIT-IDENTICAL|SAME OUTCOME|NEW EPISODE/.test(document.querySelector("[data-tstatus]")?.textContent ?? ""), null, { timeout: 60000 }).then(() => true, () => false);
      if (!ok) errors.push(`landing hero did not finish a live run that matches the evidence (status: ${await page.locator("[data-tstatus]").textContent()})`);
      console.log(`[smoke] live hero: ${await page.locator("[data-fig]").textContent()} -> ${await page.locator("[data-tstatus]").textContent()}`);
    }
    if (LIVE && route === "/live") {
      const ok = await page.waitForSelector('[data-dot][data-s="on"]', { timeout: 20000 }).then(() => true, () => false);
      if (!ok) errors.push("Live run page did not connect to the same-origin live server");
    }
    if (route === "/") {
      // landing FIG. 1: the arm canvas (or the no-WebGL fallback) and the live terminal
      await page.waitForSelector(".hero-arm canvas, .hero-arm.no-arm", { timeout: 20000 }).catch(() => errors.push("no hero arm"));
      await page.waitForTimeout(800);
      if (!(await page.locator("[data-tout]").innerText()).trim()) errors.push("hero terminal is empty");
      for (const t of ["qnx", "gate"]) {
        await page.click(`[data-ttab="${t}"]`);
        if (!(await page.locator("[data-tout]").innerText()).trim()) errors.push(`hero terminal tab ${t} is empty`);
      }
      await page.click('[data-ttab="host"]');
    }
    if (route.startsWith("/incident/")) {
      await page.waitForSelector(".stage canvas, .stage-msg:not([hidden])", { timeout: 20000 }).catch(() => errors.push("no viewer"));
      // seek just past the fork so the screenshot shows the ghost (the lanes and the 3D share one playhead)
      await page.evaluate(() => {
        const r = document.querySelector("[data-range]");
        if (r) { const lo = +r.min, hi = +r.max; r.value = String(Math.round(lo + (hi - lo) * 0.45)); r.dispatchEvent(new Event("input")); }
      });
      await page.waitForTimeout(600);
      const lanes = await page.locator(".lane-row").count();
      if (lanes !== 6) errors.push(`scrubber has ${lanes} lanes, expected 6`);
      const untagged = await page.evaluate(() => [...document.querySelectorAll(".lane-row")].filter((r) => !r.querySelector(".envc")).length);
      if (untagged) errors.push(`${untagged} scrubber lane(s) without a [HOST]/[QNX] chip`);
    }
    if (route !== "/" && !route.startsWith("/incident/")) await page.waitForTimeout(400);
    if (route === "/verify" && process.env.SMOKE_PYODIDE === "1" && vpName === "desktop") {
      await page.click("[data-run]");
      const ok = await page.waitForSelector(".vlines", { timeout: 120000 }).then(() => true, () => false);
      if (!ok) errors.push("pyodide verify did not produce output: " + (await page.locator("[data-out]").textContent()));
      else console.log("[smoke] pyodide verify output:\n  " + (await page.locator(".vlines").innerText()).split("\n").join("\n  "));
    }
    if (route === "/" && mp4.length) errors.push(`home downloaded video: ${mp4[0]}`);
    // every data-src names a staged evidence file (numbers must trace to evidence/)
    const srcs = await page.evaluate(() => [...new Set([...document.querySelectorAll("[data-src]")].map((e) => e.getAttribute("data-src")))]);
    for (const s of srcs) {
      const rel = s.replace(/^evidence\//, "");
      if (!manifest.files?.[rel]) errors.push(`data-src does not resolve to a staged evidence file: ${s}`);
    }
    // QNX sections: event order only, never timing words
    const qtext = await page.evaluate(() => [...document.querySelectorAll("[data-qnx-section]")].map((e) => e.textContent).join(" "));
    const tw = qtext.match(/\b(ms|µs|us|ns|seconds?|latency|msec|usec)\b/i);
    if (tw) errors.push(`timing word "${tw[0]}" in a QNX section`);
    if (route === "/playground") {
      if (manifest.incidents.length && !(await page.locator(".pg-inc").count())) errors.push("playground lists no featured incidents");
      if ((await page.locator(".pv-row").count()) < 8) errors.push("playground overview lists fewer than 8 experiments");
      const broken = await page.evaluate(() => [...document.querySelectorAll(".shot img")].filter((i) => !i.complete || !i.naturalWidth).length);
      if (broken) errors.push(`${broken} incident thumbnail(s) failed to load`);
    } else if (route !== "/" && !(await page.locator(".pg-insp [data-copy]").count())) errors.push("playground inspector has no reproduce command");
    if (route !== "/" && route !== "/playground") {
      const vis = await page.evaluate(() => [...document.querySelectorAll("[data-stage-root] section")].filter((x) => x.offsetParent !== null).length
        + [...document.querySelectorAll("[data-stage-root] > *")].filter((x) => x.offsetParent !== null).length);
      if (!vis) errors.push("experiment shows nothing (every section hidden)");
    }
    const h1 = await page.locator("h1").first().textContent().catch(() => null);
    if (!h1) errors.push("no <h1>");
    // accessible text of the h1 (aria-hidden decoration excluded) must not repeat itself
    const h1a = await page.evaluate(() => {
      const h = document.querySelector("h1");
      if (!h) return "";
      const w = document.createTreeWalker(h, NodeFilter.SHOW_TEXT);
      let t = "";
      for (let n = w.nextNode(); n; n = w.nextNode()) if (!n.parentElement?.closest("[aria-hidden='true']")) t += n.textContent;
      return t.replace(/\s+/g, " ").trim();
    });
    if (route === "/" && h1a !== "Every robot ask for help becomes a test") errors.push(`hero h1 accessible text is ${JSON.stringify(h1a)}`);
    if (route === "/qnx" && feShown) {
      const got = (await page.locator("[data-qnx-shown]").textContent().catch(() => null))?.trim();
      if (got !== feShown) errors.push(`#/qnx shows ${got} features, feature_evidence.json says ${feShown}`);
      const hasTrace = Object.keys(manifest.files ?? {}).some((f) => /^qnx\/trace_order_[^/]+\.json$/.test(f));
      if (hasTrace && !(await page.locator(".qlane svg").count())) errors.push("#/qnx has no event-order lane");
      if (manifest.files?.["qnx/open_vs_secure.json"] && !(await page.locator(".ab-table").count())) errors.push("#/qnx has no open-vs-secure table");
      if (!(await page.locator(".fm-table").count())) errors.push("#/qnx has no QNX fault matrix");
    }
    if (vpName === "mobile") {
      const clipped = await page.evaluate(() => [...document.querySelectorAll(".nav a")].filter((a) => {
        const r = a.getBoundingClientRect(); return r.right > window.innerWidth + 1 || r.left < -1; }).map((a) => a.textContent));
      if (clipped.length) errors.push(`mobile nav items cut off: ${clipped.join(", ")}`);
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    if (overflow > 1) errors.push(`horizontal overflow ${overflow}px`);
    const name = `${PREFIX}${vpName}-${route === "/" ? "home" : route.slice(1).replace(/[^a-z0-9]+/gi, "-").replace(/-+$/, "")}.png`;
    // full-page shots of very tall pages are capped (Chromium repeats tiles past 16k device px)
    const tall = await page.evaluate(() => document.documentElement.scrollHeight);
    if (TAKE) await page.screenshot({ path: join(SHOTS, name), fullPage: !route.startsWith("/incident/") && route !== "/playground" && tall * (vpName === "mobile" ? 2 : 1) < 16000 });
    if (route.startsWith("/incident/") && TAKE) {
      await page.click('[data-mode="split"]');
      await page.waitForTimeout(400);
      await page.screenshot({ path: join(SHOTS, name.replace(".png", "-split.png")) });
      await page.evaluate(() => { const r = document.querySelector("[data-range]"); r.value = r.max; r.dispatchEvent(new Event("input")); });
      await page.waitForTimeout(500);
      await page.click('[data-mode="overlay"]');
      await page.waitForTimeout(300);
      if (!(await page.locator('[data-reveal="verdict"].on').count())) errors.push("verdict lane did not reveal at the end");
      await page.screenshot({ path: join(SHOTS, name.replace(".png", "-end.png")) });
    }
    const status = errors.length ? "FAIL" : "ok  ";
    if (errors.length) failures++;
    console.log(`[smoke] ${status} ${vpName.padEnd(7)} #${route}  h1=${JSON.stringify(h1?.trim().slice(0, 40))}${errors.length ? "\n        " + errors.join("\n        ") : ""}`);
    await page.close();
  }
  await ctx.close();
}
await browser.close();
server.close();
console.log(`[smoke] ${failures ? `${failures} page(s) FAILED` : "all pages loaded without console errors"} (${routes.length} routes x ${viewports.length} viewports)`);
if (process.env.SMOKE_GALLERY === "1" && !failures) {
  const { spawnSync } = await import("node:child_process");
  const g = spawnSync(process.execPath, [join(HERE, "scripts", "gallery.mjs")], { stdio: "inherit" });
  if (g.status !== 0) failures++;
}
process.exit(failures ? 1 : 0);
