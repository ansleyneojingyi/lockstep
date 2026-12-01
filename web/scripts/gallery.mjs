// Devpost gallery: nine 3:2 images (1500x1000) taken from the built site (web/dist) with real evidence.
//
//   npm run build && npm run gallery          -> ../devpost/gallery/0N-*.png (captions: devpost/gallery/captions.md)
//   GALLERY_INCIDENT=heldout-620021-ask0 npm run gallery
//
// Every image is a viewport capture of a real page: nothing is composited or retouched. The incident shot is
// taken in split view at the incident's last tick, i.e. after the fork, where the ghost arm (nobody answered)
// and the real arm (help came) have visibly diverged and the verdict lane is revealed.
import { createServer } from "node:http";
import { readFile, mkdir, stat } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const HERE = fileURLToPath(new URL("..", import.meta.url));
const DIST = join(HERE, "dist");
const OUT = join(HERE, "..", "devpost", "gallery");
const INCIDENT = process.env.GALLERY_INCIDENT ?? "heldout-620021-ask0";
const W = 1500, H = 1000;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".woff2": "font/woff2", ".woff": "font/woff", ".glb": "model/gltf-binary", ".mp4": "video/mp4", ".gif": "image/gif",
  ".png": "image/png", ".f32": "application/octet-stream", ".jsonl": "application/x-ndjson" };

const server = createServer(async (req, res) => {
  try {
    let p = decodeURIComponent(new URL(req.url, "http://x").pathname);
    if (p.endsWith("/")) p += "index.html";
    const file = normalize(join(DIST, p));
    if (!file.startsWith(DIST)) { res.writeHead(403).end(); return; }
    const st = await stat(file);
    const body = await readFile(file);
    const type = TYPES[extname(file)] ?? "application/octet-stream";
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
const origin = `http://127.0.0.1:${server.address().port}`;

let browser;
try { browser = await chromium.launch({ channel: "chrome", args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }); }
catch { browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }); }
const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1, reducedMotion: "no-preference" });
await mkdir(OUT, { recursive: true });

async function open(route) {
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto(`${origin}/#${route}`, { waitUntil: "load" });
  await page.waitForSelector('main[data-loaded="1"]', { timeout: 20000 });
  await page.waitForTimeout(route === "/" ? 1800 : 500);   // home: let the headline's one load animation finish
  return { page, errors };
}

/** Scroll so that `sel` starts `top` px below the (sticky) site header. */
async function scrollTo(page, sel, top = 24) {
  const ok = await page.evaluate(([s, t]) => {
    const el = document.querySelector(s);
    if (!el) return false;
    const hdr = document.querySelector("header.site, .site-header, body > header");
    const hh = hdr && getComputedStyle(hdr).position.match(/sticky|fixed/) ? hdr.getBoundingClientRect().height : 0;
    window.scrollTo(0, Math.max(0, el.getBoundingClientRect().top + window.scrollY - hh - t));
    return true;
  }, [sel, top]);
  if (!ok) throw new Error(`gallery: selector ${sel} not found`);
  await page.waitForTimeout(300);
}

const shots = [
  ["01-home.png", "/", async (page) => {
    // the Incident Scrubber on its last tick: verdict and gate lanes revealed, ghost and real arm diverged
    await page.waitForSelector(".stage.live canvas", { timeout: 20000 }).catch(() => {});
    await page.evaluate(() => { const r = document.querySelector("[data-range]"); r.value = r.max; r.dispatchEvent(new Event("input")); });
    await page.waitForTimeout(800);
    await scrollTo(page, ".inc-tabs", 16);
  }],
  ["02-incident-split.png", `/incident/${encodeURIComponent(INCIDENT)}`, async (page) => {
    await page.waitForSelector(".stage.live canvas, .stage-msg:not([hidden])", { timeout: 20000 });
    await page.click('[data-mode="split"]');
    await page.evaluate(() => { const r = document.querySelector("[data-range]"); r.value = r.max; r.dispatchEvent(new Event("input")); });
    await page.waitForTimeout(1200);
    await scrollTo(page, "main h1", 8);
  }],
  ["03-qnx-event-order.png", "/qnx", async (page) => { await scrollTo(page, "#lane-h", 24); }],
  ["04-qnx-fault-matrix.png", "/qnx", async (page) => { await scrollTo(page, "#fm-h", 24); }],
  ["05-detectors.png", "/detectors", async (page) => { await scrollTo(page, ".det-primary", 16); }],
  ["06-ci-gate.png", "/gate?view=list&split=heldout", async () => {}],   // held-out cards only: matches "5 of 20 held-out fixed"
  ["07-operator-inbox.png", "/operator", async (page) => { await scrollTo(page, "main h1", 8); }],
  ["08-qnx-open-vs-secure.png", "/qnx", async (page) => { await scrollTo(page, "#ab-h", 24); }],
  ["09-recoverability-gate.png", "/detectors", async (page) => { await scrollTo(page, "#rg-h", 16); }],
];

let failures = 0;
for (const [file, route, prep] of shots) {
  const { page, errors } = await open(route);
  try {
    await prep(page);
    await page.screenshot({ path: join(OUT, file) });
    const size = (await stat(join(OUT, file))).size;
    if (size > 5 * 1024 * 1024) errors.push(`${file} is ${size} bytes (> 5 MB)`);
    console.log(`[gallery] ${errors.length ? "FAIL" : "ok  "} ${file}  #${route}  ${(size / 1024).toFixed(0)} KiB${errors.length ? "\n          " + errors.join("\n          ") : ""}`);
  } catch (e) {
    errors.push(String(e));
    console.log(`[gallery] FAIL ${file}  ${e}`);
  }
  if (errors.length) failures++;
  await page.close();
}
await browser.close();
server.close();
process.exit(failures ? 1 : 0);
