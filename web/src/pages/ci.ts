import { ciRows, DATA, fmt, gateOf, getEvidence, getJSON, shortCard, type CiRow, type Manifest } from "../data";
import { coverageHTML } from "../ui/coverage";
import { gateMatrix, highlightCard } from "../ui/gate";
import { chip, emptyState, envChip, esc, setTitle, verdictChip } from "../ui/ui";

const ORDER = ["regressed", "still_failing", "fixed", "unchanged"];

/** Dumbbell: v1 and v2 success rates with 95% Wilson intervals on a shared 0–100% axis. */
function dumbbell(r: CiRow): string {
  if (!r.v1 || !r.v2) return `<span class="muted">no k/n</span>`;
  const X = (p: number) => 8 + p * 224;
  const a = r.v1.k / r.v1.n, b = r.v2.k / r.v2.n;
  const tone = r.verdict === "fixed" ? "var(--ok)" : r.verdict === "regressed" || r.verdict === "still_failing" ? "var(--bad)" : "var(--flat)";
  return `<svg class="dumb" viewBox="0 0 240 34" role="img" aria-label="v1 ${r.v1.k} of ${r.v1.n} (95% CI ${fmt(r.v1.ci[0], 2)} to ${fmt(r.v1.ci[1], 2)}), v2 ${r.v2.k} of ${r.v2.n} (95% CI ${fmt(r.v2.ci[0], 2)} to ${fmt(r.v2.ci[1], 2)})">
    <line x1="8" x2="232" y1="17" y2="17" stroke="var(--rule)" stroke-width="1"/>
    ${[0, 0.5, 1].map((t) => `<line x1="${X(t)}" x2="${X(t)}" y1="12" y2="22" stroke="var(--rule)"/>`).join("")}
    <line x1="${X(r.v1.ci[0])}" x2="${X(r.v1.ci[1])}" y1="10" y2="10" stroke="var(--ink-2)" stroke-width="3" stroke-linecap="round" opacity=".55"/>
    <line x1="${X(r.v2.ci[0])}" x2="${X(r.v2.ci[1])}" y1="24" y2="24" stroke="${tone}" stroke-width="3" stroke-linecap="round" opacity=".55"/>
    <line x1="${X(a)}" x2="${X(b)}" y1="10" y2="24" stroke="${tone}" stroke-width="1.5"/>
    <circle cx="${X(a)}" cy="10" r="4.5" fill="var(--fathom)" stroke="var(--ink-2)" stroke-width="2"/>
    <circle cx="${X(b)}" cy="24" r="4.5" fill="${tone}"/>
  </svg>`;
}

function waffle(r: CiRow): string {
  if (!r.seeds?.length) return "";
  const cell = (v: boolean | null) => v === null ? `<i class="w-na" title="not run"></i>` : v ? `<i class="w-ok" title="pass"></i>` : `<i class="w-bad" title="fail"></i>`;
  const pass = (k: "v1" | "v2") => r.seeds!.filter((s) => s[k]).length;
  return `<div class="waffle" role="img" aria-label="Per-seed outcomes: v1 passed ${pass("v1")} of ${r.seeds.length}, v2 passed ${pass("v2")} of ${r.seeds.length}">
    <span class="w-lab">v1</span><span class="w-row">${r.seeds.map((s) => cell(s.v1)).join("")}</span>
    <span class="w-lab">v2</span><span class="w-row">${r.seeds.map((s) => cell(s.v2)).join("")}</span></div>`;
}

/** v2's own result on the held-out card the control regressed, when v2 also dropped there (stated, not hidden). */
function lostGround(doc: any): string {
  const seed = (doc?.control?.regressed_heldout_seeds ?? [])[0];
  if (seed == null) return "";
  const c = (doc.cards ?? []).find((x: any) => x.split === "heldout" && String(x.name ?? "").endsWith(`seed ${seed}`));
  return c?.v1 && c?.v2 && c.v2.k < c.v1.k
    ? `, though it also lost ground on card ${esc(seed)} (${c.v1.k}/${c.v1.n} → ${c.v2.k}/${c.v2.n}), short of the regression threshold` : "";
}

const SPLIT_LABEL: Record<string, string> = { heldout: "held-out", seen: "seen", falsifier: "falsifier" };
const splitName = (s: string) => SPLIT_LABEL[s] ?? s;

function checkRow(r: CiRow): string {
  return `<li class="check" data-v="${esc(r.verdict)}" data-card="${esc(r.id)}">
      <div class="check-main">${verdictChip(r.verdict)}<span class="check-name">${esc(r.name)}</span>${r.split ? `<span class="tag">${esc(r.split)}</span>` : ""}<span class="mono muted">${esc(shortCard(r.id))}</span></div>
      <div class="check-kn mono">${r.v1 ? `${r.v1.k}/${r.v1.n}` : "—"} <span aria-hidden="true">→</span><span class="sr-only">to</span> ${r.v2 ? `${r.v2.k}/${r.v2.n}` : "—"}</div>
      <div class="check-dumb">${dumbbell(r)}</div>
      <div class="check-p mono">${r.p !== undefined ? `p ${fmt(r.p, 4)}` : ""}</div>
      ${waffle(r)}
    </li>`;
}

