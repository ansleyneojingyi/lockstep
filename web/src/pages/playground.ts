// Playground. Two views:
//   #/playground          overview: featured incidents as rendered stills, then every experiment as one quiet row
//                         with a small figure drawn from that experiment's own evidence
//   any experiment route  three panes: experiment list | the experiment | inspector (reproduce, evidence, where it ran)
// Inside an experiment the page shows one focused section; long caveats and source lines sit behind one "Notes"
// toggle (they stay in the page, one click away). Old routes (#/gate, #/qnx, #/incident/<id>, ...) still work.
import {
  featuredIncidents, getCi, getOpenVsSecure, getQnxLane, getQnxTrace, getRecgateSummary, getSummaryIndex, getThumbs, incidentTitle, snum, verdictOf,
  type Featured, type Manifest,
} from "../data";
import { esc, setTitle } from "../ui/ui";

export type PageFn = (el: HTMLElement, man: Manifest | null, params: string[], query: URLSearchParams) => Promise<void | (() => void)>;

type Icon = "live" | "replay" | "list" | "gate" | "bars" | "curve" | "grid" | "pause" | "lock" | "matrix" | "check" | "inbox" | "verify";
export interface Experiment {
  key: string; group: string; title: string; route: string; env: ("HOST" | "QNX")[]; icon: Icon;
  /** one line, shown under the title */
  question: string;
  /** the overview row's second line (a few words) */
  blurb: string;
  /** h2 ids of the page sections this experiment shows (others are hidden); omit to show the whole page */
  sections?: string[];
  files: string[]; cmd: string;
  load: () => Promise<{ default: PageFn }>;
}

const qnx = () => import("./qnx"), det = () => import("./detectors");
export const EXPERIMENTS: Experiment[] = [
  { key: "live", group: "Live", title: "Live run", route: "/live", env: ["HOST", "QNX"], icon: "live",
    question: "Run it now: an episode, its forks and the verdict on the host, or a held HELP on the QNX 8.0 kernel.", blurb: "Computed on the spot, host or QNX",
    files: ["tools/live_server.py", "tools/live_qnx.py", "evalx/shadow.py", "evalx/ghost.py", "core/gate.c", "qnx/show.sh"], cmd: "make live", load: () => import("./live") },
  { key: "replay", group: "Incidents", title: "Incident replay", route: "/incident", env: ["HOST"], icon: "replay",
    question: "When the policy asked for help, was the ask worth it?", blurb: "Scrub one ask, with its ghost",
    files: ["evidence/incidents/<id>/events.json", "evidence/incidents/<id>/verdict.json", "evidence/incidents/<id>/real.f32", "evidence/incidents/<id>/ghost.f32"],
    cmd: "make demo-host", load: () => import("./incident") },
  { key: "incidents", group: "Incidents", title: "All incidents", route: "/incidents", env: ["HOST"], icon: "list",
    question: "Every recorded ask, judged by its own forks.", blurb: "Justified, too late or unnecessary",
    files: ["evidence/incidents/"], cmd: "make eval", load: () => import("./incidents") },
  { key: "gate", group: "Evaluation", title: "Release gate", route: "/gate", env: ["HOST"], icon: "gate",
    question: "Does the next model fix the cards without breaking others?", blurb: "Every card, v1 against v2",
    files: ["evidence/ci/v1_vs_v2.json", "evidence/summary.json"], cmd: "make ci", load: () => import("./ci") },
  { key: "detectors", group: "Evaluation", title: "Help detectors", route: "/detectors", env: ["HOST"], icon: "bars", sections: ["fa", "fr-h", "pb"],
    question: "Which way of deciding when to ask buys the most rescues per ask?", blurb: "Rescues per ask, by detector",
    files: ["evidence/eval/helpiq.json", "evidence/frontier.json", "evidence/detectors.json"], cmd: "make eval", load: det },
  { key: "recgate", group: "Evaluation", title: "Recoverability gate", route: "/detectors/recgate", env: ["HOST"], icon: "curve", sections: ["rg-h"],
    question: "Can the model skip asks that help would not rescue?", blurb: "Pre-registered, with a guard",
    files: ["evidence/eval/recgate.json", "evidence/recgate_summary.json", "evidence/eval/preregistration_v2.yaml"], cmd: "make recgate", load: det },
  { key: "faults", group: "Evaluation", title: "Host fault matrix", route: "/faults", env: ["HOST"], icon: "grid",
    question: "When a process dies or the bus lies, does the arm end in the expected hold?", blurb: "Injected faults, expected holds",
    files: ["evidence/faults/fault_matrix.json"], cmd: "make test", load: () => import("./faults") },
  { key: "held", group: "QNX target", title: "Held reply", route: "/qnx", env: ["QNX"], icon: "pause", sections: ["lane-h"],
    question: "On QNX 8.0, does a request for help really hold the model?", blurb: "Kernel event order of one HELP",
    files: ["evidence/qnx/trace_order_*.json"], cmd: "make qnx-run", load: qnx },
  { key: "secure", group: "QNX target", title: "Open vs secure", route: "/qnx/secure", env: ["QNX"], icon: "lock", sections: ["ab-h"],
    question: "Which hostile actions does the security policy stop?", blurb: "Same attacks, two images",
    files: ["evidence/qnx/open_vs_secure.json", "evidence/qnx/open_vs_secure/"], cmd: "make qnx-open-vs-secure", load: qnx },
  { key: "qfaults", group: "QNX target", title: "Fault matrix", route: "/qnx/faults", env: ["QNX"], icon: "matrix", sections: ["fm-h"],
    question: "Do injected faults end in the expected mode on the target?", blurb: "Faults on the QNX target",
    files: ["evidence/qnx/fault_matrix_qnx.json"], cmd: "make qnx-lanes", load: qnx },
  { key: "features", group: "QNX target", title: "Feature table", route: "/qnx/features", env: ["QNX"], icon: "check", sections: ["ft-h"],
    question: "Which QNX features are used, and where is each one in the code?", blurb: "Each feature, its log and its line",
    files: ["evidence/qnx/feature_evidence.json"], cmd: "make qnx-lanes", load: qnx },
  { key: "operator", group: "QNX target", title: "Operator inbox", route: "/operator", env: ["QNX"], icon: "inbox",
    question: "What does the operator see while a request for help is held?", blurb: "A held HELP, step by step",
    files: ["evidence/qnx/x86_64-tcg-lane2/"], cmd: "make qnx-run", load: () => import("./operator") },
  { key: "verify", group: "Verify", title: "Re-run the checks", route: "/verify", env: ["HOST", "QNX"], icon: "verify",
    question: "Re-derive every number on this site from the evidence files, in your browser.", blurb: "Runs tools/verify.py",
    files: ["evidence/SHA256SUMS", "tools/verify.py"], cmd: "make verify", load: () => import("./verify") },
];

