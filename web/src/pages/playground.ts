// Playground: one three-pane workspace for every experiment.
//   left   experiment list (grouped; the featured incidents under Replay)
//   centre the live experiment (the existing page module, mounted into the stage)
//   right  inspector: the question it answers, how to read it, where it ran, its evidence files, the command to reproduce it
// Old routes (#/gate, #/qnx, #/incident/<id>, ...) open here with that experiment selected, so every link keeps working.
import { featuredIncidents, getCi, incidentTitle, type Manifest } from "../data";
import { esc, verdictChip } from "../ui/ui";

export type PageFn = (el: HTMLElement, man: Manifest | null, params: string[], query: URLSearchParams) => Promise<void | (() => void)>;

export interface Experiment {
  key: string; group: string; title: string; route: string; env: ("HOST" | "QNX")[];
  question: string; read: string; files: string[]; cmd: string;
  load: () => Promise<{ default: PageFn }>;
}

export const EXPERIMENTS: Experiment[] = [
  { key: "replay", group: "Replay", title: "Incident replay", route: "/playground", env: ["HOST"],
    question: "When the policy asked for help, was the ask worth it?",
    read: "One slider drives the 3D arm and six lanes. Bone is what happened; the ice ghost is the same moment replayed with nobody answering. Amber is the arm held.",
    files: ["evidence/incidents/<id>/events.json", "evidence/incidents/<id>/verdict.json", "evidence/incidents/<id>/real.f32", "evidence/incidents/<id>/ghost.f32"],
    cmd: "make demo-host", load: () => import("./incident") },
  { key: "incidents", group: "Replay", title: "All incidents", route: "/incidents", env: ["HOST"],
    question: "Which asks were justified, too late or unnecessary?",
    read: "Every recorded ask with its verdict from its own forks. Open one to replay it.",
    files: ["evidence/incidents/"], cmd: "make eval", load: () => import("./incidents") },
  { key: "gate", group: "Evaluation", title: "Release gate", route: "/gate", env: ["HOST"],
    question: "Does the next model fix the cards without breaking others?",
    read: "Each cell is one scenario card, v1 against v2. PASS means nothing regressed and no split got significantly worse; it does not mean v2 is better overall.",
    files: ["evidence/ci/v1_vs_v2.json", "evidence/summary.json"], cmd: "make ci", load: () => import("./ci") },
  { key: "detectors", group: "Evaluation", title: "Help detectors", route: "/detectors", env: ["HOST"],
    question: "Which way of deciding when to ask buys the most rescues per ask?",
    read: "Detectors compared at the same ask budget, with paired-bootstrap intervals, plus the recoverability gate and its pre-registered guard.",
    files: ["evidence/eval/helpiq.json", "evidence/recgate_summary.json", "evidence/frontier.json"], cmd: "make recgate", load: () => import("./detectors") },
  { key: "qnx", group: "QNX target", title: "Held reply", route: "/qnx", env: ["QNX"],
    question: "On QNX 8.0, does a request for help really hold the model?",
    read: "Kernel event order from the target in QEMU: the policy sends HELP and stays REPLY-blocked until the operator resolves it. Order only, never timing.",
    files: ["evidence/qnx/trace_order_*.json", "evidence/qnx/feature_evidence.json", "evidence/qnx/open_vs_secure.json"], cmd: "make qnx-run", load: () => import("./qnx") },
  { key: "faults", group: "QNX target", title: "Fault injection", route: "/faults", env: ["QNX", "HOST"],
    question: "When a process dies or the bus lies, does the arm end in the expected hold?",
    read: "Each row is a fault scenario, run many times; the cell shows how many runs ended in the expected mode and reason.",
    files: ["evidence/qnx/fault_matrix_qnx.json", "evidence/faults/"], cmd: "make qnx-lanes", load: () => import("./faults") },
  { key: "operator", group: "QNX target", title: "Operator console", route: "/operator", env: ["QNX"],
    question: "What does the operator see when a request for help is held?",
    read: "A held HELP from the target lane, replayed as the operator inbox shows it, decision by decision.",
    files: ["evidence/qnx/x86_64-tcg-lane2/"], cmd: "make qnx-run", load: () => import("./operator") },
  { key: "verify", group: "Verify", title: "Re-run the checks", route: "/verify", env: ["HOST", "QNX"],
    question: "Can I trust these numbers?",
    read: "Runs the repository's verifier in your browser (Pyodide) against the staged evidence and its SHA-256 sums.",
    files: ["evidence/SHA256SUMS", "tools/verify.py"], cmd: "make verify", load: () => import("./verify") },
];

