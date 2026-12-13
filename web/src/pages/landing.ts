// Landing page. Product-page structure: hero (live terminal + FIG. 1 arm), a two-tone statement, the four-step loop
// with live mini-figures, the problem (two blind spots), the answer (four cards), FIG. 2 the playground, the numbers,
// and a closing call to action. Every number is read from a staged evidence file and carries data-src naming it.
import {
  featuredIncidents, getBodies, getCi, getQnxTrace, liveBase, getSummaryIndex, getThumbs, incidentTitle, snum, ssrc, sv, type CiDoc, type Featured, type Manifest, type QnxTrace, type SummaryIndex,
} from "../data";
import { human, modeAt, type IncidentModel } from "../incident/model";
import { mountHeroArm, type HeroArm } from "../ui/heroArm";
import { mountHeroLive, type HeroLiveHandle } from "../ui/heroLive";
import { esc, setTitle } from "../ui/ui";
import { EXPERIMENTS } from "./playground";

const src = (ix: SummaryIndex, id: string) => `data-src="${esc(ssrc(ix, id))}"`;

/* ---------- hero terminal: three tabs, each a real command and its real output ---------- */
interface Line { t: number | null; html: string }

function hostLines(m: IncidentModel): Line[] {
  const L: Line[] = [];
  const pad = (n: number | null) => (n === null ? "".padEnd(5) : String(n).padEnd(5));
  for (const s of m.modes) {
    if (s.mode === "BOOT") continue;
    const tag = s.mode === "HELP" ? "amber" : s.mode === "HUMAN" ? "violet" : s.mode === "POLICY" ? "dim" : "dim";
    let what = s.mode === "POLICY" ? "policy drives the arm" : s.mode === "HELP" ? "asks for help · arm held" : s.mode === "HUMAN" ? "operator has the arm" : "arm holds position";
    if (s.mode === "HELP" && s.from === m.askTick && m.askScore !== null) what = "asks for help · arm held";
    L.push({ t: s.from, html: `<span class="d">tick ${pad(s.from)}</span><span class="${tag}">${esc(s.mode.padEnd(7))}</span>${esc(what)}` });
  }
  if (m.ghostStart !== null) L.push({ t: m.ghostStart, html: `<span class="d">tick ${pad(m.ghostStart)}</span><span class="ice">FORK   </span>ghost: nobody answers` });
  L.sort((a, b) => (a.t ?? 0) - (b.t ?? 0));
  const forks = [m.fork.alone ? `alone ${m.fork.alone.k}/${m.fork.alone.K}` : "", m.fork.help ? `with help ${m.fork.help.k}/${m.fork.help.K}` : ""].filter(Boolean).join(" · ");
  if (m.verdict) L.push({ t: m.t1, html: `<span class="d">${"".padEnd(10)}</span><span class="acc">VERDICT</span>${esc(human(m.verdict).toUpperCase())}${forks ? ` <span class="d">· ${esc(forks)}</span>` : ""}` });
  if (m.cardId) L.push({ t: m.t1, html: `<span class="d">${"".padEnd(10)}</span><span class="acc">CARD   </span>saved as a gate test <span class="d">${esc(m.cardId.replace(/^sha256:/, "").slice(0, 12))}</span>` });
  return L;
}

function qnxLines(tr: QnxTrace): Line[] {
  const names: Record<string, string> = {
    "ls:help_send": "sends HELP to the core", REPLY: "REPLY-blocked: no answer",
    "ls:takeover_take": "takes the arm", "ls:takeover_resolve": "resolves the ask", "ls:help_replied": "core replies: policy runs",
  };
  return tr.events.filter((e) => names[e.event]).map((e) => ({ t: null,
    html: `<span class="d">#${esc(e.i)}</span> <span class="${e.event === "REPLY" ? "amber" : e.event.includes("takeover") ? "violet" : "ice"}">${esc(e.actor.padEnd(10))}</span>${esc(names[e.event])}` }));
}

