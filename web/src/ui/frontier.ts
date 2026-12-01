// Asks-vs-rescues frontier chart. Renders only when getFrontier() finds a staged file; no placeholder data.
import type { Frontier, Headline } from "../data";
import { envChip, esc } from "./ui";

/** Series styles: the recoverability gate is the bright line, the clock a dashed bone line, single detectors dim dots. */
const STYLE: Record<string, { c: string; dash?: string; r: number; w: number }> = {
  gate_curve: { c: "var(--ink)", r: 4.5, w: 2.4 },
  clock_curve: { c: "var(--bone)", dash: "5 4", r: 3, w: 1.6 },
  detector: { c: "var(--ink-2)", r: 3, w: 1 },
  never: { c: "var(--ink-2)", r: 4, w: 1 },
};
const style = (k: string) => STYLE[k] ?? { c: "var(--ink-2)", r: 3, w: 1.4 };

export function frontierChart(f: Frontier): string {
  const all = f.series.flatMap((s) => s.points);
  const xs = all.map((p) => p.x), ys = all.flatMap((p) => [p.y, ...(p.ci ?? [])]);
  const x0 = Math.min(0, ...xs), x1 = Math.max(...xs) || 1, y0 = Math.min(0, ...ys), y1 = Math.max(...ys) || 1;
  const W = 640, H = 300, L = 48, B = 36, T = 12, R = 12;
  const X = (x: number) => L + ((x - x0) / (x1 - x0 || 1)) * (W - L - R);
  const Y = (y: number) => H - B - ((y - y0) / (y1 - y0 || 1)) * (H - B - T);
  const ticks = (a: number, b: number) => Array.from({ length: 5 }, (_, i) => a + ((b - a) * i) / 4);
  const fmt = (v: number) => (Math.abs(v) >= 10 || Number.isInteger(v) ? v.toFixed(0) : v.toFixed(2));
  const grid = ticks(y0, y1).map((v) => `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" class="fr-grid"/><text x="${L - 6}" y="${Y(v) + 4}" class="fr-ax" text-anchor="end">${fmt(v)}</text>`).join("")
    + ticks(x0, x1).map((v) => `<text x="${X(v)}" y="${H - B + 16}" class="fr-ax" text-anchor="middle">${fmt(v)}</text>`).join("");
  const series = f.series.map((s) => {
    const pts = [...s.points].sort((a, b) => a.x - b.x);
    const st = style(s.key), c = st.c;
    const path = s.line ? `<path d="${pts.map((p, k) => `${k ? "L" : "M"}${X(p.x).toFixed(1)} ${Y(p.y).toFixed(1)}`).join("")}" fill="none" stroke="${c}" stroke-width="${st.w}" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""}/>` : "";
    return `<g>${path}
      ${pts.map((p) => `${p.ci ? `<line x1="${X(p.x)}" x2="${X(p.x)}" y1="${Y(p.ci[0])}" y2="${Y(p.ci[1])}" stroke="${c}" opacity=".5"/>` : ""}<circle cx="${X(p.x)}" cy="${Y(p.y)}" r="${p.highlight ? st.r + 2 : st.r}" fill="${p.highlight ? "var(--fathom)" : c}" stroke="${c}" stroke-width="2"><title>${esc(`${s.name} ${p.label}: ${p.x}, ${p.y}`)}</title></circle>`).join("")}</g>`;
  }).join("");
  return `<figure class="frontier" data-src="evidence/${esc(f.file)}">
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(`${f.yLabel} against ${f.xLabel} for ${f.series.map((s) => s.name).join(", ")}`)}">${grid}${series}
      <text x="${W - R}" y="${H - 4}" class="fr-ax" text-anchor="end">${esc(f.xLabel)}</text>
      <text x="${L}" y="${T}" class="fr-ax">${esc(f.yLabel)}</text></svg>
    <figcaption>${f.series.map((s) => `<span><i style="background:${style(s.key).c}"></i>${esc(s.name)}</span>`).join("")}${f.series.some((s) => s.points.some((p) => p.highlight)) ? `<span>hollow ring: α 0.10, the pre-registered primary</span>` : ""} ${envChip(f.env)} <span class="mono">evidence/${esc(f.file)}</span>${f.note ? ` <span class="muted">${esc(f.note)}</span>` : ""}</figcaption>
  </figure>`;
}

