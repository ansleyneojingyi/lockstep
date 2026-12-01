import { DATA, fmt, getBodies, getFrontier, getRecgateSummary, getJSON, rowsOf, type Manifest } from "../data";
import { frontierChart, recgateList } from "../ui/frontier";
import { emptyState, envChip, esc, setTitle } from "../ui/ui";

const HUMAN: Record<string, string> = {
  ensemble: "Ensemble disagreement (first detector)", clock: "Fixed clock / deadline (baseline)",
  random: "Random asking (baseline)", risk: "Learned risk head", risk_notime: "Risk head, no task clock",
  askvalue: "Fork-trained askvalue head", askvalue_notime: "Askvalue head, no task clock",
  deadline_or_askvalue: "Hybrid: deadline OR askvalue", deadline_or_risk: "Hybrid: deadline OR risk",
  no_progress: "No-progress heuristic", stall: "Stall heuristic", knn: "kNN novelty", tide: "TIDE chunk discrepancy",
  reversal: "Direction reversals",
};
const human = (n: string) => HUMAN[n] ?? n.replace(/_/g, " ");
const ci = (c: unknown) => Array.isArray(c) && c.length === 2 ? `[${fmt(c[0])}, ${fmt(c[1])}]` : "—";

/** Corrected metric (evidence/eval/helpiq.json): counterfactual first-ask net rescues per ask, test split. */
async function firstAsk(): Promise<{ html: string; shipped?: string }> {
  let doc: any;
  try { doc = await getJSON(`${DATA}eval/helpiq.json`); } catch { return { html: "" }; }
  const m = doc?.models?.v1;
  if (!m) return { html: "" };
  const shipped = m.selection?.selected;
  const table = (rows: any[], budget: number, role: string) => {
    const sorted = [...rows].sort((a, b) => (b.net_rescue_per_ask ?? -9) - (a.net_rescue_per_ask ?? -9));
    const vmax = Math.max(1e-9, ...sorted.map((r) => Math.max(r.net_rescue_per_ask ?? 0, r.boot95?.net_rescue_per_ask?.[1] ?? 0)));
    const P = (x: number) => Math.max(0, (100 * x) / vmax);
    return `<h3>Ask rate ≤ ${esc(budget)}: ${esc(role)} ${envChip(doc.env ?? "HOST")}</h3>
    <ul role="list" class="det-bars-list">${sorted.map((r) => {
      const v = r.net_rescue_per_ask;
      const c = r.boot95?.net_rescue_per_ask;
      const base = /^(random|clock)$/.test(r.name);
      return `<li class="${base ? "base" : ""}${r.name === shipped ? " shipped" : ""}"><span class="det-name">${esc(human(r.name))}${r.name === shipped ? ` <span class="ship-tag">shipped</span>` : ""}</span>
        <span class="bar" aria-hidden="true"><i style="width:${v == null ? 0 : P(v)}%"></i>${Array.isArray(c) ? `<b class="whisker" style="left:${P(c[0])}%;width:${P(c[1]) - P(c[0])}%"></b>` : ""}</span>
        <span class="mono">${v == null ? "cannot ask this rarely" : `${fmt(v)} ${ci(c)}`}</span></li>`;
    }).join("")}</ul>`;
  };
  const row = (rows: any[], n: string) => (rows ?? []).find((r: any) => r.name === n);
  const hs = row(m.headline_test, shipped), hc = row(m.headline_test, "clock"), hr = row(m.headline_test, "random");
  const lav = row(m.low_budget_test, "askvalue"), lr = row(m.low_budget_test, "random");
  const lowB = Math.min(...(m.budgets ?? [0.1]));
  const tie = (c: unknown) => Array.isArray(c) && c[0] <= 0 && c[1] >= 0;
  const callout = hs && hc ? `<div class="det-primary" role="note">
    <p class="det-primary-k">Pre-registered primary result ${envChip(doc.env ?? "HOST")}</p>
    <p>At the primary ask rate (≤ ${esc(m.headline_budget)} of episodes), the rule picked <b>${esc(human(shipped))}</b>:
    <b class="mono">${fmt(hs.net_rescue_per_ask)}</b> net rescues per ask, against <b class="mono">${fmt(hc.net_rescue_per_ask)}</b> for a fixed clock
    (${tie(hs.diff_vs_clock_boot95?.net_rescue_per_ask) ? "a tie: the difference interval includes zero" : `difference ${ci(hs.diff_vs_clock_boot95?.net_rescue_per_ask)}`})${hr ? ` and <b class="mono">${fmt(hr.net_rescue_per_ask)}</b> for random asking` : ""}.</p>
    ${lav && lr ? `<p>Secondary budget (≤ ${esc(lowB)}): the fork-trained askvalue head scores <b class="mono">${fmt(lav.net_rescue_per_ask)}</b> vs random <b class="mono">${fmt(lr.net_rescue_per_ask)}</b>; a clock cannot ask that rarely.</p>` : ""}
  </div>` : "";
  return { shipped, html: `${callout}<section class="det-bars" aria-labelledby="fa"><h2 id="fa">Net rescues per ask — corrected first-ask protocol</h2>
    <p class="src-line">Each detector asks at most once per episode at a pre-registered ask rate set on a separate calibration split.
    The ask is executed in a forked simulation: a rescue is an episode that fails alone but succeeds with help, a harm the reverse.
    Value = (rescues − harms) / asks on the test split; the whisker on each bar is its paired-bootstrap 95% interval. Shipped detector:
    <b>${esc(m.shipped_description ?? shipped)}</b>.</p>
    ${table(m.headline_test ?? [], m.headline_budget, "pre-registered primary budget")}
    <p class="src-line">The next table is a <b>pre-registered secondary budget</b>. A clock cannot ask this rarely, so it has no score there;
    that is where the fork-trained askvalue head stands out. It did not pick what ships: the primary budget above did.</p>
    ${table(m.low_budget_test ?? [], Math.min(...(m.budgets ?? [0.1])), "pre-registered secondary budget")}
  </section>` };
}