function gateLines(ci: CiDoc, ix: SummaryIndex): Line[] {
  const by = (v: string) => ci.rows.filter((r) => r.verdict === v).length;
  const out: Line[] = [
    { t: null, html: `<span class="d">cards  </span>${ci.rows.length} scenario cards, v1 vs v2` },
    { t: null, html: `<span class="d">fixed  </span><span class="acc">${by("fixed")}</span>` },
    { t: null, html: `<span class="d">regress</span><span class="${by("regressed") ? "bad" : "acc"}"> ${by("regressed")}</span>` },
    { t: null, html: `<span class="d">still  </span>${by("still_failing")} failing, kept as tests` },
  ];
  const kb = sv(ix, "known_bad_gate");
  if (kb) out.push({ t: null, html: `<span class="d">control</span>a deliberately broken model gets <span class="bad">${esc(kb)}</span>` });
  return out;
}

const TABS = [
  { k: "host", label: "HOST", cmd: "make demo-host" },
  { k: "qnx", label: "QNX", cmd: "make qnx-run" },
  { k: "gate", label: "GATE", cmd: "make ci" },
] as const;

function terminalHTML(): string {
  return `<div class="term" data-term>
    <div class="term-tabs" role="tablist" aria-label="Command line examples">
      ${TABS.map((t, i) => `<button type="button" role="tab" aria-selected="${i === 0}" data-ttab="${t.k}">${t.label}</button>`).join("")}
      <span class="term-dots" aria-hidden="true"><i></i></span>
    </div>
    <div class="term-req"><code><span class="acc">$</span> <span data-tcmd>${TABS[0].cmd}</span></code><span class="term-status" data-tstatus>RUNNING</span></div>
    <p class="term-label">OUTPUT</p>
    <pre class="term-out" data-tout aria-live="off"></pre>
  </div>`;
}

