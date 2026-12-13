// Featured-incident selection for the Story page. Pure: no fetch, no DOM, no Vite globals (unit-tested in tests/).
// Each verdict has one stated rule, shown on the page next to its tab; nothing is picked by hand.

export interface SelItem { id: string; card?: any; verdict?: any }
export interface SelRow { id: string; verdict: string }

export interface FeatureRule {
  verdict: "JUSTIFIED" | "UNNECESSARY" | "TOO_LATE";
  /** sentence shown on the page */
  text: string;
  /** extra condition on the incident's CI row (beyond "has a row") */
  rowOk: (row: SelRow) => boolean;
}

export const FEATURE_RULES: FeatureRule[] = [
  { verdict: "JUSTIFIED", rowOk: () => true,
    text: "Justified: the first held-out JUSTIFIED incident (by incident id) whose scenario card has a row in ci/v1_vs_v2.json." },
  { verdict: "UNNECESSARY", rowOk: () => true,
    text: "Unnecessary: the first held-out UNNECESSARY incident (by incident id) whose scenario card has a row in ci/v1_vs_v2.json." },
  { verdict: "TOO_LATE", rowOk: (r) => r.verdict === "fixed",
    text: "Too late: the first held-out TOO_LATE incident (by incident id) whose scenario card v2 fixed in ci/v1_vs_v2.json, so the loop from incident to test can be seen closing." },
];

const verdictOf = (i: SelItem): string | null => {
  const v = i.verdict?.verdict ?? i.verdict?.label;
  return v ? String(v).toUpperCase() : null;
};

/** Applies FEATURE_RULES. A verdict with no qualifying incident is absent (no fallback pick). */
export function selectFeatured<I extends SelItem, R extends SelRow>(items: I[], rows: R[]): { verdict: string; rule: string; item: I; row: R }[] {
  const held = [...items].filter((i) => (i.card?.split ?? i.verdict?.pool) === "heldout").sort((a, b) => a.id.localeCompare(b.id));
  const out: { verdict: string; rule: string; item: I; row: R }[] = [];
  for (const rule of FEATURE_RULES) {
    for (const it of held) {
      if (verdictOf(it) !== rule.verdict) continue;
      const cid = it.verdict?.card_id ?? it.card?.id;
      const row = rows.find((r) => r.id === cid);
      if (row && rule.rowOk(row)) { out.push({ verdict: rule.verdict, rule: rule.text, item: it, row }); break; }
    }
  }
  return out;
}
