// Small DOM helpers + shared UI pieces (chips, empty state, env tag, fork mark).

export function esc(s: unknown): string {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

export type Tone = "ok" | "bad" | "review" | "flat" | "help" | "ghost";

const ICON: Record<Tone, string> = {
  ok: '<path d="M2 6.5 5 9.5 10 3" fill="none" stroke="currentColor" stroke-width="2"/>',
  bad: '<path d="M3 3l6 6M9 3 3 9" stroke="currentColor" stroke-width="2"/>',
  review: '<path d="M6 1 11 6 6 11 1 6Z" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="6" cy="6" r="1.3" fill="currentColor"/>',
  flat: '<path d="M2 6h8" stroke="currentColor" stroke-width="2"/>',
  help: '<path d="M6 1.5 11 10.5H1Z" fill="currentColor"/>',
  ghost: '<circle cx="6" cy="6" r="4.2" fill="none" stroke="currentColor" stroke-width="1.6" stroke-dasharray="2 1.6"/>',
};

export function chip(label: string, tone: Tone): string {
  return `<span class="chip" data-tone="${tone}"><svg viewBox="0 0 12 12" aria-hidden="true">${ICON[tone]}</svg>${esc(label)}</span>`;
}

const VERDICT_TONE: Record<string, Tone> = {
  JUSTIFIED: "ok", UNNECESSARY: "bad", TOO_LATE: "bad", AMBIGUOUS: "review",
  FIXED: "ok", REGRESSED: "bad", UNCHANGED: "flat", STILL_FAILING: "bad",
  PASS: "ok", FAIL: "bad", INVALID: "review", NEEDS_REVIEW: "review", SKIP: "flat",
};

export function verdictChip(v: string | null | undefined): string {
  if (!v) return chip("No verdict", "flat");
  const key = v.toUpperCase().replace(/[\s-]+/g, "_");
  return chip(key.replace(/_/g, " ").toLowerCase().replace(/^./, (c) => c.toUpperCase()), VERDICT_TONE[key] ?? "flat");
}

export function toneOf(v: string): Tone {
  return VERDICT_TONE[v.toUpperCase().replace(/[\s-]+/g, "_")] ?? "flat";
}

export function envTag(env: string | undefined): string {
  return `<span class="env" title="${env === "QNX" ? "Recorded on the QNX 8.0 target (x86_64 guest in QEMU)" : "Computed on the host build (simulation)"}">[${esc(env ?? "HOST")}]</span>`;
}

export function emptyState(title: string, body: string, cmd = "make evidence"): string {
  return `<section class="empty" role="status">
    <h2>${esc(title)}</h2>
    <p class="muted">${body}</p>
    <pre><code>${esc(cmd)}\ncd web &amp;&amp; ./build.sh</code></pre>
  </section>`;
}

/** The Lockstep mark: two bars on a 24-unit grid. The top bar is what happened; the bottom bar runs with it in
 *  lockstep up to the ask, then continues as the ghost (ice, translucent): the future where nobody answered. */
export function lockMark(cls = ""): string {
  return `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">
    <rect x="3" y="4.5" width="18" height="6" rx="1.4" fill="var(--ink)"/>
    <rect x="3" y="13.5" width="18" height="6" rx="1.4" fill="var(--ice)" opacity=".4"/>
    <rect x="3" y="13.5" width="8.5" height="6" rx="1.4" fill="var(--ink)"/>
  </svg>`;
}

export function setTitle(t: string): void {
  document.title = t ? `${t} · Lockstep` : "Lockstep: Ask. Fork. Test.";
}

/** One observed outcome of a fault-matrix row as a short readable phrase; the raw string stays in the title.
 *  "status=-1 reason=LIMIT_POS expected=LIMIT_POS" -> "rejected: LIMIT_POS"; "HOLD/BUS_FAULT" -> "HOLD, BUS_FAULT". */
export function observedPhrase(raw: string): string {
  const kv: Record<string, string> = {};
  for (const m of raw.matchAll(/(\w+)=(\S+)/g)) kv[m[1]] = m[2];
  const floods = raw.match(/^(\d+) floods/);
  if (floods) {
    return `${floods[1]} floods ${kv.rejected === "yes" ? "rejected" : "not rejected"} (${kv.last_reason ?? "?"})${kv.newest_help_still_held === "yes" ? ", newest HELP still held" : ""}`;
  }
  if (kv.reason) return `${kv.status && kv.status !== "0" ? "rejected" : "accepted"}: ${kv.reason}`;
  if (kv.act_on_ghost || kv.connect_cmd) {
    return Object.entries(kv).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v.replace(/_/g, " ").toLowerCase()}`).join("; ");
  }
  const slash = raw.match(/^([A-Z_]+)\/([A-Z_]+)$/);
  if (slash) return slash[2] === "OK" ? slash[1] : `${slash[1]}, ${slash[2]}`;
  return raw;
}

/** Observed outcomes (a {value: count} map or a [{value, count}] list) as chips with counts.
 *  `expected` (optional) marks each outcome as matching or not. */
export function observedCell(obs: unknown, total?: number, passed?: number): string {
  let items: [string, number][] = [];
  if (Array.isArray(obs)) items = obs.map((o: any) => typeof o === "object" && o ? [String(o.value), Number(o.count)] : [String(o), NaN]);
  else if (obs && typeof obs === "object") items = Object.entries(obs as Record<string, unknown>).map(([v, c]) => [v, Number(c)]);
  else if (obs != null) items = [[String(obs), NaN]];
  if (!items.length) return "—";
  const allPass = typeof total === "number" && passed === total;
  return `<span class="obs">${items.map(([v, c]) => `<span class="obs-item" title="${esc(v)}">${chip(observedPhrase(v), allPass ? "ok" : "flat")}${Number.isFinite(c) ? `<span class="obs-n mono">×${c}</span>` : ""}</span>`).join("")}</span>`;
}

/** One icon per beat, shared by the beat strip, the lane labels and the scrubber's beat buttons. */
export type BeatIcon = "ask" | "hold" | "takeover" | "fork" | "test" | "policy" | "verdict";
const BEAT_SVG: Record<BeatIcon, string> = {
  ask: '<path d="M8 2 14.5 13.5H1.5Z" fill="var(--amber)"/>',
  hold: '<rect x="2" y="2" width="12" height="12" rx="2" fill="none" stroke="var(--amber)" stroke-width="1.6"/><path d="M2 10 10 2M6 14 14 6" stroke="var(--amber)" stroke-width="1.4"/>',
  takeover: '<path d="M8 1.5 14.5 8 8 14.5 1.5 8Z" fill="var(--operator)"/>',
  fork: '<path d="M1 8h5c3 0 4-4 9-4" fill="none" stroke="var(--bone)" stroke-width="1.8" stroke-linecap="round"/><path d="M6 8c3 0 4 4 9 4" fill="none" stroke="var(--ice)" stroke-width="1.8" stroke-linecap="round" stroke-dasharray="2.2 2"/>',
  test: '<rect x="2.5" y="1.5" width="11" height="13" rx="1.5" fill="none" stroke="var(--ink)" stroke-width="1.5"/><path d="M5 8.2 7.2 10.4 11 5.8" fill="none" stroke="var(--ink)" stroke-width="1.6"/>',
  policy: '<path d="M1.5 8h13" stroke="var(--bone)" stroke-width="3" stroke-linecap="round"/>',
  verdict: '<circle cx="8" cy="8" r="6" fill="none" stroke="var(--ink)" stroke-width="1.6"/><circle cx="8" cy="8" r="2.4" fill="var(--ink)"/>',
};
export function beatIcon(k: BeatIcon): string {
  return `<svg class="bi" viewBox="0 0 16 16" aria-hidden="true">${BEAT_SVG[k]}</svg>`;
}

/** Provenance chip. [HOST] = host build (simulation); [QNX] = the QNX 8.0 target in QEMU. */
export function envChip(env: string | undefined, extra = ""): string {
  const e = String(env ?? "HOST").toUpperCase();
  const title = e === "QNX" ? "Recorded on the QNX 8.0 target (x86_64 guest in QEMU)" : "Computed on the host build (simulation)";
  return `<span class="envc" data-env="${esc(e)}" title="${esc(extra ? `${title}. ${extra}` : title)}">[${esc(e)}]</span>`;
}