/* ---------- static sections ---------- */
function stepTiles(ix: SummaryIndex, tr: QnxTrace | null, ci: CiDoc | null): string {
  const ship = snum(ix, "firstask_net_rescue_per_ask_deadline_or_risk"), clock = snum(ix, "firstask_net_rescue_per_ask_clock"), rnd = snum(ix, "firstask_net_rescue_per_ask_random");
  const bars = [["shipped", ship, "acc"], ["clock", clock, "dim"], ["random", rnd, "dim"]].filter((b) => b[1] !== null) as [string, number, string][];
  const mx = Math.max(0.01, ...bars.map((b) => b[1]));
  const askFig = bars.length ? `<div class="mf mf-bars" ${src(ix, "firstask_net_rescue_per_ask_deadline_or_risk")}>
      <p class="mf-cap">NET RESCUES PER ASK</p>
      ${bars.map(([l, v, c]) => `<div class="mf-bar"><span>${l}</span><i class="${c}" style="--w:${(v / mx) * 100}%"></i><b class="mono">${v.toFixed(2)}</b></div>`).join("")}
    </div>` : "";
  // rows appear only for the kernel events the committed QNX trace actually contains (its anchors)
  const an = tr?.anchors ?? {};
  const holdRows = [
    ["policy_reply_blocked", "policy", "REPLY-BLOCKED", "amber", false],
    ["help_send", "rt_core", "HELP · arm held", "", true],
    ["takeover_take", "operator", "takes over", "violet", false],
  ].filter(([k]) => an[k as string] !== undefined) as [string, string, string, string, boolean][];
  const holdFig = holdRows.length ? `<div class="mf mf-lane" data-src="evidence/${esc(tr!.file)}">
      ${holdRows.map(([k, who, what, tone, on]) => `<div class="mf-row${on ? " on" : ""}" title="trace event #${an[k]}"><span>${who}</span><em class="${tone}">${what}</em></div>`).join("")}
    </div>` : "";
  const vm = [["verdict_justified", "justified", "acc"], ["verdict_too_late", "too late", "bad"], ["verdict_unnecessary", "unnecessary", "amber"], ["verdict_ambiguous", "ambiguous", "violet"]]
    .map(([id, l, c]) => ({ l, c, n: snum(ix, id) })).filter((x) => x.n !== null) as { l: string; c: string; n: number }[];
  const forkFig = vm.length ? `<div class="mf mf-mix" ${src(ix, "verdict_justified")}>
      <p class="mf-cap">${vm.reduce((a, b) => a + b.n, 0)} ASKS, JUDGED BY THEIR FORKS</p>
      <div class="mix">${vm.map((x) => `<i class="${x.c}" style="flex:${x.n}"></i>`).join("")}</div>
      <div class="mix-key">${vm.map((x) => `<span><i class="${x.c}"></i>${x.n} ${x.l}</span>`).join("")}</div>
    </div>` : "";
  const cells = ci ? ci.rows.slice(0, 40).map((r) => `<i class="c-${esc(r.verdict)}"></i>`).join("") : "";
  const testFig = ci ? `<div class="mf mf-grid" ${src(ix, "release_gate")}>
      <div class="cells">${cells}</div>
      <p class="mf-cap">GATE <b class="acc">${esc(ci.gate.verdict ?? "?")}</b> · ${esc(sv(ix, "heldout_fixed") ?? "?")}/${esc(sv(ix, "heldout_cards") ?? "?")} held-out fixed</p>
    </div>` : "";
  const tile = (title: string, fig: string, rows: [string, string][]) => `<article class="tile">
      <h3 class="tile-h">${title} <span aria-hidden="true">▸</span></h3>
      <div class="tile-fig">${fig}</div>
      <ul>${rows.map(([b, r]) => `<li><b>${b}</b> ${r}</li>`).join("")}</ul>
    </article>`;
  return `<section class="steps" aria-labelledby="steps-h">
    <h2 id="steps-h" class="sr-only">The loop</h2>
    ${tile("ASK", askFig, [["Learned risk score", "or a deadline"], ["Pre-registered", "selection rule"], ["Budgeted", "ask rate"]])}
    ${tile("HOLD", holdFig, [["Held reply", "on QNX 8.0"], ["Safety core", "owns the bus"], ["Operator", "takes over"]])}
    ${tile("FORK", forkFig, [["Ghost replay", "with nobody answering"], ["Bit-exact", "deterministic forks"], ["Verdict", "per ask"]])}
    ${tile("TEST", testFig, [["Scenario card", "per incident"], ["v1 vs v2", "on every card"], ["Release gate", "blocks regressions"]])}
  </section>`;
}

const ASCII_GATE = `   +-----------------+
   |  command  -->   |
   |   [ ALLOW ]     |
   |   [ DENY  ]     |
   +--------+--------+
            |
            v   ...and then?`;
const ASCII_BENCH = `   +-----+-----+-----+
   | 0.8 | 0.7 | 0.9 |
   +-----+-----+-----+
   | avg success     |
   +-----------------+
     the rare moment
     is a rounding error`;

function problemHTML(): string {
  return `<section class="problem" aria-labelledby="prob-h">
    <h2 id="prob-h" class="two-tone">Robot AI is checked in two places today. <span>Both miss the moment it asks for help.</span></h2>
    <div class="prob-cols">
      <div class="prob">
        <h3>Runtime safety gates<span>They judge what the AI does</span></h3>
        <pre class="ascii" aria-hidden="true">${ASCII_GATE}</pre>
        <ul><li><b>Allow or deny</b> each command, one at a time</li><li><b>Never ask</b> whether the AI should have asked</li><li><b>No record</b> of what would have happened</li><li><b>Same mistake</b> ships in the next model</li></ul>
      </div>
      <div class="prob">
        <h3>Offline benchmarks<span>They judge the model on average</span></h3>
        <pre class="ascii" aria-hidden="true">${ASCII_BENCH}</pre>
        <ul><li><b>Average scores</b> hide the rare, risky moments</li><li><b>Fixed test sets</b> never see a deployment</li><li><b>No link</b> from an incident to a regression test</li><li><b>No verdict</b> on any single request for help</li></ul>
      </div>
    </div>
  </section>`;
}