/** Which view a path opens. */
export function experimentFor(path: string): { exp: Experiment | null; params: string[] } | null {
  const p = path.replace(/\/+$/, "") || "/";
  let m: RegExpMatchArray | null;
  if (p === "/playground") return { exp: null, params: [] };
  if ((m = p.match(/^\/incident\/([^/]+)$/))) return { exp: EXPERIMENTS.find((e) => e.key === "replay")!, params: [decodeURIComponent(m[1])] };
  if (p === "/ci") return { exp: EXPERIMENTS.find((e) => e.key === "gate")!, params: [] };
  const e = EXPERIMENTS.find((x) => x.route === p);
  return e && e.key !== "replay" ? { exp: e, params: [] } : null;
}

/* ---------------- small hand-drawn glyphs (16 px, 1.5 stroke) ---------------- */
const ICON: Record<Icon, string> = {
  live: '<circle cx="8" cy="8" r="2.2" fill="currentColor" stroke="none"/><path d="M4.4 4.4a5 5 0 0 0 0 7.2M11.6 4.4a5 5 0 0 1 0 7.2"/>',
  replay: '<circle cx="8" cy="8" r="6"/><path d="M7 5.6 10.4 8 7 10.4Z" fill="currentColor" stroke="none"/>',
  list: '<path d="M3 4.5h10M3 8h10M3 11.5h6"/>',
  gate: '<path d="M3 13V5.5L8 3l5 2.5V13"/><path d="M6 13V8h4v5"/>',
  bars: '<path d="M3.5 13V8M8 13V3.5M12.5 13V6"/>',
  curve: '<path d="M2.5 12.5C5 12.5 6 4 8.5 4S11.5 9 13.5 9"/><circle cx="8.5" cy="4" r="1" fill="currentColor"/>',
  grid: '<rect x="3" y="3" width="4" height="4"/><rect x="9" y="3" width="4" height="4"/><rect x="3" y="9" width="4" height="4"/><rect x="9" y="9" width="4" height="4" fill="currentColor"/>',
  pause: '<path d="M2.5 8h3M10.5 8h3"/><path d="M7 5v6M9 5v6"/>',
  lock: '<rect x="3.5" y="7" width="9" height="6.5" rx="1"/><path d="M5.5 7V5.5a2.5 2.5 0 0 1 5 0V7"/>',
  matrix: '<path d="M3 3h10v10H3zM3 6.5h10M3 10h10M6.5 3v10M10 3v10"/>',
  check: '<path d="M3 4.5h1.5M3 8h1.5M3 11.5h1.5M7 4.5h6M7 8h6M7 11.5h4"/>',
  inbox: '<path d="M2.5 9.5 4.5 3.5h7l2 6v3h-11z"/><path d="M2.5 9.5h3.5l.8 1.5h2.4l.8-1.5h3.5"/>',
  verify: '<path d="M8 2.5 13 4.5v3.7c0 2.8-2.1 4.6-5 5.3-2.9-.7-5-2.5-5-5.3V4.5z"/><path d="m5.8 8.2 1.6 1.6 3-3.2"/>',
};
const icon = (k: Icon) => `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">${ICON[k]}</svg>`;

