// Story page: the judge path. §1 Incident Scrubber, §2 five beats, §3 proof ledger, §4 QNX companion,
// §5 gate matrix, §6 incidents gallery, §7 verify. Every number comes from a staged evidence file and carries
// a data-src attribute naming it; interpretive words are derived from the numbers (see derive* below).
import {
  featuredIncidents, getCi, getFrontier, getHelpIq, getRecgateSummary, getQnxTrace, getSummaryIndex, incidentTitle, sci, snum, sraw, ssrc, sv,
  verdictOf, type CiDoc, type Featured, type HelpIq, type IncidentItem, type Manifest, type QnxTrace, type SummaryIndex,
} from "../data";
import { frontierChart, recgateList } from "../ui/frontier";
import { gateMatrix, highlightCard } from "../ui/gate";
import { incidentGallery } from "../ui/incidentCard";
import { qnxLaneKey, qnxOrderLane } from "../ui/qnxlane";
import { mountScrubber, type ScrubberHandle } from "../ui/scrubber";
import { beatIcon, chip, emptyState, envChip, esc, setTitle, verdictChip, type BeatIcon } from "../ui/ui";

/** Back-compat export used by other pages. */
export function incidentRows(items: IncidentItem[]): string {
  return `<ol class="inc-list" role="list">${items.map((i) => `
    <li><a href="#/incident/${encodeURIComponent(i.id)}">
      <span class="inc-name">${esc(incidentTitle(i))}</span>
      <span class="inc-meta mono">${esc(i.id)}</span>
      ${verdictChip(verdictOf(i))}
    </a></li>`).join("")}</ol>`;
}

const src = (file: string) => `data-src="${esc(file)}"`;
const fileOf = (ix: SummaryIndex, id: string) => ssrc(ix, id);

/** "ties", "beats" or "loses to", from whether a difference CI contains 0. */
function compare(ci: [number, number] | null, what: string): string | null {
  if (!ci) return null;
  if (ci[0] > 0) return `beats ${what}`;
  if (ci[1] < 0) return `loses to ${what}`;
  return `ties ${what}`;
}
const ciText = (c: [number, number] | null) => (c ? `[${c.map((x) => x.toFixed(3).replace(/0+$/, "").replace(/\.$/, "")).join(", ")}]` : "");

// ---------------- §1 hero ----------------
const PIN_MQ = "(min-width: 1101px) and (min-height: 760px) and (pointer: fine) and (prefers-reduced-motion: no-preference)";

const HERO_TOP = `<div class="hero-top">
      <h1 class="forkhead" id="hero-h" aria-label="Ask. Fork. Test."><span class="sr-only">Ask. Fork. Test.</span><span class="fh-art" aria-hidden="true">
        <span class="fh-solid"><span>Ask.</span><span>Fork.</span><span>Test.</span></span>
        <span class="fh-ghost"><span>Ask.</span><span>Fork.</span><span>Test.</span></span>
      </span></h1>
      <p class="pitch">When a learned robot controller asks for help, Lockstep holds the arm, lets an operator take over, and forks the simulation to see what would have happened if nobody answered. Then the moment becomes a test the next model has to pass.</p>
      <p class="pitch-qnx">On QNX 8.0 the request is a message the safety core does not answer: the model process stays REPLY-blocked in the kernel, and the arm holds, until an operator resolves it. <a href="#/qnx">See the QNX evidence</a> · <a href="#/operator">the operator inbox</a></p>
    </div>`;