function answerHTML(ix: SummaryIndex, man: Manifest | null): string {
  const withFork = man?.incidents.find((i) => typeof i.verdict?.fork?.K === "number");
  const K = withFork?.verdict?.fork?.K as number | undefined;
  const fid = sv(ix, "replay_fidelity"), feats = sv(ix, "qnx_features_shown"), featT = sv(ix, "qnx_features_total");
  const kb = sv(ix, "known_bad_gate"), io = sv(ix, "qnx_host_io_agreement");
  return `<section class="answer" aria-labelledby="ans-h">
    <h2 id="ans-h" class="two-tone">Lockstep closes the loop. <span>Ask, hold, fork, test, on every request for help.</span></h2>
    <div class="cards4">
      <article class="card4" data-qnx-section>
        <h3>Held by the kernel</h3>
        <p>On QNX 8.0 a request for help is a message the safety core does not answer. The model's thread stays blocked until an operator resolves it.</p>
        <div class="c4-fig"><div class="pill-row"><span class="pill">RT_CORE</span><span class="pill amber">REPLY-BLOCKED</span></div>
        ${feats && featT ? `<p class="c4-num" ${src(ix, "qnx_features_shown")}><b>${esc(feats)}/${esc(featT)}</b> QNX features shown in target logs</p>` : ""}</div>
      </article>
      <article class="card4">
        <h3>Counterfactual forks</h3>
        <p>From a snapshot at the ask, the simulation replays with nobody answering, and with help. Same seed, same bytes.</p>
        <div class="c4-fig">${K ? `<pre class="c4-code" data-src="evidence/incidents/${esc(withFork!.id)}/verdict.json">fork(snapshot@ask, K=${K})
  alone  -> ghost.f32
  helped -> real.f32</pre>` : ""}
        ${fid ? `<p class="c4-num" ${src(ix, "replay_fidelity")}><b>${esc(fid)}</b> replays bit-exact</p>` : ""}</div>
      </article>
      <article class="card4">
        <h3>A gate with a control</h3>
        <p>Every incident becomes a scenario card. The next model must pass them, judged by a pre-registered rule against a data-matched control.</p>
        <div class="c4-fig">${kb ? `<p class="c4-num" ${src(ix, "known_bad_gate")}>A deliberately broken model gets <b class="bad">${esc(kb)}</b></p>` : ""}</div>
      </article>
      <article class="card4">
        <h3>Check every number</h3>
        <p>Each figure on this site names its evidence file and where it ran: [HOST] simulation or [QNX] target in QEMU. Re-run the checks in your browser.</p>
        <div class="c4-fig">${io ? `<p class="c4-num" ${src(ix, "qnx_host_io_agreement")}><b>${esc(io)}</b> policy messages identical on QNX and host</p>` : ""}<a class="btn-o" href="#/verify">VERIFY IN BROWSER</a></div>
      </article>
    </div>
  </section>`;
}

