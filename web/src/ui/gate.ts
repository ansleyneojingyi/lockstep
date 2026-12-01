// Gate matrix: every card in ci/v1_vs_v2.json as one cell, one row per split. Colour AND shape encode the
// gate's label for the card; v1 and v2 k/n are in the cell's accessible name and tooltip.
import type { CiDoc, CiRow } from "../data";
import { esc, toneOf } from "./ui";

const SPLIT_LABEL: Record<string, string> = { heldout: "Held-out", seen: "Seen", falsifier: "Falsifier" };
export const splitName = (s: string) => SPLIT_LABEL[s] ?? s;

const SHAPE: Record<string, string> = {
  fixed: '<path d="M3 8.5 6.5 12 13 4.5" fill="none" stroke="currentColor" stroke-width="2.2"/>',
  regressed: '<path d="M4 4l8 8M12 4 4 12" stroke="currentColor" stroke-width="2.2"/>',
  still_failing: '<circle cx="8" cy="8" r="4.2" fill="none" stroke="currentColor" stroke-width="2"/>',
  unchanged: '<path d="M4 8h8" stroke="currentColor" stroke-width="2.2"/>',
};

export function cellLabel(r: CiRow): string {
  const kn = r.v1 && r.v2 ? `v1 ${r.v1.k}/${r.v1.n}, v2 ${r.v2.k}/${r.v2.n}` : "no k/n";
  return `${r.name}: ${r.verdict.replace(/_/g, " ")} (${kn})`;
}

export function gateMatrix(ci: CiDoc, opts: { link?: boolean } = {}): string {
  const splits = [...new Set(ci.rows.map((r) => r.split ?? "other"))];
  const order = ["seen", "heldout", "falsifier"];
  splits.sort((a, b) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99);
  const counts = new Map<string, number>();
  for (const r of ci.rows) counts.set(r.verdict, (counts.get(r.verdict) ?? 0) + 1);
  return `<div class="gm" data-gm>
    ${splits.map((s) => {
      const rows = ci.rows.filter((r) => (r.split ?? "other") === s);
      return `<div class="gm-row"><span class="gm-split">${esc(splitName(s))} <span class="mono muted">${rows.length}</span></span>
        <ul class="gm-cells" role="list">${rows.map((r) => {
          const tone = toneOf(r.verdict);
          const inner = `<svg viewBox="0 0 16 16" aria-hidden="true">${SHAPE[r.verdict] ?? SHAPE.unchanged}</svg><span class="gm-tip" role="presentation">${esc(cellLabel(r))}</span>`;
          return `<li>${opts.link !== false
            ? `<a class="gm-cell" data-tone="${tone}" data-v="${esc(r.verdict)}" data-card="${esc(r.id)}" href="#/gate?card=${encodeURIComponent(r.id)}" aria-label="${esc(cellLabel(r))}">${inner}</a>`
            : `<span class="gm-cell" data-tone="${tone}" data-v="${esc(r.verdict)}" data-card="${esc(r.id)}" tabindex="0" aria-label="${esc(cellLabel(r))}">${inner}</span>`}</li>`;
        }).join("")}</ul></div>`;
    }).join("")}
    <p class="gm-key">${[...counts.entries()].map(([k, n]) => `<span data-tone="${toneOf(k)}"><svg viewBox="0 0 16 16" aria-hidden="true">${SHAPE[k] ?? SHAPE.unchanged}</svg>${esc(k.replace(/_/g, " "))} <b class="mono">${n}</b></span>`).join("")}</p>
  </div>`;
}

/** Pulse one card's cell once (the scrubber calls this when its incident's card reaches the gate lane). */
export function highlightCard(root: ParentNode, cardId: string | null): void {
  if (!cardId) return;
  root.querySelectorAll<HTMLElement>(".gm-cell.pulse").forEach((c) => c.classList.remove("pulse"));
  const c = root.querySelector<HTMLElement>(`.gm-cell[data-card="${CSS.escape(cardId)}"]`);
  if (!c) return;
  void c.offsetWidth;
  c.classList.add("pulse", "hl");
}