/** Which experiment an old-style path opens. */
export function experimentFor(path: string): { exp: Experiment; params: string[] } | null {
  const p = path.replace(/\/+$/, "") || "/";
  let m: RegExpMatchArray | null;
  if (p === "/playground") return { exp: EXPERIMENTS[0], params: [] };
  if ((m = p.match(/^\/(?:incident|playground\/replay)\/([^/]+)$/))) return { exp: EXPERIMENTS[0], params: [decodeURIComponent(m[1])] };
  if (p === "/ci") return { exp: EXPERIMENTS.find((e) => e.key === "gate")!, params: [] };
  const e = EXPERIMENTS.find((x) => x.route === p || `/playground/${x.key}` === p);
  return e ? { exp: e, params: [] } : null;
}

function inspectorHTML(e: Experiment, incidentId: string | null): string {
  const files = e.files.map((f) => f.replace("<id>", incidentId ?? "<id>"));
  return `<p class="insp-k">QUESTION</p><p class="insp-q">${esc(e.question)}</p>
    <p class="insp-k">HOW TO READ IT</p><p>${esc(e.read)}</p>
    <p class="insp-k">WHERE IT RAN</p><p class="insp-env">${e.env.map((x) => `<span class="pill${x === "QNX" ? " ice" : ""}">${x}</span>`).join("")}</p>
    <p class="insp-small">${e.env.includes("QNX") ? "[QNX] is QNX 8.0 x86_64 in QEMU. We publish event order and pass/fail, never QNX timing. " : ""}${e.env.includes("HOST") ? "[HOST] is the host build driving a MuJoCo simulation." : ""}</p>
    <p class="insp-k">EVIDENCE</p><ul class="insp-files">${files.map((f) => `<li><code>${esc(f)}</code></li>`).join("")}</ul>
    <p class="insp-k">REPRODUCE</p><div class="insp-cmd"><code>$ ${esc(e.cmd)}</code><button type="button" data-copy="${esc(e.cmd)}" aria-label="Copy command">COPY</button></div>`;
}

export interface PlaygroundHandle { dispose(): void }

/** Render the shell (once) and mount `exp` into its stage. */
export async function mountPlayground(main: HTMLElement, man: Manifest | null, exp: Experiment, params: string[], query: URLSearchParams): Promise<void | (() => void)> {
  const ci = await getCi(man);
  const feat = featuredIncidents(man, ci);
  let id = exp.key === "replay" ? (params[0] ?? feat[0]?.item.id ?? man?.incidents[0]?.id ?? null) : null;
  const groups = [...new Set(EXPERIMENTS.map((e) => e.group))];
  const link = (e: Experiment) => (e.key === "replay" ? "#/playground" : `#${e.route}`);
  main.innerHTML = `<div class="pg">
    <nav class="pg-side" aria-label="Experiments">
      <p class="pg-title">PLAYGROUND</p>
      ${groups.map((g) => `<div class="pg-group"><p class="pg-gh">${esc(g)}</p>
        ${EXPERIMENTS.filter((e) => e.group === g).map((e) => `<a href="${link(e)}" class="pg-item" ${e === exp ? 'aria-current="page"' : ""}>
          <span>${esc(e.title)}</span><em>${e.env.map((x) => x[0]).join("·")}</em></a>
          ${e.key === "replay" && feat.length ? `<div class="pg-sub">${feat.map((f) => `<a href="#/incident/${encodeURIComponent(f.item.id)}" ${exp.key === "replay" && id === f.item.id ? 'aria-current="true"' : ""}>${verdictChip(f.verdict)}<span>${esc(incidentTitle(f.item))}</span></a>`).join("")}</div>` : ""}`).join("")}
      </div>`).join("")}
    </nav>
    <div class="pg-center">
      <div class="pg-bar"><p><a href="#/playground">Playground</a> <span>/</span> ${esc(exp.title)}</p><span class="pg-env">${exp.env.map((x) => `<span class="pill${x === "QNX" ? " ice" : ""}">${x}</span>`).join("")}</span></div>
      <div class="pg-stage" data-stage-root></div>
    </div>
    <aside class="pg-insp" aria-label="Inspector"><p class="pg-title">INSPECTOR</p><div data-insp>${inspectorHTML(exp, id)}</div></aside>
  </div>`;
  main.querySelectorAll<HTMLButtonElement>("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy!); b.textContent = "COPIED"; } catch { b.textContent = "SELECT IT"; }
    setTimeout(() => (b.textContent = "COPY"), 1500);
  }));
  const stage = main.querySelector<HTMLElement>("[data-stage-root]")!;
  if (exp.key === "replay" && !id) {
    stage.innerHTML = `<div class="page-head"><h1>No incidents recorded yet</h1><p>Run <code>make eval</code> to write incidents to <code>evidence/incidents/</code>.</p></div>`;
    return;
  }
  const page = (await exp.load()).default;
  return page(stage, man, exp.key === "replay" ? [id!] : params, query);
}