/* ---------------- data glyphs for the overview rows (drawn from the experiment's own evidence) ---------------- */
type Glyph = string;
const W = 96, H = 44;
const svg = (body: string, label: string) => `<svg class="gl" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${body}</svg>`;
function gBars(v: { x: number; tone: string; label: string }[], label: string): Glyph {
  const mx = Math.max(1e-9, ...v.map((b) => b.x)), bw = 12, gap = 8, x0 = (W - (v.length * bw + (v.length - 1) * gap)) / 2;
  return svg(v.map((b, i) => { const h = Math.max(2, (b.x / mx) * (H - 8)); return `<rect class="${b.tone}" x="${x0 + i * (bw + gap)}" y="${H - 4 - h}" width="${bw}" height="${h}" rx="1"/>`; }).join("")
    + `<path class="base" d="M6 ${H - 3.5}H${W - 6}"/>`, label);
}
function gCells(tones: string[], cols: number, label: string): Glyph {
  const rows = Math.ceil(tones.length / cols), s = Math.min((W - 8) / cols, (H - 4) / rows) - 2;
  const x0 = (W - cols * (s + 2)) / 2, y0 = (H - rows * (s + 2)) / 2;
  return svg(tones.map((t, i) => `<rect class="${t}" x="${x0 + (i % cols) * (s + 2)}" y="${y0 + Math.floor(i / cols) * (s + 2)}" width="${s}" height="${s}" rx="1"/>`).join(""), label);
}
function gLane(kinds: string[], label: string): Glyph {
  const n = kinds.length, step = (W - 12) / Math.max(1, n - 1);
  return svg(`<path class="base" d="M6 ${H / 2}H${W - 6}"/>` + kinds.map((k, i) => k === "amber"
    ? `<rect class="amber" x="${6 + i * step - 3}" y="${H / 2 - 9}" width="6" height="18" rx="1"/>`
    : `<circle class="${k}" cx="${6 + i * step}" cy="${H / 2}" r="2.6"/>`).join(""), label);
}
function gMix(parts: { n: number; tone: string }[], label: string): Glyph {
  const tot = parts.reduce((a, b) => a + b.n, 0) || 1; let x = 6;
  return svg(parts.map((p) => { const w = (p.n / tot) * (W - 12); const r = `<rect class="${p.tone}" x="${x}" y="${H / 2 - 6}" width="${Math.max(0, w - 1.5)}" height="12" rx="1"/>`; x += w; return r; }).join(""), label);
}