function playgroundFig(f: Featured | undefined, thumbs: Record<string, string>): string {
  const groups = [...new Set(EXPERIMENTS.map((e) => e.group))];
  const rp = EXPERIMENTS.find((e) => e.key === "replay")!;
  // the lanes are this incident's own ticks (verdict.json), on one axis
  const v = f?.item.verdict ?? {};
  const n = (x: unknown) => (typeof x === "number" ? x : null);
  const ask = n(v.ask_tick), gs = n(v.ghost_start_tick), ge = n(v.ghost_outcome?.end_tick), ep = n(v.episode_outcome?.ticks);
  const T = Math.max(1, ep ?? 0, ge ?? 0);
  const P = (t: number) => (t / T) * 100;
  const lanes: [string, number, number, string][] = [];
  if (ep !== null) lanes.push(["What happened", 0, P(ep), "dim"]);
  if (ask !== null) lanes.push(["Ask", P(ask), 1.2, "amber"]);
  if (gs !== null && ge !== null) lanes.push(["Ghost", P(gs), P(ge) - P(gs), "ice"]);
  if (ge !== null) lanes.push(["Verdict", P(ge) - 2, 2, "acc"]);
  return `<section class="fig2" aria-labelledby="fig2-h">
    <h2 id="fig2-h" class="two-tone">Every experiment, <span>one playground.</span></h2>
    <p class="fig-label"><span>FIG. 2</span> LOCKSTEP PLAYGROUND</p>
    <a class="window" href="#/playground" aria-label="Open the playground">
      <div class="win-bar" aria-hidden="true"><i></i><i></i><i></i><span></span></div>
      <div class="win-body">
        <div class="win-side">${groups.map((g) => `<p>${esc(g)}</p>${EXPERIMENTS.filter((e) => e.group === g).map((e) => `<span class="${e.key === "replay" ? "on" : ""}">${esc(e.title)}</span>`).join("")}`).join("")}</div>
        <div class="win-main">
          <p class="win-h">${f ? esc(incidentTitle(f.item)) : "Incident replay"}</p>
          ${f && thumbs[f.item.id] ? `<img class="win-img" src="${thumbs[f.item.id]}" alt="" loading="lazy" width="1080" height="675">` : ""}
          ${lanes.length ? `<div class="win-lanes" ${f ? `data-src="evidence/incidents/${esc(f.item.id)}/verdict.json"` : ""}>${lanes.map(([l, a, w, tone]) => `<div><span>${l}</span><i style="--a:${a.toFixed(1)}%;--b:${Math.max(0.8, w).toFixed(1)}%" class="${tone}"></i></div>`).join("")}</div>` : ""}
        </div>
        <div class="win-insp"><p>INSPECTOR</p><span></span><span></span><span class="s"></span><p>REPRODUCE</p><code>make ${esc(rp.cmd.replace(/^make /, ""))}</code></div>
      </div>
    </a>
  </section>`;
}

function numbersHTML(ix: SummaryIndex): string {
  const items: string[] = [];
  const add = (id: string, val: string | null, label: string) => { if (val) items.push(`<div ${src(ix, id)}><b>${esc(val)}</b><span>${label}</span></div>`); };
  const tot = ["verdict_justified", "verdict_too_late", "verdict_unnecessary", "verdict_ambiguous"].map((k) => snum(ix, k) ?? 0).reduce((a, b) => a + b, 0);
  add("verdict_justified", tot ? String(tot) : null, "asks judged by their own forks [HOST]");
  add("replay_fidelity", sv(ix, "replay_fidelity"), "replays bit-exact [HOST]");
  const fp = sv(ix, "qnx_fault_matrix_pass"), ft = sv(ix, "qnx_fault_matrix_total");
  add("qnx_fault_matrix_pass", fp && ft ? `${fp}/${ft}` : null, "fault runs ended in the expected hold [QNX]");
  add("unsafe_bus_writes", sv(ix, "unsafe_bus_writes"), `unsafe bus writes over ${esc(sv(ix, "hostile_ticks") ?? "?")} hostile ticks [HOST]`);
  return items.length ? `<section class="numbers" aria-label="Headline numbers">${items.join("")}</section>` : "";
}

function ctaHTML(): string {
  const bars = Array.from({ length: 5 }, (_, r) => `<div>${Array.from({ length: 18 }, (_, c) => `<i class="${(r === 3 && c >= 3 && c <= 5) || (r === 4 && c >= 5 && c <= 8) ? "amber" : ""}"></i>`).join("")}</div>`).join("");
  return `<section class="cta" aria-labelledby="cta-h">
    <div><h2 id="cta-h" class="two-tone">Run it yourself. <span>No QNX licence needed for the host lane.</span></h2>
      <pre class="cta-cmd"><span class="acc">$</span> make setup test demo-host verify</pre>
      <div class="cta-btns"><a class="btn-f" href="#/playground">OPEN PLAYGROUND</a><a class="btn-o" href="#/verify">VERIFY THE NUMBERS</a></div></div>
    <div class="bars" aria-hidden="true">${bars}</div>
  </section>`;
}