function heroHTML(feat: Featured[]): string {
  const tabs = feat.length
    ? `<div class="inc-tabs" role="tablist" aria-label="Featured incidents">${feat.map((f, i) => `
        <button role="tab" type="button" id="tab-${esc(f.item.id)}" title="Incident id ${esc(f.item.id)} (ask numbers on the site count from 1; ids count from 0)" aria-selected="${i === 0}" aria-controls="scrubber" tabindex="${i === 0 ? 0 : -1}" data-tab="${esc(f.item.id)}">
          ${verdictChip(f.verdict)}<span class="tab-seed">${esc(incidentTitle(f.item))}</span></button>`).join("")}
      </div>
      <details class="rule-note"><summary>Featured by a stated rule, not hand-picked</summary><p data-rule>${esc(feat[0].rule)}</p></details>`
    : "";
  return `${tabs}
    <p class="pin-hint" data-pin-hint ${matchMedia(PIN_MQ).matches ? "" : "hidden"}>On this screen, scrolling down through the scrubber moves its playhead from the first tick to the last.</p>
    <div class="pin-track${matchMedia(PIN_MQ).matches ? " pinned" : ""}" data-pin><div class="scrubber" id="scrubber" role="tabpanel" aria-label="Incident Scrubber" data-scrubber></div></div>`;
}

// ---------------- §2 five beats ----------------
function beatsHTML(ix: SummaryIndex, iq: HelpIq | null): string {
  const desc = (sraw(ix, "help_detector_shipped_description") as string | undefined) ?? iq?.shippedDescription ?? null;
  const fid = sv(ix, "replay_fidelity"), gate = sv(ix, "release_gate");
  const beats: { k: BeatIcon; name: string; body: string; file: string; env: "HOST" | "QNX" | "BOTH" }[] = [
    { k: "ask", name: "Ask", file: fileOf(ix, "help_detector_shipped_description"), env: "HOST",
      body: `The shipped help detector fires: a small learned risk score, or a deadline, whichever comes first.${desc ? `<details class="beat-more"><summary>Exact rule</summary>${esc(desc)}.</details>` : ""}` },
    { k: "hold", name: "Hold", file: "core/gate.h", env: "BOTH",
      body: "The safety core switches to HELP and holds the arm while the request is open. On QNX the policy's request is a held reply: the thread stays REPLY-blocked until it is resolved." },
    { k: "takeover", name: "Take over", file: "incidents/*/events.json", env: "HOST",
      body: "An operator takes control: a person at the console, or in evaluation a scripted oracle. Each incident names which one." },
    { k: "fork", name: "Fork", file: fileOf(ix, "replay_fidelity"), env: "HOST",
      body: `From a snapshot at the ask, the simulation replays K times with nobody answering, and K times with help.${fid ? ` Replays are bit-exact: <b class="mono" ${src(fileOf(ix, "replay_fidelity"))}>${esc(fid)}</b>.` : ""}` },
    { k: "test", name: "Test", file: fileOf(ix, "release_gate"), env: "HOST",
      body: `The incident becomes a scenario card. The next model is re-run on it before the release gate opens.${gate ? ` Gate today: <b class="mono" ${src(fileOf(ix, "release_gate"))}>${esc(gate)}</b>.` : ""}` },
  ];
  return `<section class="beats" aria-labelledby="beats-h">
    <h2 id="beats-h">Five beats, in order</h2>
    <ol class="beat-list" role="list">${beats.map((b, i) => `
      <li data-beat-key="${b.k}">
        <button type="button" class="beat-head" data-seek-beat="${b.k}">
          ${beatIcon(b.k)}<span class="beat-n">${i + 1}</span> <span class="beat-name">${esc(b.name)}</span><span class="sr-only">: show this beat in the scrubber (key ${i + 1})</span></button>
        <p>${b.body}</p>
        <p class="beat-src"><span class="mono">${esc(b.file)}</span> ${b.env === "BOTH" ? `${envChip("HOST")} ${envChip("QNX")}` : envChip(b.env)}</p>
      </li>`).join("")}
    </ol>
    <p class="authored">The sentences above are our own description of the mechanism. The numbers in them, and the file under each, are the evidence.</p>
  </section>`;
}