/** `#/gate` shows every card as a matrix (default) or a list; `?split=heldout` restricts the list and counts to one
 *  split; `?card=sha256:…` opens that card's full row; `?view=list` starts in the list view. */
export default async function ci(el: HTMLElement, man: Manifest | null, _params: (string | undefined)[] = [], query = new URLSearchParams()) {
  setTitle("Gate");
  const params = [query.get("split") ?? undefined];
  const head = `<header class="page-head"><h1>The release gate</h1>
    <p>Every incident card, re-run against the old model (v1) and the retrained one (v2) on shared seeds.</p>
    <nav class="subnav" aria-label="Gate pages"><a href="#/gate" aria-current="page">Cards</a><a href="#/faults">Host fault matrix</a></nav></header>`;
  if (!man?.ci) {
    el.innerHTML = head + emptyState("No CI comparison yet", "The regression runner writes <code>evidence/ci/v1_vs_v2.json</code> after v2 is trained and evaluated.");
    return;
  }
  const doc = await getJSON(`${DATA}${man.ci}`);
  const allRows = ciRows(doc);
  const splits = [...new Set(allRows.map((r) => r.split).filter((s): s is string => !!s))];
  const split = params[0] && splits.includes(params[0]) ? params[0] : undefined;
  const rows = allRows.filter((r) => !split || r.split === split).sort((a, b) => (ORDER.indexOf(a.verdict) + 99) % 99 - (ORDER.indexOf(b.verdict) + 99) % 99);
  const gate = gateOf(doc);
  const counts = new Map<string, number>();
  for (const r of rows) counts.set(r.verdict, (counts.get(r.verdict) ?? 0) + 1);
  const regressed = counts.get("regressed") ?? 0;
  const needsReview = gate.verdict === "NEEDS_REVIEW" || gate.verdict === "INVALID" || regressed > 0;
  const derived = rows.some((r) => r.v1?.ciDerived || r.v2?.ciDerived);
  const env = doc?.env ?? "HOST";
  const selected = query.get("card") ? allRows.find((r) => r.id === query.get("card")) : undefined;
  const view = query.get("view") === "list" || (split && !selected) ? "list" : "matrix";

  // the card rule, verbatim from the pre-registration (staged evidence), and the seeds per card from the cards
  const rule = await cardRule(man, allRows);
  const cov = await getEvidence<any>(man, "eval/coverage.json");
  el.innerHTML = head + `
  <section class="ci-summary" aria-label="Summary">
    <div class="ci-gate">
      <span class="muted">Release gate</span>
      ${needsReview ? chip("Needs review", "review") : gate.verdict ? verdictChip(gate.verdict) : chip("Not reported", "flat")}
      ${envChip(env)}
    </div>
    <p class="gate-plain">PASS means nothing regressed and broken models fail. It does not mean v2 is better.</p>
    ${splits.length ? `<nav class="filters ci-splits" aria-label="Cards shown">
      <a role="button" href="#/gate?view=list" aria-pressed="${!split}">All splits ${allRows.length}</a>
      ${splits.map((s) => `<a role="button" href="#/gate?view=list&split=${esc(s)}" aria-pressed="${split === s}">${esc(splitName(s))} ${allRows.filter((r) => r.split === s).length}</a>`).join("")}
    </nav>` : ""}
    <p class="ci-scope muted">${split ? `Counts below: the <b class="mono">${rows.length}</b> ${esc(splitName(split))} cards only (of ${allRows.length}). The release gate covers all ${allRows.length}.` : `Counts below: all ${allRows.length} cards (${splits.map((s) => `${allRows.filter((r) => r.split === s).length} ${esc(splitName(s))}`).join(", ")}).`}${splits.includes("falsifier") ? " Falsifier cards are failures found by a cross-entropy search over scenarios (the falsifier), not by deployed asks; held-out cards come from deployed asks the retraining never saw." : ""}</p>
    <p class="ci-counts">${[...counts.entries()].map(([k, n]) => `<span>${verdictChip(k)} <b class="mono">${n}</b></span>`).join("")}</p>
    ${needsReview ? `<p class="review-note">Needs review because ${[
      regressed ? `${regressed} card${regressed > 1 ? "s" : ""} regressed` : "",
      gate.verdict === "INVALID" ? "the gate reported INVALID" : "",
      gate.verdict === "NEEDS_REVIEW" ? "the gate asked for review" : "",
    ].filter(Boolean).join(" and ")}. A fix elsewhere does not cancel a regression.</p>` : ""}
    ${rule}
    ${split ? `<p class="muted">${esc(splitName(split))}: <b class="mono">${counts.get("fixed") ?? 0}</b> fixed,
      <b class="mono">${regressed}</b> regressed.${gate.reason ? ` Whole gate, all ${allRows.length} cards: ${esc(gate.reason)}.` : ""}</p>`
      : gate.reason ? `<p class="muted">Whole gate, all ${allRows.length} cards: ${esc(gate.reason)}.</p>` : ""}
    <p class="muted fine">PASS means no card regressed, no split got significantly worse, and the deliberately broken model
    ${doc?.known_bad?.gate?.verdict ? `gets <b>${esc(doc.known_bad.gate.verdict)}</b> on` : "fails"} the same gate. It does not mean v2 is better overall:
    see the fresh-card McNemar test (no significant change unless p &lt; 0.05)${doc?.control ? `, and the data-matched control
    (same extra data, no verdict keying) which fixed <b class="mono">${(doc.control.cards ?? []).filter((c: any) => c.split === "heldout" && c.verdict === "fixed").length}</b>
    held-out cards but regressed <b class="mono">${(doc.control.cards ?? []).filter((c: any) => c.split === "heldout" && c.verdict === "regressed").length}</b>${(doc.control.regressed_heldout_seeds ?? []).length ? ` (card ${esc(doc.control.regressed_heldout_seeds.join(", "))})` : ""}, so its gate says ${esc(doc.control.gate?.verdict ?? "?")}; v2 regressed none${lostGround(doc)}. One card is too few to credit the verdicts for v2's fixes` : ""}.</p>
    ${(doc?.splits ?? []).length ? `<p class="muted fine">Fresh cards: ${(doc.splits as any[]).map((sp) =>
      `${esc(sp.split)} v1 ${fmt(sp.v1?.rate)} → v2 ${fmt(sp.v2?.rate)}, exact McNemar p ${fmt(sp.mcnemar?.p_exact)}${sp.mcnemar?.p_exact >= 0.05 ? " (no detectable change)" : ""}`).join("; ")} ${envChip(env)}</p>` : ""}
  </section>
  <div class="seg view-toggle" role="group" aria-label="View">
    <button type="button" aria-pressed="${view === "matrix"}" data-view="matrix">Matrix</button><button type="button" aria-pressed="${view === "list"}" data-view="list">List</button>
  </div>
  <section class="gate-matrix-view" data-viewpane="matrix" ${view === "matrix" ? "" : "hidden"} aria-label="Card matrix">
    ${gateMatrix({ raw: doc, rows: allRows, gate, env })}
    ${selected ? `<div class="card-detail" aria-label="Selected card"><h2>Selected card</h2><ol class="checks" role="list">${checkRow(selected)}</ol></div>`
      : `<p class="muted">Select a cell to see that card's v1 and v2 runs seed by seed.</p>`}
  </section>
  <div data-viewpane="list" ${view === "list" ? "" : "hidden"}>
  <div class="filters" role="group" aria-label="Filter cards">
    <button aria-pressed="true" data-f="all">All ${rows.length}</button>
    ${[...counts.keys()].map((k) => `<button aria-pressed="false" data-f="${esc(k)}">${esc(k.replace(/_/g, " "))} ${counts.get(k)}</button>`).join("")}
  </div>
  <ol class="checks" role="list">${rows.map(checkRow).join("")}</ol>
  </div>
  ${cov ? coverageHTML(cov, "evidence/eval/coverage.json") : ""}
  <p class="muted fine">Bars are 95% Wilson score intervals${derived ? " (computed in the browser from k/n where the file did not include them)" : ""}; p is the exact two-sided McNemar test on shared seeds, as written by the evaluation run. Axis: success rate 0 to 100%.</p>`;

  if (selected) highlightCard(el, selected.id);
  el.querySelectorAll<HTMLButtonElement>("[data-view]").forEach((b) => b.addEventListener("click", () => {
    el.querySelectorAll("[data-view]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    el.querySelectorAll<HTMLElement>("[data-viewpane]").forEach((p) => { p.hidden = p.dataset.viewpane !== b.dataset.view; });
  }));
  el.querySelectorAll<HTMLButtonElement>("[data-f]").forEach((b) => b.addEventListener("click", () => {
    el.querySelectorAll("[data-f]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    el.querySelectorAll<HTMLElement>(".check").forEach((c) => { c.hidden = b.dataset.f !== "all" && c.dataset.v !== b.dataset.f; });
  }));
}

async function cardRule(man: Manifest | null, rows: CiRow[]): Promise<string> {
  const f = "eval/preregistration.yaml";
  if (!man?.files[f]) return "";
  const txt = await fetch(`${DATA}${f}`).then((r) => (r.ok ? r.text() : "")).catch(() => "");
  const blk = /^regression:\n((?:[ \t]+.*\n)+)/m.exec(txt)?.[1] ?? "";
  const get = (k: string) => new RegExp(`^\\s+${k}:\\s*"?([^"\\n]*)"?`, "m").exec(blk)?.[1]?.trim();
  const parts = (["fixed", "regressed", "still_failing", "unchanged"] as const).map((k) => [k, get(k)] as const).filter(([, v]) => v);
  if (!parts.length) return "";
  const n = rows.find((r) => r.v1)?.v1?.n;
  return `<p class="gate-rule" data-src="evidence/${f}">How a card is sorted, as pre-registered${n ? ` (${n} seeds per card)` : ""}: ${parts.map(([k, v]) => `<b>${k.replace("_", " ")}</b>: <span class="mono">${esc(v!)}</span>`).join("; ")}. A drop that does not cross the regression threshold is not a regression.</p>`;
}

