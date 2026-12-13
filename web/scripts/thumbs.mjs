// Render one still per incident (the recorded poses at the last tick, drawn by the site's own three.js viewer)
// into public/thumbs/<id>.jpg, plus public/thumbs/index.json recording the sha256 of the pose files each one
// was drawn from. The site shows a thumbnail only while those hashes match the staged evidence.
//
//   npm run build && npm run thumbs
import { createServer } from "node:http";
import { readFile, writeFile, mkdir, stat } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const HERE = fileURLToPath(new URL("..", import.meta.url));
const DIST = join(HERE, "dist");
const OUT = join(HERE, "public", "thumbs");
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
  ".woff2": "font/woff2", ".glb": "model/gltf-binary", ".png": "image/png", ".f32": "application/octet-stream", ".jsonl": "application/x-ndjson" };
const server = createServer(async (req, res) => {
  try {
    let p = decodeURIComponent(new URL(req.url, "http://x").pathname);
    if (p.endsWith("/")) p += "index.html";
    const file = normalize(join(DIST, p));
    if (!file.startsWith(DIST)) { res.writeHead(403).end(); return; }
    await stat(file);
    res.writeHead(200, { "content-type": TYPES[extname(file)] ?? "application/octet-stream" });
    res.end(await readFile(file));
  } catch { res.writeHead(404).end(); }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const origin = `http://127.0.0.1:${server.address().port}`;
const manifest = JSON.parse(await readFile(join(DIST, "generated/data/manifest.json"), "utf8"));
let browser;
try { browser = await chromium.launch({ channel: "chrome", args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }); }
catch { browser = await chromium.launch({ args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] }); }
await mkdir(OUT, { recursive: true });
const index = {};
let failed = 0;
for (const inc of manifest.incidents) {
  const page = await browser.newPage({ viewport: { width: 720, height: 450 }, deviceScaleFactor: 1.5 });
  await page.goto(`${origin}/?thumb=${encodeURIComponent(inc.id)}`);
  const state = await page.waitForFunction(() => document.documentElement.dataset.thumb, null, { timeout: 30000 }).then((h) => h.jsonValue()).catch(() => "timeout");
  if (state !== "ready") { console.log(`[thumbs] FAIL ${inc.id}: ${state}`); failed++; await page.close(); continue; }
  await page.waitForTimeout(300);
  await page.locator("#thumb").screenshot({ path: join(OUT, `${inc.id}.jpg`), type: "jpeg", quality: 84 });
  const f = (n) => manifest.files[`incidents/${inc.id}/${n}`]?.sha256 ?? null;
  index[inc.id] = { real_sha256: f("real.f32"), ghost_sha256: f("ghost.f32") };
  console.log(`[thumbs] ok   ${inc.id}`);
  await page.close();
}
await writeFile(join(OUT, "index.json"), JSON.stringify({ schema: "lockstep/thumbs/v1", note: "Last-tick stills of the recorded poses, drawn by web/src/ui/still.ts; shown only while the pose hashes match the staged evidence.", thumbs: index }, null, 1) + "\n");
await browser.close();
server.close();
process.exit(failed ? 1 : 0);
