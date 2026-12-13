// Scenario coverage of the release gate (evidence/eval/coverage.json, written by evalx/coverage.py): for each
// perturbation kind, how many cards exercise it and what v2 did on them; and a pair matrix with holes and thin cells.
import { esc } from "./ui";

interface Cov {
  n_cards: number; kinds: string[];
  per_kind: Record<string, { cards: number; outcomes: Record<string, number> }>;
  pairs: Record<string, { cards: number; outcomes: Record<string, number> }>;
  coverage: { kinds_covered: number; kinds_total: number; pairs_covered: number; pairs_total: number };
  holes: { kinds: string[]; pairs: string[] }; thin_pairs: { min_cards: number; pairs: string[] }; never_fixed: string[];
}
const OUT: [string, string][] = [["fixed", "Fixed"], ["still_failing", "Still failing"], ["unchanged", "Unchanged"], ["regressed", "Regressed"]];

export function coverageHTML(c: Cov, file: string): string {
  const mx = Math.max(1, ...c.kinds.map((k) => c.per_kind[k].cards));
  const bars = c.kinds.map((k) => {
    const p = c.per_kind[k];
    return `<div class="cv-row"><span class="cv-k">${esc(k.replace(/-/g, " "))}</span>
      <span class="cv-bar" style="--w:${(p.cards / mx) * 100}%">${OUT.map(([o]) => p.outcomes[o] ? `<i class="cv-${o}" style="flex:${p.outcomes[o]}" title="${esc(o.replace("_", " "))}: ${p.outcomes[o]}"></i>` : "").join("")}</span>
      <b class="mono">${p.cards}</b></div>`;
  }).join("");
  const thin = new Set(c.thin_pairs.pairs), holes = new Set(c.holes.pairs);
  const cell = (a: string, b: string) => {
    const key = c.pairs[`${a}+${b}`] ? `${a}+${b}` : `${b}+${a}`;
    const q = c.pairs[key];
    if (!q) return `<td class="cv-x"></td>`;
    const cls = holes.has(key) ? "cv-hole" : thin.has(key) ? "cv-thin" : "";
    return `<td class="${cls}" title="${esc(key)}: ${q.cards} card(s), ${q.outcomes.fixed ?? 0} fixed">${q.cards || "·"}</td>`;
  };
  const short = (k: string) => esc(k.replace(/-/g, " "));
  const grid = `<table class="cv-grid"><thead><tr><th></th>${c.kinds.map((k) => `<th scope="col">${short(k)}</th>`).join("")}</tr></thead>
    <tbody>${c.kinds.map((a, i) => `<tr><th scope="row">${short(a)}</th>${c.kinds.map((b, j) => (j <= i ? `<td class="cv-x"></td>` : cell(a, b))).join("")}</tr>`).join("")}</tbody></table>`;
  return `<section class="cv" aria-labelledby="cv-h" data-src="${esc(file)}">
    <h2 id="cv-h">Scenario coverage</h2>
    <p class="cv-sum"><b class="mono">${c.coverage.kinds_covered}/${c.coverage.kinds_total}</b> perturbation kinds and <b class="mono">${c.coverage.pairs_covered}/${c.coverage.pairs_total}</b> pairs of kinds are exercised by the ${c.n_cards} cards.
      ${c.never_fixed.length ? `v2 fixed no card involving <b>${c.never_fixed.map(short).join(", ")}</b>.` : ""}
      ${c.thin_pairs.pairs.length ? `${c.thin_pairs.pairs.length} pair(s) have fewer than ${c.thin_pairs.min_cards} cards (outlined).` : ""}</p>
    <div class="cv-cols">
      <div><p class="cv-cap">Cards per kind, by what v2 did</p>${bars}
        <p class="cv-key">${OUT.map(([o, l]) => `<span><i class="cv-${o}"></i>${l}</span>`).join("")}</p></div>
      <div><p class="cv-cap">Cards exercising each pair of kinds</p>${grid}</div>
    </div>
    <p class="fine">Descriptive coverage, not a claim that the suite is sufficient. The list of kinds is read from the card sampler (<code>sim/cards.py</code>), so a new kind appears here as a hole. Source: <code>${esc(file)}</code> (<code>python -m evalx.coverage</code>).</p>
  </section>`;
}