/* ---------- page ---------- */
export default async function landing(el: HTMLElement, man: Manifest | null) {
  setTitle("");
  el.innerHTML = `
  <section class="hero2" aria-labelledby="hero-h">
    <div class="hero-grid" aria-hidden="true"></div>
    ${terminalHTML()}
    <svg class="hero-wire" viewBox="0 0 1000 300" preserveAspectRatio="none" aria-hidden="true"><polyline points="0,40 330,40 470,260 1000,260" /></svg>
    <div class="hero-arm" data-arm>
      <p class="fig-label fig1"><span>FIG. 1</span> <span class="fig-what" data-fig>SO-101 ARM</span></p>
      <p class="arm-hud" data-hud></p>
      <p class="arm-legend"><span><i class="bone"></i>what happened</span><span><i class="ice"></i>if nobody answered</span><span><i class="amber"></i>arm held</span></p>
    </div>
    <div class="hero-copy">
      <p class="eyebrow">ASK. FORK. TEST.</p>
      <h1 id="hero-h">Every robot ask for help becomes a test</h1>
      <p class="hero-sub">When a learned controller asks for help, Lockstep holds the arm, forks the simulation to see what would have happened if nobody answered, and turns the moment into a regression test for the next model.</p>
      <div class="hero-btns"><a class="btn-f" href="#/playground">OPEN PLAYGROUND</a><a class="btn-o" href="#/live">RUN IT LIVE</a></div>
    </div>
    <div class="built">
      <p>BUILT WITH</p>
      <ul><li>QNX<small>8.0</small></li><li>MuJoCo</li><li>SO-101</li><li>three.js</li><li>Landlock<small>+ seccomp</small></li><li>PyTorch</li></ul>
    </div>
  </section>
  <div class="land" data-rest></div>`;

  const [ix, ci, tr, thumbs] = await Promise.all([getSummaryIndex(man), getCi(man), getQnxTrace(man), getThumbs(man)]);
  const feat0 = featuredIncidents(man, ci)[0];
  el.querySelector("[data-rest]")!.innerHTML = `
    <section class="statement" id="how"><p class="two-tone big"><b>One loop from deployment to the next release.</b> <span>A learned controller asks for help. The safety core holds the arm. A fork of the simulation shows what would have happened if nobody answered.</span> <b>The moment becomes a test.</b></p></section>
    ${stepTiles(ix, tr, ci)}
    ${problemHTML()}
    ${answerHTML(ix, man)}
    ${playgroundFig(feat0, thumbs)}
    ${numbersHTML(ix)}
    ${ctaHTML()}`;

  // in-page jump (the router owns the hash, so "#how" would be read as a route)
  el.querySelector<HTMLAnchorElement>("[data-scroll-to]")?.addEventListener("click", (e) => {
    e.preventDefault();
    document.getElementById(el.querySelector<HTMLAnchorElement>("[data-scroll-to]")!.dataset.scrollTo!)
      ?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  });

  // ---- terminal ----
  const out = el.querySelector<HTMLElement>("[data-tout]")!, cmd = el.querySelector<HTMLElement>("[data-tcmd]")!, status = el.querySelector<HTMLElement>("[data-tstatus]")!;
  let tab: string = "host", host: Line[] = [], lastN = -1, hostStatus = "RUNNING";
  const render = (lines: Line[], n = lines.length) => { out.innerHTML = lines.slice(0, n).map((l) => l.html).join("\n") || '<span class="d">waiting for the first tick…</span>'; };
  const setTab = (k: string) => {
    tab = k; lastN = -1;
    el.querySelectorAll<HTMLButtonElement>("[data-ttab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.ttab === k)));
    cmd.textContent = TABS.find((t) => t.k === k)!.cmd;
    if (k === "qnx") { render(tr ? qnxLines(tr) : [{ t: null, html: '<span class="d">no QNX trace in this build</span>' }]); status.textContent = tr ? "REPLY-BLOCKED" : "N/A"; status.dataset.tone = "amber"; }
    else if (k === "gate") { render(ci ? gateLines(ci, ix) : [{ t: null, html: '<span class="d">no gate run in this build</span>' }]); status.textContent = ci?.gate.verdict ?? "N/A"; status.dataset.tone = "acc"; }
    else { status.textContent = hostStatus; status.dataset.tone = hostStatus === "HELP" ? "amber" : "acc"; if (host.length) render(host, lastN < 0 ? host.length : lastN); }
  };
  el.querySelectorAll<HTMLButtonElement>("[data-ttab]").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.ttab!)));

  // ---- FIG. 1 arm: live when a live server is known, otherwise a recorded incident, labelled as such ----
  const armHost = el.querySelector<HTMLElement>("[data-arm]")!, hud = el.querySelector<HTMLElement>("[data-hud]")!;
  const fig = el.querySelector<HTMLElement>("[data-fig]")!;
  let arm: HeroArm | null = null, liveArm: HeroLiveHandle | null = null;
  const lb = liveBase(), bodies = await getBodies(man);
  if (lb && bodies) {
    const lines: Line[] = [];
    host = lines;   // the HOST tab shows the live stream
    const pad = (n: number | null) => (n === null ? "".padEnd(10) : `tick ${String(n).padEnd(5)}`);
    const tone: Record<string, string> = { HELP: "amber", HUMAN: "violet", ASK: "amber", MATCH: "acc", DIFFERS: "bad", DONE: "acc" };
    liveArm = await mountHeroLive(armHost, lb, bodies.names, {
      seed: (sd) => { fig.textContent = `SO-101 ARM · LIVE RUN · SEED ${sd}`; cmd.textContent = `make live  # seed ${sd}`; },
      line: (l) => { lines.push({ t: l.t, html: `<span class="d">${pad(l.t)}</span><span class="${tone[l.kind] ?? "dim"}">${esc(l.kind.padEnd(7))}</span>${l.html}` }); if (tab === "host") render(lines); },
      tick: (t, md) => { if (md) { hostStatus = md; hud.innerHTML = `<span>SAFETY CORE</span> <b data-mode="${esc(md)}">${esc(md)}</b> <span class="mono">tick ${t}</span>`; if (tab === "host") { status.textContent = md; status.dataset.tone = md === "HELP" ? "amber" : md === "HUMAN" ? "violet" : "acc"; } } },
      status: (text, t = "acc") => { hostStatus = text; if (tab === "host") { status.textContent = text; status.dataset.tone = t; } },
    }).catch((e) => { console.warn(e); return null; });
  }
  const feat = featuredIncidents(man, ci);
  const id = feat[0]?.item.id ?? man?.incidents[0]?.id;
  if (!liveArm && man && id) {
    fig.textContent = "SO-101 ARM · RECORDED INCIDENT, REPLAYED";
    arm = await mountHeroArm(armHost, man, id, (t, m) => {
      if (!host.length) host = hostLines(m);
      const md = modeAt(m, t) ?? "END";
      hostStatus = md === "END" ? (m.verdict ? human(m.verdict).toUpperCase() : "DONE") : md;
      hud.innerHTML = `<span>SAFETY CORE</span> <b data-mode="${esc(md)}">${esc(md)}</b> <span class="mono">tick ${t}</span>`;
      if (tab !== "host") return;
      const n = host.filter((l) => l.t === null || l.t <= t).length;
      if (n !== lastN) { lastN = n; render(host, n); }
      status.textContent = hostStatus; status.dataset.tone = md === "HELP" ? "amber" : md === "HUMAN" ? "violet" : "acc";
    }).catch((e) => { console.warn(e); return null; });
  }
  if (!arm && !liveArm) { armHost.classList.add("no-arm"); render([{ t: null, html: '<span class="d">no incident recording in this build</span>' }]); }
  return () => { arm?.dispose(); liveArm?.dispose(); };
}