// ---------------- §3 proof ledger ----------------
function whiskerPlot(rows: { label: string; v: number; ci: [number, number] | null; shipped?: boolean; base?: boolean }[], file: string): string {
  const hi = Math.max(0.01, ...rows.map((r) => r.ci?.[1] ?? r.v));
  const X = (x: number) => 4 + (x / hi) * 92;
  return `<div class="whisk" ${src(file)}>${rows.map((r) => `
    <div class="wk-row${r.shipped ? " shipped" : ""}${r.base ? " base" : ""}">
      <span class="wk-l">${esc(r.label)}${r.shipped ? ' <span class="ship-tag">shipped</span>' : ""}</span>
      <span class="wk-t" aria-hidden="true">${r.ci ? `<i class="wk-ci" style="left:${X(r.ci[0])}%;width:${X(r.ci[1]) - X(r.ci[0])}%"></i>` : ""}<i class="wk-pt" style="left:${X(r.v)}%"></i></span>
      <span class="wk-v mono">${r.v.toFixed(3)}${r.ci ? ` <span class="muted">${ciText(r.ci)}</span>` : ""}</span>
    </div>`).join("")}</div>`;
}

function ledgerHTML(ix: SummaryIndex, iq: HelpIq | null): string {
  const items: string[] = [];
  // 1 verdict mix
  const vm = [["verdict_justified", "justified", "ok"], ["verdict_too_late", "too late", "bad"], ["verdict_unnecessary", "unnecessary", "bad2"], ["verdict_ambiguous", "ambiguous", "review"]]
    .map(([id, label, tone]) => ({ id, label, tone, n: snum(ix, id) })).filter((x) => x.n !== null) as { id: string; label: string; tone: string; n: number }[];
  if (vm.length) {
    const tot = vm.reduce((a, b) => a + b.n, 0);
    const un = vm.find((x) => x.id === "verdict_unnecessary")?.n ?? 0, late = vm.find((x) => x.id === "verdict_too_late")?.n ?? 0;
    items.push(`<li class="lg lg-wide" ${src(fileOf(ix, "verdict_justified"))}>
      <p class="lg-v"><span class="mono">${tot}</span> asks judged by their own forks</p>
      <div class="vmix" role="img" aria-label="${esc(vm.map((x) => `${x.label} ${x.n}`).join(", "))}">${vm.map((x) => `<span class="vm-${x.tone}" style="flex:${x.n}"></span>`).join("")}</div>
      <p class="vmix-key" aria-hidden="true">${vm.map((x) => `<span><i class="vm-${x.tone}"></i><b class="mono">${x.n}</b> ${esc(x.label)}</span>`).join("")}</p>
      <p class="lg-l">${un ? `The forks also say no: <b class="mono">${un}</b> asks were unnecessary (the arm would have been fine alone)` : "No ask was judged unnecessary"}${late ? `, and <b class="mono">${late}</b> came too late for help to save the run` : ""}.</p>
      <p class="lg-s">${envChip(ix.verdict_justified?.env)} <span class="mono">${esc(fileOf(ix, "verdict_justified"))}</span></p></li>`);
  }
  // 2 replay fidelity
  const fid = sv(ix, "replay_fidelity");
  if (fid) items.push(`<li class="lg" ${src(fileOf(ix, "replay_fidelity"))}>
      <p class="lg-v mono">${esc(fid)}</p>
      <p class="lg-l">replays bit-exact: every deployed episode and every ghost fork re-runs to the same bytes, so a verdict can be checked.</p>
      <p class="lg-s">${envChip(ix.replay_fidelity?.env)} <span class="mono">${esc(fileOf(ix, "replay_fidelity"))}</span></p></li>`);
  // 3 shipped vs clock, with whiskers
  const ship = snum(ix, "firstask_net_rescue_per_ask_deadline_or_risk"), clock = snum(ix, "firstask_net_rescue_per_ask_clock");
  if (ship !== null && clock !== null) {
    const rows = iq?.headline ?? [];
    const find = (n: string) => rows.find((r) => r.name === n);
    const plot = whiskerPlot([
      { label: "shipped detector", v: ship, ci: find(iq?.shipped ?? "")?.ci ?? null, shipped: true },
      { label: "fixed clock", v: clock, ci: find("clock")?.ci ?? null, base: true },
      ...(snum(ix, "firstask_net_rescue_per_ask_random") !== null ? [{ label: "random", v: snum(ix, "firstask_net_rescue_per_ask_random")!, ci: find("random")?.ci ?? null, base: true }] : []),
    ], "evidence/eval/helpiq.json");
    const vsClock = compare(sci(ix, "firstask_shipped_minus_clock_ci95"), "the clock");
    const vsRandom = compare(sci(ix, "firstask_shipped_minus_random_ci95"), "random asking");
    const budget = sv(ix, "ask_budget", "pct");
    const ens = sv(ix, "firstask_net_rescue_per_ask_ensemble");
    items.push(`<li class="lg lg-wide" ${src(fileOf(ix, "firstask_net_rescue_per_ask_deadline_or_risk"))}>
      <p class="lg-v"><span class="mono">${ship.toFixed(3)}</span> net rescues per ask</p>
      ${plot}
      <p class="lg-l">The shipped detector, picked by a pre-registered rule${budget ? ` at an ask rate of at most ${esc(budget)}` : ""}, ${[vsClock, vsRandom].filter(Boolean).join(" and ")}. Difference intervals: vs clock ${ciText(sci(ix, "firstask_shipped_minus_clock_ci95"))}, vs random ${ciText(sci(ix, "firstask_shipped_minus_random_ci95"))}. Whiskers are paired-bootstrap 95% intervals.</p>
      <p class="lg-s">${envChip(ix.firstask_net_rescue_per_ask_deadline_or_risk?.env)} <span class="mono">${esc(fileOf(ix, "firstask_net_rescue_per_ask_deadline_or_risk"))}</span>${ens ? ` <a href="#/detectors">Our first detector scored ${esc(ens)}: see all ${esc(sv(ix, "detector_table_ref") ?? "")} detectors</a>` : ""}</p></li>`);
  }
  // 4 low budget
  const av = snum(ix, "firstask_lowbudget_net_rescue_per_ask_askvalue"), rnd = snum(ix, "firstask_lowbudget_net_rescue_per_ask_random");
  if (av !== null && rnd !== null) {
    const low = iq?.budgets.length ? Math.min(...iq.budgets) : null;
    const clockLow = ix.firstask_lowbudget_net_rescue_per_ask_clock ? sraw(ix, "firstask_lowbudget_net_rescue_per_ask_clock") : undefined;
    const cmp = compare(sci(ix, "firstask_lowbudget_askvalue_minus_random_ci95"), "random asking");
    items.push(`<li class="lg" ${src(fileOf(ix, "firstask_lowbudget_net_rescue_per_ask_askvalue"))}>
      <p class="lg-v"><span class="mono">${av.toFixed(2)}</span><small> vs </small><span class="mono">${rnd.toFixed(2)}</span></p>
      <p class="lg-l">Trained on Lockstep's own fork labels, the askvalue head ${cmp ?? "compares with random asking"}${low !== null ? ` when asks are capped at ${Math.round(low * 100)}% of episodes (a pre-registered secondary budget; the primary budget picked the shipped detector above)` : ""} (difference CI ${ciText(sci(ix, "firstask_lowbudget_askvalue_minus_random_ci95"))}).${clockLow === null ? " The clock has no score here: it cannot ask that rarely." : ""}</p>
      <p class="lg-s">${envChip(ix.firstask_lowbudget_net_rescue_per_ask_askvalue?.env)} <span class="mono">${esc(fileOf(ix, "firstask_lowbudget_net_rescue_per_ask_askvalue"))}</span></p></li>`);
  }
  // 5 held-out gate
  const fx = sv(ix, "heldout_fixed"), cards = sv(ix, "heldout_cards"), reg = sv(ix, "heldout_regressed");
  if (fx && cards) {
    const v1k = sv(ix, "control_regressed_card_v1_k"), v2k = sv(ix, "control_regressed_card_v2_k"), cn = sv(ix, "control_regressed_card_n");
    const cf = sv(ix, "control_heldout_fixed"), cr = sv(ix, "control_heldout_regressed"), cg = sv(ix, "control_gate"), kb = sv(ix, "known_bad_gate");
    items.push(`<li class="lg" ${src(fileOf(ix, "heldout_fixed"))}>
      <p class="lg-v"><span class="mono">${esc(fx)}/${esc(cards)}</span><small> fixed, </small><span class="mono">${esc(reg ?? "?")}</span><small> regressed</small></p>
      <p class="lg-l">Held-out incident cards, v1 to v2.${cf ? ` A data-matched control also fixed <b class="mono">${esc(cf)}</b>, so the fixes alone do not credit the verdicts${cr && cr !== "0" ? `; the control regressed <b class="mono">${esc(cr)}</b> and its gate says <b>${esc(cg ?? "?")}</b>` : ""}.` : ""}${v1k && v2k && cn ? ` v2 also lost ground on that card (<b class="mono">${esc(v1k)}/${esc(cn)}</b> to <b class="mono">${esc(v2k)}/${esc(cn)}</b>), short of the pre-registered regression threshold (v1 ≥ 7/10 and v2 ≤ 3/10).` : ""}${kb ? ` A deliberately broken model gets <b>${esc(kb)}</b>.` : ""}</p>
      <p class="lg-s">${envChip(ix.heldout_fixed?.env)} <span class="mono">${esc(fileOf(ix, "heldout_fixed"))}</span></p></li>`);
  }
  // 6 safety row
  const safe: string[] = [];
  const pair = (a: string, b: string, text: string) => {
    const x = sv(ix, a), y = sv(ix, b);
    if (x && y) safe.push(`<div ${src(fileOf(ix, a))}><dt>${text} ${envChip(ix[a]?.env)}</dt><dd class="mono">${esc(x)}<small>/${esc(y)}</small></dd></div>`);
  };
  const ub = sv(ix, "unsafe_bus_writes"), ht = sv(ix, "hostile_ticks");
  if (ub && ht) safe.push(`<div ${src(fileOf(ix, "unsafe_bus_writes"))}><dt>unsafe bus writes over <span class="mono">${esc(ht)}</span> hostile control ticks ${envChip(ix.unsafe_bus_writes?.env)}</dt><dd class="mono">${esc(ub)}</dd></div>`);
  pair("qnx_fault_matrix_pass", "qnx_fault_matrix_total", "fault-injection runs on the QNX target ended in the expected hold");
  pair("qnx_features_shown", "qnx_features_total", "QNX features shown in target logs");
  const io = sv(ix, "qnx_host_io_agreement");
  if (io) safe.push(`<div ${src(fileOf(ix, "qnx_host_io_agreement"))}><dt>policy output messages identical on QNX and on the host ${envChip("QNX")} ${envChip("HOST")}</dt><dd class="mono">${esc(io)}</dd></div>`);
  if (safe.length) items.push(`<li class="lg lg-full"><dl class="safe">${safe.join("")}</dl></li>`);
  if (!items.length) return `<section class="ledger-sec"><h2>What the evidence shows</h2><p class="muted">Headline numbers appear here once <code>make evidence</code> writes <code>evidence/summary.json</code>. This site never shows a number that a run did not produce.</p></section>`;
  return `<section class="ledger-sec" aria-labelledby="ledger-h">
    <h2 id="ledger-h">What the evidence shows</h2>
    <ul class="ledger2" role="list">${items.join("")}</ul>
  </section>`;
}