async function glyphs(man: Manifest | null): Promise<Record<string, Glyph>> {
  const [ix, ci, rg, tr, ab] = await Promise.all([getSummaryIndex(man), getCi(man), getRecgateSummary(man), getQnxTrace(man), getOpenVsSecure(man)]);
  const g: Record<string, Glyph> = {};
  const vm = [["verdict_justified", "acc"], ["verdict_too_late", "bad"], ["verdict_unnecessary", "amber"], ["verdict_ambiguous", "violet"]]
    .map(([k, tone]) => ({ n: snum(ix, k) ?? 0, tone }));
  if (vm.some((x) => x.n)) g.incidents = gMix(vm, `Verdicts: ${vm.map((x) => x.n).join(", ")}`);
  if (ci) g.gate = gCells(ci.rows.slice(0, 40).map((r) => ({ fixed: "acc", regressed: "bad", still_failing: "amber" } as Record<string, string>)[r.verdict] ?? "dim"), 10, `${ci.rows.length} cards`);
  const sh = snum(ix, "firstask_net_rescue_per_ask_deadline_or_risk"), cl = snum(ix, "firstask_net_rescue_per_ask_clock"), rn = snum(ix, "firstask_net_rescue_per_ask_random");
  if (sh !== null && cl !== null && rn !== null) g.detectors = gBars([{ x: sh, tone: "acc", label: "shipped" }, { x: cl, tone: "dim", label: "clock" }, { x: rn, tone: "dim", label: "random" }], `Shipped ${sh}, clock ${cl}, random ${rn}`);
  const rv = (id: string) => { const e = rg?.entries.find((x) => x.id === id); return typeof e?.value === "number" ? e.value : null; };
  const rgG = rv("rg_gate_net_rescue_per_ask"), rgC = rv("rg_clock_net_rescue_per_ask");
  if (rgG !== null && rgC !== null) g.recgate = gBars([{ x: rgG, tone: "acc", label: "gate" }, { x: rgC, tone: "dim", label: "clock" }], `Gate ${rgG}, clock ${rgC}`);
  const fp = snum(ix, "fault_matrix_pass"), ft = snum(ix, "fault_matrix_total");
  if (fp !== null && ft) g.faults = gCells(Array.from({ length: 20 }, (_, i) => (i < Math.round((fp / ft) * 20) ? "acc" : "bad")), 10, `${fp}/${ft} runs`);
  if (tr) g.held = gLane(tr.events.map((e) => (e.event === "REPLY" ? "amber" : e.event.includes("takeover") ? "violet" : e.actor === "user_event" ? "ice" : "dim")), "Kernel event order");
  if (ab) {
    const den = (c: string) => ab.rows.filter((r) => r.cols[c]?.outcome === "denied").length;
    g.secure = gBars([{ x: den("open_uid1100"), tone: "dim", label: "open" }, { x: den("secure_uid1100"), tone: "acc", label: "secure" }], `Denied: open ${den("open_uid1100")}, secure ${den("secure_uid1100")} of ${ab.rows.length}`);
  }
  const qp = snum(ix, "qnx_fault_matrix_pass"), qt = snum(ix, "qnx_fault_matrix_total"), qr = snum(ix, "qnx_fault_rows");
  if (qp !== null && qt && qr) g.qfaults = gCells(Array.from({ length: qr }, (_, i) => (i < Math.round((qp / qt) * qr) ? "acc" : "bad")), 9, `${qp}/${qt} runs`);
  const fs = snum(ix, "qnx_features_shown"), fT = snum(ix, "qnx_features_total");
  if (fs !== null && fT) g.features = gCells(Array.from({ length: fT }, (_, i) => (i < fs ? "acc" : "dim")), 8, `${fs}/${fT} features`);
  // the operator inbox: the QNX lane's own decision records from the held HELP on (kind -> colour)
  const ln = await getQnxLane(man);
  if (ln) {
    const log = [...ln.log].sort((a, b) => a.seq - b.seq);
    const i0 = log.findIndex((r) => r.kind === "HELP");
    if (i0 >= 0) {
      const tone = (k: string) => (k === "HELP" ? "amber" : k === "TAKEOVER" ? "violet" : k === "MODE" ? "ice" : "dim");
      g.operator = gLane(log.slice(Math.max(0, i0 - 1), i0 + 8).map((r) => tone(r.kind)), "Decision records around the held HELP");
    }
  }
  return g;
}

/* ---------------- shared pieces ---------------- */
const vTone = (v: string | null) => (v ? ({ justified: "acc", too_late: "bad", unnecessary: "amber", ambiguous: "violet" } as Record<string, string>)[v.toLowerCase()] ?? "dim" : "dim");
const vWord = (v: string | null) => (v ? v.toLowerCase().replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()) : "No verdict");
const shortInc = (t: string) => t.replace(/^Seed /, "").replace(", ask ", " · ask ");
const groups = () => [...new Set(EXPERIMENTS.map((e) => e.group))];