/** The recoverability-gate entries shown first (the rest are one click away); ids from evidence/recgate_summary.json. */
const RG_KEY = ["rg_claim", "rg_beats_clock", "rg_gate_net_rescue_per_ask", "rg_clock_net_rescue_per_ask", "rg_diff_net_ci95",
  "rg_guard_ratio_ci95", "rg_guard_holds", "rg_asks_saved", "rg_rescues_lost", "rg_needs_reset", "rg_breakeven_c_ask"];

/** Hybrids are not scored under the original metric: their head part stands in for them there. */
const HEAD_OF: Record<string, string> = { deadline_or_risk: "risk", deadline_or_askvalue: "askvalue" };

/** The few columns a reader needs from the original-protocol table, rounded to 3 decimals (full precision and the
 *  bootstrap intervals stay in evidence/detectors.json). */
const RAW_COLS: [string, string][] = [
  ["precision_at_budget", "Precision"], ["recall", "Recall"], ["asks_per_episode", "Asks / episode"],
  ["lead_ticks", "Lead (sim. ticks)"], ["auroc_end", "AUROC (end)"], ["far", "False-alarm rate"], ["decision", "Decision"],
];

export default async function detectors(el: HTMLElement, man: Manifest | null) {
  setTitle("Detectors");
  const head = `<header class="page-head"><h1>Detectors</h1>
    <p>How well each help score picks the moments that really needed help, compared with asking at random or on a fixed clock.</p></header>`;
  const [{ html: corrected, shipped }, fr, bodies, rg] = await Promise.all([firstAsk(), getFrontier(man), getBodies(man), getRecgateSummary(man)]);
  const rate = bodies?.rateHz ?? null;
  if (!man?.detectors) {
    el.innerHTML = head + emptyState("No detector evaluation yet", "The shadow evaluator writes <code>evidence/detectors.json</code>.");
    return;
  }
  const doc = await getJSON(`${DATA}${man.detectors}`);
  const rows = rowsOf(doc, ["detectors", "rows", "scores"]);
  const env = doc?.env ?? "HOST";
  const nameKey = ["name", "detector", "score"].find((c) => rows.some((r) => typeof r[c] === "string")) ?? "name";
  const pKey = RAW_COLS[0][0];
  const pmax = Math.max(1e-9, ...rows.map((r) => (typeof r[pKey] === "number" ? r[pKey] : 0)));
  const isBase = (n: string) => /random|clock|baseline/i.test(n);
  const shippedHead = shipped ? (HEAD_OF[shipped] ?? shipped) : undefined;
  const mark = (n: string) => n === shippedHead
    ? ` <span class="ship-tag">${shipped && shipped !== shippedHead ? "shipped (head part)" : "shipped"}</span>` : "";
  const cols = RAW_COLS.filter(([k]) => rows.some((r) => r[k] !== undefined && r[k] !== null));
  const cell = (v: unknown) => typeof v === "number" ? fmt(v, 3) : esc(v ?? "—");

  el.innerHTML = head + corrected + (fr ? `<section class="det-bars" aria-labelledby="fr-h"><h2 id="fr-h">Asks against rescues</h2>${frontierChart(fr)}</section>` : "")
    + (rg ? `<section class="rg-sec" aria-labelledby="rg-h"><h2 id="rg-h">Recoverability gate (pre-registered, second evaluation)</h2>
        ${recgateList(rg, RG_KEY)}
        <details class="raw-metrics"><summary>All ${rg.entries.length} recoverability-gate results</summary>${recgateList(rg)}</details></section>` : "") + `
  <section class="det-bars" aria-labelledby="pb">
  <h2 id="pb">Original metric, kept for transparency ${envChip(env)}</h2>
  <p class="src-line">Timely-ask precision at 1 ask per episode. Our own audit found it multi-counts asks (flaw F1: a detector
  that keeps re-asking in long, failing episodes collects several credits), so the corrected metric above is the one we report.
  Hybrids are not scored here; the shipped hybrid's head part is marked.</p>
    <ul role="list">${rows.map((r) => {
      const n = String(r[nameKey]);
      const v = typeof r[pKey] === "number" ? r[pKey] : null;
      return `<li class="${isBase(n) ? "base" : ""}${n === shippedHead ? " shipped" : ""}"><span class="det-name">${esc(human(n))}${mark(n)}</span>
        <span class="bar" aria-hidden="true"><i style="width:${v === null ? 0 : (100 * v) / Math.max(1, pmax)}%"></i></span>
        <span class="mono">${fmt(v)}</span></li>`;
    }).join("")}</ul>
    <p class="src-line">Baselines (random asking, fixed clock) are drawn hollow; the shipped detector is outlined and tagged.</p></section>
  <details class="raw-metrics">
    <summary>Raw metrics, original protocol (${rows.length} detectors)</summary>
    <div class="table-wrap"><table>
      <caption class="sr-only">Detector metrics under the original protocol, rounded to 3 decimals</caption>
      <thead><tr><th scope="col">Help score</th>${cols.map(([, l]) => `<th scope="col" class="num">${esc(l)}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => {
        const n = String(r[nameKey]);
        return `<tr class="${n === shippedHead ? "shipped" : ""}"><th scope="row">${esc(human(n))}${mark(n)}</th>${cols.map(([k]) => `<td class="num">${cell(r[k])}</td>`).join("")}</tr>`;
      }).join("")}</tbody>
    </table></div>
    <p class="src-line">Rounded to 3 decimals. Every column at full precision, with bootstrap 95% intervals, is in <code>evidence/detectors.json</code>.</p>
  </details>
  <p class="src-line">Lead times are counted in simulated control ticks${rate ? ` at ${rate} Hz logical (bodies.json)` : ""}, never wall-clock time.</p>`;
}