// ---------------- §4 QNX companion ----------------
function qnxHTML(ix: SummaryIndex, tr: QnxTrace | null): string {
  if (!tr && !sv(ix, "qnx_fault_matrix_pass")) return "";
  const seed = sv(ix, "qnx_help_seed"), trig = sv(ix, "qnx_help_trigger");
  const p = sv(ix, "qnx_fault_matrix_pass"), t = sv(ix, "qnx_fault_matrix_total"), rows = sv(ix, "qnx_fault_rows");
  return `<section class="qnx-comp" aria-labelledby="qnx-h" data-qnx-section>
    <h2 id="qnx-h">On the QNX 8.0 target, a HELP is a held reply</h2>
    <p class="qnx-run">Different run from the incident above${seed ? `: scenario seed <b class="mono" ${src(fileOf(ix, "qnx_help_seed"))}>${esc(seed)}</b>` : ""}${trig ? `, asked by <span class="mono" ${src(fileOf(ix, "qnx_help_trigger"))}>${esc(trig)}</span>` : ""}. Kernel event order, not time. ${envChip("QNX")}</p>
    ${tr ? `${qnxLaneKey()}${qnxOrderLane(tr)}<p class="beat-src"><span class="mono" ${src(`evidence/${tr.file}`)}>evidence/${esc(tr.file)}</span></p>` : ""}
    ${p && t ? `<p class="qnx-fm" ${src(fileOf(ix, "qnx_fault_matrix_pass"))}><b class="mono">${esc(p)}/${esc(t)}</b> fault-injection runs${rows ? ` over <b class="mono">${esc(rows)}</b> scenarios` : ""} on the target ended in the expected mode and reason. ${envChip("QNX")} <a href="#/qnx">Kernel order, fault matrix and feature table</a></p>` : ""}
    <p><a href="#/operator">Replay a held HELP as the operator console sees it</a></p>
  </section>`;
}