let sideScroll = 0, lastMarkY: number | null = null;
const inspOpen = () => { try { return localStorage.getItem("ls-insp") !== "0"; } catch { return true; } };

function sideHTML(active: string | null, incId: string | null, feat: Featured[], thumbs: Record<string, string>): string {
  return `<nav class="pg-side" aria-label="Experiments" data-side>
    <span class="pg-mark" aria-hidden="true" data-mark></span>
    <a class="pg-home${active === null ? " on" : ""}" href="#/playground" ${active === null ? 'aria-current="page"' : ""}>Overview</a>
    ${groups().map((g) => `<p class="pg-gh">${esc(g)}</p>
      ${g === "Incidents" ? feat.map((f) => `<a class="pg-item pg-inc${active === "replay" && incId === f.item.id ? " on" : ""}" href="#/incident/${encodeURIComponent(f.item.id)}" ${active === "replay" && incId === f.item.id ? 'aria-current="page"' : ""}>
          ${thumbs[f.item.id] ? `<img src="${thumbs[f.item.id]}" alt="" width="36" height="24" loading="lazy">` : icon("replay")}
          <span>${esc(shortInc(incidentTitle(f.item)))}</span><i class="vd ${vTone(f.verdict)}" title="${esc(vWord(f.verdict))}"></i></a>`).join("") : ""}
      ${EXPERIMENTS.filter((e) => e.group === g && e.key !== "replay").map((e) => `<a class="pg-item${active === e.key ? " on" : ""}" href="#${e.route}" ${active === e.key ? 'aria-current="page"' : ""}>${icon(e.icon)}<span>${esc(e.title)}</span></a>`).join("")}`).join("")}
  </nav>`;
}

function inspectorHTML(e: Experiment, incId: string | null): string {
  const files = e.files.map((f) => f.replace("<id>", incId ?? "<id>"));
  return `<aside class="pg-insp" aria-label="Inspector" id="insp">
    <p class="insp-k">Reproduce</p>
    <div class="insp-cmd"><code>${esc(e.cmd)}</code><button type="button" data-copy="${esc(e.cmd)}" aria-label="Copy command">Copy</button></div>
    <p class="insp-k">Where it ran</p>
    <p class="insp-env">${e.env.map((x) => `<span class="env-dot ${x === "QNX" ? "ice" : "bone"}"></span>${x === "QNX" ? "QNX 8.0 target in QEMU" : "Host build, MuJoCo simulation"}`).join("<br>")}</p>
    ${e.env.includes("QNX") ? `<p class="insp-small">Event order and pass/fail only. QNX timing is never published.</p>` : ""}
    <p class="insp-k">Evidence</p>
    <ul class="insp-files">${files.map((f) => `<li><code>${esc(f)}</code></li>`).join("")}</ul>
  </aside>`;
}

function wire(main: HTMLElement) {
  main.querySelectorAll<HTMLButtonElement>("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy!); b.textContent = "Copied"; } catch { b.textContent = "Select it"; }
    setTimeout(() => (b.textContent = "Copy"), 1400);
  }));
  // sidebar: keep its scroll position, and slide the selection marker from the last item to this one
  const side = main.querySelector<HTMLElement>("[data-side]"), mark = main.querySelector<HTMLElement>("[data-mark]");
  if (side) { side.scrollTop = sideScroll; side.addEventListener("scroll", () => (sideScroll = side.scrollTop), { passive: true }); }
  const on = side?.querySelector<HTMLElement>(".on");
  if (side && mark && on) {
    const y = on.getBoundingClientRect().top - side.getBoundingClientRect().top + side.scrollTop, h = on.offsetHeight;
    mark.style.height = `${h}px`;
    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (lastMarkY === null || reduce) mark.style.transform = `translateY(${y}px)`;
    else {
      mark.style.transition = "none"; mark.style.transform = `translateY(${lastMarkY}px)`;
      requestAnimationFrame(() => requestAnimationFrame(() => { mark.style.transition = ""; mark.style.transform = `translateY(${y}px)`; }));
    }
    mark.classList.add("on");
    lastMarkY = y;
  }
}

