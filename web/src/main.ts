import "./styles/fonts.css";
import "./styles/base.css";
import "./styles/pages.css";
import { getManifest, type Manifest } from "./data";
import { forkMark } from "./ui/ui";

type Page = (el: HTMLElement, man: Manifest | null, params: string[], query: URLSearchParams) => Promise<void | (() => void)>;

const ROUTES: [RegExp, string, () => Promise<{ default: Page }>][] = [
  [/^\/?$/, "home", () => import("./pages/home")],
  [/^\/incidents\/?$/, "incidents", () => import("./pages/incidents")],
  [/^\/incident\/([^/]+)\/?$/, "incidents", () => import("./pages/incident")],
  [/^\/gate\/?$/, "gate", () => import("./pages/ci")],
  [/^\/ci\/?$/, "gate", () => import("./pages/ci")], // old links keep working
  [/^\/detectors\/?$/, "detectors", () => import("./pages/detectors")],
  [/^\/faults\/?$/, "qnx", () => import("./pages/faults")],
  [/^\/qnx\/?$/, "qnx", () => import("./pages/qnx")],
  [/^\/operator\/?$/, "operator", () => import("./pages/operator")],
  [/^\/verify\/?$/, "verify", () => import("./pages/verify")],
];

const NAV: [string, string, string][] = [
  ["", "home", "Story"], ["incidents", "incidents", "Incidents"], ["gate", "gate", "Gate"], ["operator", "operator", "Operator"], ["detectors", "detectors", "Detectors"],
  ["qnx", "qnx", "QNX"], ["verify", "verify", "Verify"],
];

const app = document.getElementById("app")!;
let cleanup: void | (() => void);

function shell(man: Manifest | null) {
  app.innerHTML = `
  <a class="skip" href="#main" data-skip>Skip to content</a>
  ${man?.fixture ? `<div class="fixture-banner" role="note">Test fixture: the numbers and verdicts on this build are invented to test the layout. They are not Lockstep results.</div>` : ""}
  <header class="site-head">
    <a class="wordmark" href="#/">${forkMark()}Lockstep</a>
    <nav class="nav" aria-label="Primary">${NAV.map(([h, k, t]) => `<a href="#/${h}" data-nav="${k}">${t}</a>`).join("")}</nav>
    <span class="sim-badge" title="Every arm on this site is a MuJoCo simulation">Simulation</span>
  </header>
  <main id="main" tabindex="-1"></main>
  <footer class="site-foot">
    <p>Lockstep is an entry to the QNX Global Hackathon. Every figure is labelled [HOST] (host build, simulation) or [QNX] (QNX 8.0 target in QEMU). We report no QNX timing. Nothing here claims to be safe, certified or compliant.</p>
    <p>Robot meshes: MuJoCo Menagerie SO-101 (Apache-2.0). See NOTICE.</p>
  </footer>`;
  app.querySelector<HTMLAnchorElement>("[data-skip]")!.addEventListener("click", (e) => {
    e.preventDefault();
    (document.getElementById("main") as HTMLElement).focus();
  });
}

async function route(man: Manifest | null) {
  const raw = location.hash.replace(/^#/, "") || "/";
  const [rawPath, rawQuery = ""] = raw.split("?");
  const path = decodeURIComponent(rawPath) || "/";
  const query = new URLSearchParams(rawQuery);
  const main = document.getElementById("main")!;
  if (typeof cleanup === "function") cleanup();
  cleanup = undefined;
  for (const [re, nav, load] of ROUTES) {
    const m = path.match(re);
    if (!m) continue;
    document.querySelectorAll<HTMLAnchorElement>("[data-nav]").forEach((a) => {
      if (a.dataset.nav === nav) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    main.innerHTML = "";
    main.dataset.page = nav;
    try {
      const page = (await load()).default;
      main.dataset.loaded = "0";
      cleanup = await page(main, man, m.slice(1), query);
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

(async () => {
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