// ---------------- §5 gate ----------------
function gateHTML(ix: SummaryIndex, ci: CiDoc | null): string {
  if (!ci) return "";
  const kb = sv(ix, "known_bad_gate");
  return `<section class="gate-sec" aria-labelledby="gate-h">
    <h2 id="gate-h">The release gate</h2>
    <div class="gate-explain">
      <p class="gate-verdict">${ci.gate.verdict ? verdictChip(ci.gate.verdict) : chip("Not reported", "flat")} ${envChip(ci.env)}</p>
      <p>PASS means no card regressed and no split got significantly worse${kb ? `, while a deliberately broken model gets ${esc(kb)}` : ""}. It does not mean v2 is better overall.</p>
    </div>
    ${gateMatrix(ci)}
    <p><a href="#/gate">Open the gate board: every card with its v1 and v2 runs</a></p>
  </section>`;
}

export default async function home(el: HTMLElement, man: Manifest | null) {
  setTitle("");
  // paint the headline and pitch before any evidence is fetched (they are the page's largest text)
  el.innerHTML = `<section class="hero" aria-labelledby="hero-h">${HERO_TOP}<div class="hero-rest" data-hero-rest><div class="tabs-ph"></div><div class="pin-track${matchMedia(PIN_MQ).matches ? " pinned" : ""}"><div class="scrubber"></div></div></div></section><div data-rest></div>`;
  const [ix, ci, iq, tr, fr, rg] = await Promise.all([getSummaryIndex(man), getCi(man), getHelpIq(man), getQnxTrace(man), getFrontier(man), getRecgateSummary(man)]);
  const feat = featuredIncidents(man, ci);
  el.querySelector("[data-hero-rest]")!.innerHTML = heroHTML(feat);
  el.querySelector("[data-rest]")!.innerHTML = `
  ${beatsHTML(ix, iq)}
  <aside class="differs" aria-labelledby="diff-h">
    <h2 id="diff-h">Others gate what the AI does. Lockstep grades what it asks.</h2>
    <p>A runtime gate decides allow or deny for each command. Lockstep keeps such a gate in its safety core, and adds the other half: when the policy asks for help, the ask itself is checked against a fork of the world where nobody answered, and the outcome becomes a test for the next model. We publish outcomes and event order, never QNX timings.</p>
  </aside>
  ${ledgerHTML(ix, iq)}
  ${fr || rg ? `<section class="frontier-sec" aria-labelledby="fr-h"><h2 id="fr-h">How many asks buy how many rescues</h2>
    <div class="fr-grid2">${fr ? frontierChart(fr) : ""}${rg ? `<div><h3>Recoverability gate</h3>${recgateList(rg, ["rg_claim", "rg_beats_clock", "rg_gate_net_rescue_per_ask", "rg_clock_net_rescue_per_ask", "rg_diff_net_ci95", "rg_guard_holds", "rg_asks_saved", "rg_rescues_lost", "rg_needs_reset"])}<p class="src-line"><a href="#/detectors">Every recoverability-gate result</a></p></div>` : ""}</div></section>` : ""}
  ${qnxHTML(ix, tr)}
  ${gateHTML(ix, ci)}
  <section class="gallery" aria-labelledby="inc-h">
    <h2 id="inc-h">Every incident</h2>
    ${man && man.incidents.length ? incidentGallery(man.incidents) : emptyState("No incidents recorded yet", "Incidents are written to <code>evidence/incidents/</code> by the evaluation run.")}
  </section>
  <section class="verify-cta" aria-labelledby="ver-h">
    <h2 id="ver-h">Check it yourself</h2>
    <p>Every number on this page comes from a file in <code>evidence/</code>, and each is tagged with where it ran: [HOST] for the host build in simulation, [QNX] for the QNX 8.0 target in QEMU. We publish no QNX timing. Nothing here claims to be safe, certified or compliant.</p>
    <a class="btn big" href="#/verify">Re-run every check in your browser</a>
  </section>`;

  const host = el.querySelector<HTMLElement>("[data-scrubber]")!;
  let handle: ScrubberHandle | null = null;
  const load = async (id: string, autoplay: boolean) => {
    handle?.dispose();
    handle = man ? await mountScrubber(host, { man, id, autoplay, variant: "hero", onGate: (c) => highlightCard(el, c) }) : null;
  };
  if (feat.length && man) await load(feat[0].item.id, true);
  else if (man?.incidents.length) await load(man.incidents[0].id, true);
  else host.innerHTML = emptyState("No incidents recorded yet", "The scrubber needs one incident folder under <code>evidence/incidents/</code>.");

  const tabs = [...el.querySelectorAll<HTMLButtonElement>("[data-tab]")];
  const ruleEl = el.querySelector<HTMLElement>("[data-rule]");
  const select = (b: HTMLButtonElement) => {
    tabs.forEach((t) => { const on = t === b; t.setAttribute("aria-selected", String(on)); t.tabIndex = on ? 0 : -1; });
    const f = feat.find((x) => x.item.id === b.dataset.tab);
    if (ruleEl && f) ruleEl.textContent = f.rule;
    load(b.dataset.tab!, false);
  };
  tabs.forEach((b, i) => {
    b.addEventListener("click", () => select(b));
    b.addEventListener("keydown", (e) => {
      const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (!d) return;
      e.preventDefault();
      const n = tabs[(i + d + tabs.length) % tabs.length];
      n.focus(); select(n);
    });
  });
  el.querySelectorAll<HTMLButtonElement>("[data-seek-beat]").forEach((b) => b.addEventListener("click", () => {
    const t = handle?.model.beats.find((x) => x.key === b.dataset.seekBeat)?.tick;
    if (t == null || !handle) return;
    handle.seek(t);
    host.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }));
  // Desktop only: pin the scrubber and map scroll to the playhead (after the one autoplay; any scroll stops it).
  // Never with reduced motion, touch-first pointers or short windows; keyboard and screen-reader use is unchanged.
  const pinMq = matchMedia(PIN_MQ);
  const pin = el.querySelector<HTMLElement>("[data-pin]")!;
  const hint = el.querySelector<HTMLElement>("[data-pin-hint]");
  let lastP = -1;
  const measure = () => {
    const on = pinMq.matches && !!handle;
    pin.classList.toggle("pinned", on);
    if (hint) hint.hidden = !on;
    pin.style.setProperty("--pinh", `${host.offsetHeight}px`);
  };
  const onScroll = () => {
    if (!handle || !pin.classList.contains("pinned")) return;
    const r = pin.getBoundingClientRect(), dist = r.height - host.offsetHeight;
    if (dist <= 0) return;
    const p = Math.max(0, Math.min(1, (16 - r.top) / dist));
    if (p <= 0 || Math.abs(p - lastP) < 1e-4) { if (p <= 0) lastP = -1; return; }
    lastP = p;
    const m = handle.model;
    handle.seek(m.t0 + p * (m.t1 - m.t0));
  };
  measure();
  const ro = new ResizeObserver(measure);
  ro.observe(host);
  pinMq.addEventListener("change", measure);
  window.addEventListener("scroll", onScroll, { passive: true });
  return () => { handle?.dispose(); ro.disconnect(); pinMq.removeEventListener("change", measure); window.removeEventListener("scroll", onScroll); };
}