/* ---------------- overview ---------------- */
async function overview(main: HTMLElement, man: Manifest | null) {
  setTitle("Playground");
  const ci = await getCi(man);
  const feat = featuredIncidents(man, ci);
  const [thumbs, gl] = await Promise.all([getThumbs(man), glyphs(man)]);
  const total = man?.incidents.length ?? 0;
  const shot = (f: Featured, big: boolean) => `<a class="shot${big ? " big" : ""}" href="#/incident/${encodeURIComponent(f.item.id)}">
      <span class="shot-img">${thumbs[f.item.id] ? `<img src="${thumbs[f.item.id]}" alt="Last frame of ${esc(incidentTitle(f.item))}: the solid arm is what happened, the translucent arm is the fork where nobody answered" width="1080" height="675" ${big ? 'fetchpriority="high"' : 'loading="lazy"'}>` : ""}</span>
      <span class="shot-cap"><i class="vd ${vTone(f.verdict)}"></i><b>${esc(vWord(f.verdict))}</b><span>${esc(incidentTitle(f.item))}</span></span></a>`;
  main.innerHTML = `<div class="pg pg-over">
    ${sideHTML(null, null, feat, thumbs)}
    <div class="pg-center pv">
      <header class="pv-head">
        <h1>Playground</h1>
        <p>Recorded incidents and the experiments behind every number on this site.</p>
      </header>
      <a class="pv-live" href="#/live">
        <span class="pv-live-dot" aria-hidden="true"></span>
        <span class="pv-t"><b>Run it live</b><span>Start <code>make live</code> and any seed runs on your machine: the C policy, the C safety gate, the forks and the verdict, computed while you watch. Seeds from the evaluation come back bit-identical to the evidence.</span></span>
        <svg class="pv-arr" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
      </a>
      ${feat.length ? `<section class="pv-sec" aria-labelledby="pv-inc">
        <div class="pv-h"><h2 id="pv-inc">Incidents</h2><a href="#/incidents">All ${total}</a></div>
        <div class="pv-feat">${feat.map((f, i) => shot(f, i === 0)).join("")}</div>
        <p class="pv-key"><span><i class="k-bone"></i>What happened</span><span><i class="k-ice"></i>If nobody had answered</span></p>
      </section>` : ""}
      ${groups().filter((g) => g !== "Incidents" && g !== "Live").map((g) => `<section class="pv-sec" aria-label="${esc(g)}">
        <div class="pv-h"><h2>${esc(g)}</h2></div>
        <ul class="pv-rows" role="list">${EXPERIMENTS.filter((e) => e.group === g).map((e) => `<li><a class="pv-row" href="#${e.route}">
          <span class="pv-gl">${gl[e.key] ?? icon(e.icon)}</span>
          <span class="pv-t"><b>${esc(e.title)}</b><span>${esc(e.blurb)}</span></span>
          <span class="pv-env">${e.env.map((x) => `<span class="env-dot ${x === "QNX" ? "ice" : "bone"}" title="${x}"></span>`).join("")}${e.env.join(" + ")}</span>
          <svg class="pv-arr" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 3.5 10.5 8 6 12.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>
        </a></li>`).join("")}</ul>
      </section>`).join("")}
    </div>
  </div>`;
  wire(main);
}

/* ---------------- one experiment ---------------- */
const NOTE_SEL = ".drawer, .src-line, .fine, .fine-note, .scrub-note, .replay-note, .authored, .gate-rule, .ci-scope, .rule-note, .beat-src";

