import "./styles/fonts.css";
import "./styles/base.css";
import "./styles/pages.css";
import "./styles/site.css";
import "./styles/playground.css";
import { getManifest, type Manifest } from "./data";
import { lockMark } from "./ui/ui";

import { EXPERIMENTS, experimentFor, mountPlayground } from "./pages/playground";

const NAV: [string, string, string][] = [
  ["", "home", "PRODUCT"], ["playground", "playground", "PLAYGROUND"], ["live", "live", "LIVE"], ["qnx", "qnx", "QNX"], ["gate", "gate", "EVALUATION"], ["verify", "verify", "VERIFY"],
];

const app = document.getElementById("app")!;
let cleanup: void | (() => void);

function shell(man: Manifest | null) {
  const groups = [...new Set(EXPERIMENTS.map((e) => e.group))];
  app.innerHTML = `
  <a class="skip" href="#main" data-skip>Skip to content</a>
  ${man?.fixture ? `<div class="fixture-banner" role="note">Test fixture: the numbers and verdicts on this build are invented to test the layout. They are not Lockstep results.</div>` : ""}
  <header class="site-head">
    <a class="wordmark" href="#/">${lockMark()}<span>lockstep</span></a>
    <nav class="nav" aria-label="Primary">${NAV.map(([h, k, t]) => `<a href="#/${h}" data-nav="${k}">${t}</a>`).join("")}</nav>
    <div class="head-cta">
      <span class="sim-badge" title="Every arm on this site is a MuJoCo simulation">SIMULATION</span>
      <a class="btn-f" href="#/playground">OPEN PLAYGROUND</a>
    </div>
  </header>
  <main id="main" tabindex="-1"></main>
  <footer class="site-foot">
    <div class="foot-grid">
      <p class="foot-big">Ask.<br>Fork.<br>Test.</p>
      ${groups.map((g) => `<div><p class="foot-h">${g.toUpperCase()}</p>${EXPERIMENTS.filter((e) => e.group === g).map((e) => `<a href="${e.key === "replay" ? "#/playground" : `#${e.route}`}">${e.title}</a>`).join("")}</div>`).join("")}
    </div>
    <p class="foot-fine">Lockstep is an entry to the QNX Global Hackathon. Every figure is labelled [HOST] (host build, simulation) or [QNX] (QNX 8.0 target in QEMU). We report no QNX timing. Nothing here claims to be safe, certified or compliant. Robot meshes: MuJoCo Menagerie SO-101 (Apache-2.0); see NOTICE. QNX is a trademark of BlackBerry Limited; this project is not affiliated with or endorsed by it.</p>
  </footer>`;
  app.querySelector<HTMLAnchorElement>("[data-skip]")!.addEventListener("click", (e) => {
    e.preventDefault();
    (document.getElementById("main") as HTMLElement).focus();
  });
}

function navKey(path: string, expKey: string | null): string {
  if (path === "/") return "home";
  if (expKey === "live") return "live";
  if (["held", "secure", "qfaults", "features", "operator"].includes(expKey ?? "")) return "qnx";
  if (["gate", "detectors", "recgate", "faults"].includes(expKey ?? "")) return "gate";
  if (expKey === "verify") return "verify";
  return "playground";
}

async function route(man: Manifest | null) {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [rawPath, rawQuery = ""] = raw.split("?");
  const path = decodeURIComponent(rawPath) || "/";
  const query = new URLSearchParams(rawQuery);
  const main = document.getElementById("main")!;
  if (typeof cleanup === "function") cleanup();
  cleanup = undefined;
  const hit = path === "/" ? null : experimentFor(path);
  if (path === "/" || hit) {
    const key = navKey(path, hit?.exp?.key ?? null);
    document.querySelectorAll<HTMLAnchorElement>("[data-nav]").forEach((a) => {
      if (a.dataset.nav === key) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    main.innerHTML = "";
    main.dataset.page = hit ? (hit.exp?.key ?? "playground") : "home";
    main.dataset.layout = hit ? "playground" : "landing";
    try {
      main.dataset.loaded = "0";
      cleanup = hit ? await mountPlayground(main, man, hit.exp, hit.params, query) : await (await import("./pages/landing")).default(main, man);
      main.dataset.loaded = "1";
    } catch (err) {
      console.error(err);
      main.innerHTML = `<div class="page-head"><h1>This page failed to load</h1><p>${String(err)}</p></div>`;
    }
    return;
  }
  main.innerHTML = `<div class="page-head"><h1>Nothing at ${path}</h1><p><a href="#/">Go to the start page</a></p></div>`;
}

// After a redeploy an open tab may ask for a chunk that no longer exists: reload once to pick up the new index.
window.addEventListener("vite:preloadError", () => {
  try {
    if (sessionStorage.getItem("ls-reloaded") === "1") return;
    sessionStorage.setItem("ls-reloaded", "1");
  } catch { /* storage blocked: reload anyway */ }
  location.reload();
});

// Recording mode for filming the demo: /?kiosk=1#/live hides the site header, footer, playground sidebar and inspector.
if (new URLSearchParams(location.search).get("kiosk") === "1") document.documentElement.dataset.kiosk = "1";

// Thumbnail mode (scripts/thumbs.mjs): /?thumb=<incident id> draws only that incident's last frame.
const thumbId = new URLSearchParams(location.search).get("thumb");

(async () => {
  if (thumbId) {
    app.innerHTML = `<div id="thumb" class="thumb-stage"></div>`;
    const man = await getManifest();
    const ok = man ? await (await import("./ui/still")).renderStill(document.getElementById("thumb")!, man, thumbId) : false;
    document.documentElement.dataset.thumb = ok ? "ready" : "failed";
    return;
  }
  shell(null); // header and footer paint at once; the manifest only adds the fixture banner
  const man = await getManifest();
  if (man?.fixture) {
    app.querySelector(".site-head")!.insertAdjacentHTML("beforebegin", `<div class="fixture-banner" role="note">Test fixture: the numbers and verdicts on this build are invented to test the layout. They are not Lockstep results.</div>`);
  }
  window.addEventListener("hashchange", () => {
    route(man).then(() => window.scrollTo(0, 0));
  });
  await route(man);
  document.documentElement.dataset.ready = "1";
})();