/** A summary-style value as text: number, string, bool, [lo, hi], {k,n,rate,wilson95} or {b,c,p_exact}. */
export function fmtValue(v: unknown): string {
  const n = (x: unknown) => (typeof x === "number" ? (Number.isInteger(x) ? String(x) : Math.abs(x) < 1e-3 && x !== 0 ? x.toExponential(1) : x.toFixed(3).replace(/0+$/, "").replace(/\.$/, "")) : String(x));
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (Array.isArray(v)) return `[${v.map(n).join(", ")}]`;
  if (v && typeof v === "object") {
    const o = v as Record<string, unknown>;
    if (typeof o.k === "number" && typeof o.n === "number") return `${o.k}/${o.n}`;
    if (typeof o.p_exact === "number") return `p ${n(o.p_exact)} (b ${n(o.b)}, c ${n(o.c)})`;
    return JSON.stringify(v);
  }
  return n(v);
}

/** Recoverability-gate headline entries, each with its own label, env tag and source file (from the evidence). */
/** Plain-language labels for the recoverability-gate entries a judge sees first. The evidence file keeps its exact
 *  labels (they name the pre-registration fields); `All … results` below the short list still shows those. */
const RG_PLAIN: Record<string, string> = {
  rg_claim: "Verdict by the rule we wrote down first",
  rg_beats_clock: "Beats the clock (wins per ask and keeps the clock's rescues)",
  rg_gate_net_rescue_per_ask: "Primary gate (alpha 0.10): net rescues per ask, fresh test episodes",
  rg_clock_net_rescue_per_ask: "Fixed clock at the same deadline: net rescues per ask, fresh test episodes",
  rg_diff_net_ci95: "Gate minus clock, net rescues per ask (95% interval)",
  rg_guard_ratio_ci95: "Gate's rescues as a share of the clock's (95% interval; needs a lower end of at least 0.85)",
  rg_guard_holds: "Keeps at least 85% of the clock's rescues",
  rg_asks_saved: "Asks saved compared with the clock",
  rg_rescues_lost: "Rescues lost: episodes the clock rescued where the gate vetoed the ask",
  rg_needs_reset: "Asks the gate vetoed as unrecoverable (logged as NEEDS_RESET incidents)",
  rg_breakeven_c_ask: "Break-even cost of one ask: above it, the gate is cheaper overall",
};
/** Same idea for values: internal ids in a verdict sentence become words. */
const plainValue = (s: string) => s.replace(/\bgate_a10\b/g, "The primary gate").replace(/\bgate_a05\b/g, "The secondary gate")
  .replace(/net rescue per ask CI > 0/g, "its 95% interval is above zero");

export function recgateList(rg: { file: string; env: string; note: string | null; entries: Headline[] }, only?: string[]): string {
  const list = only ? only.map((id) => rg.entries.find((e) => e.id === id)).filter((e): e is Headline => !!e) : rg.entries;
  const plain = !!only;
  return `<ul class="rg-list" role="list">${(list.length ? list : rg.entries).map((e) => {
    const v = plain ? plainValue(fmtValue(e.value)) : fmtValue(e.value);
    const l = plain && e.id ? RG_PLAIN[e.id] ?? e.label : e.label;
    return `
    <li data-src="${esc(e.source?.file ?? `evidence/${rg.file}`)}"${String(v).length > 24 ? ' class="long"' : ""}><span class="rg-v mono">${esc(v)}</span>
      <span class="rg-l">${esc(l)}</span>${envChip(e.env ?? rg.env)}</li>`;
  }).join("")}</ul>
    ${rg.note ? `<p class="src-line">${esc(rg.note)}</p>` : ""}<p class="src-line">Source: <span class="mono">evidence/${esc(rg.file)}</span>${plain ? " (exact labels in the full list)" : ""}</p>`;
}