export async function mountPlayground(main: HTMLElement, man: Manifest | null, exp: Experiment | null, params: string[], query: URLSearchParams): Promise<void | (() => void)> {
  if (!exp) return overview(main, man);
  const ci = await getCi(man);
  const feat = featuredIncidents(man, ci);
  const thumbs = await getThumbs(man);
  const incId = exp.key === "replay" ? (params[0] ?? feat[0]?.item.id ?? null) : null;
  const item = incId ? man?.incidents.find((i) => i.id === incId) : null;
  const title = item ? incidentTitle(item) : exp.title;
  const v = item ? verdictOf(item) : null;
  const open = inspOpen();
  main.innerHTML = `<div class="pg${open ? "" : " insp-closed"}" data-pg>
    ${sideHTML(exp.key, incId, feat, thumbs)}
    <div class="pg-center">
      <header class="ex-head">
        <p class="ex-crumb"><a href="#/playground">Playground</a><span>/</span>${esc(exp.group)}<span class="ex-env">${exp.env.map((x) => `<span class="env-dot ${x === "QNX" ? "ice" : "bone"}"></span>[${x}]`).join(" ")}</span></p>
        <div class="ex-row">
          <h1>${esc(title)}${item ? ` <span class="ex-v"><i class="vd ${vTone(v)}"></i>${esc(vWord(v))}</span>` : ""}</h1>
          <div class="ex-tools">
            ${item ? `<span class="ex-rec" title="Replayed from the committed evidence files">Recorded</span><a class="tool tool-live" href="#/live?seed=${esc(String(item.verdict?.seed ?? item.card?.sim?.seed ?? item.id.split("-")[1] ?? ""))}&run=1">Re-run live</a>` : ""}
            <button type="button" class="tool" data-notes aria-pressed="false" hidden>Notes <span data-notes-n></span></button>
            <button type="button" class="tool" data-insp-toggle aria-pressed="${open}" aria-controls="insp">Inspector</button>
          </div>
        </div>
        <p class="ex-q">${esc(exp.question)}</p>
      </header>
      <div class="pg-stage" data-stage-root data-notes-on="false"></div>
    </div>
    ${inspectorHTML(exp, incId)}
  </div>`;
  wire(main);
  const pg = main.querySelector<HTMLElement>("[data-pg]")!;
  main.querySelector<HTMLButtonElement>("[data-insp-toggle]")!.addEventListener("click", (e) => {
    const b = e.currentTarget as HTMLButtonElement, on = b.getAttribute("aria-pressed") !== "true";
    b.setAttribute("aria-pressed", String(on)); pg.classList.toggle("insp-closed", !on);
    try { localStorage.setItem("ls-insp", on ? "1" : "0"); } catch { /* private mode */ }
  });
  const stage = main.querySelector<HTMLElement>("[data-stage-root]")!;
  if (exp.key === "replay" && !incId) {
    stage.innerHTML = `<p class="muted">No incidents recorded yet. <code>make eval</code> writes them to <code>evidence/incidents/</code>.</p>`;
    return;
  }
  const page = (await exp.load()).default;
  const dispose = await page(stage, man, exp.key === "replay" ? [incId!] : params, query);
  setTitle(title);

  // focus: only this experiment's sections; the page's own header is replaced by ours
  stage.querySelectorAll<HTMLElement>(".page-head").forEach((h) => h.classList.add("pg-hidden"));
  if (exp.sections) {
    stage.querySelectorAll<HTMLElement>("section").forEach((s) => {
      const id = s.querySelector("h2[id]")?.id;
      if (id && s.parentElement === stage && !exp.sections!.includes(id)) s.classList.add("pg-hidden");
    });
    // anything between the sections (intro stats, rules) belongs to the whole page, not to this view
    [...stage.children].forEach((c) => {
      if (c.tagName === "SECTION" || c.classList.contains("page-head")) return;
      if (c.classList.contains("det-primary") && exp.sections!.includes("fa")) return;
      if (exp.key === "features" && c.querySelector("[data-qnx-shown]")) return;
      c.classList.add("pg-hidden");
    });
    // one section: its heading would repeat the page title
    if (exp.sections.length === 1) stage.querySelector<HTMLElement>(`#${exp.sections[0]}`)?.classList.add("pg-hidden");
  }
  // where it ran is said once, in the header; per-row [HOST]/[QNX] tags stay only where a view mixes the two
  if (exp.env.length === 1) stage.querySelectorAll<HTMLElement>(".envc, .env").forEach((t) => { if (!t.closest(".lane-row, th")) t.classList.add("pg-hidden"); });
  // notes: source lines, rule texts and any long paragraph go behind one toggle
  const notes = new Set<HTMLElement>(stage.querySelectorAll<HTMLElement>(NOTE_SEL));
  stage.querySelectorAll<HTMLElement>("p").forEach((p) => {
    if (p.closest(".pg-hidden, table, .scrub-side, .lane-row, .stage, .lv")) return;
    if (p.innerText.split(/\s+/).length > 30) notes.add(p);
  });
  const visible = [...notes].filter((n) => !n.closest(".pg-hidden"));
  visible.forEach((n) => n.classList.add("pg-note"));
  const nb = main.querySelector<HTMLButtonElement>("[data-notes]")!;
  if (visible.length) {
    nb.hidden = false;
    main.querySelector("[data-notes-n]")!.textContent = String(visible.length);
    nb.addEventListener("click", () => {
      const on = nb.getAttribute("aria-pressed") !== "true";
      nb.setAttribute("aria-pressed", String(on)); stage.dataset.notesOn = String(on);
    });
  }
  return dispose;
}
