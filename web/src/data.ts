// Data access. Everything the site shows comes from web/public/generated/, staged by
// render/web_assets.py from evidence/. No numbers are defined in this codebase.

import { selectFeatured } from "./incident/select";

export const BASE = import.meta.env.BASE_URL;
export const DATA = `${BASE}generated/data/`;
export const MODEL = `${BASE}generated/model/`;

export type Env = "HOST" | "QNX" | string;

export interface IncidentItem {
  id: string;
  files: string[];
  card?: Record<string, any> | null;
  verdict?: Record<string, any> | null;
  media: { overlay?: string; split?: string; hero?: string; poster?: string; render?: string };
}

export interface Manifest {
  schema: string;
  fixture: boolean;
  evidence_present: boolean;
  files: Record<string, { sha256: string; bytes: number }>;
  incidents: IncidentItem[];
  summary?: string | null;
  ci?: string | null;
  detectors?: string | null;
  faults?: string | null;
  bodies?: string | null;
  qnx_runs?: string[];
}

const cache = new Map<string, Promise<any>>();

export function getJSON<T = any>(path: string): Promise<T> {
  if (!cache.has(path)) {
    cache.set(
      path,
      fetch(path).then((r) => {
        if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
        return r.json();
      }),
    );
  }
  return cache.get(path)!;
}

export async function getManifest(): Promise<Manifest | null> {
  try {
    return await getJSON<Manifest>(`${DATA}manifest.json`);
  } catch {
    return null; // site built without `npm run prepare-data`
  }
}

export async function getF32(path: string): Promise<Float32Array> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  const buf = await r.arrayBuffer();
  // §9 files are little-endian float32; every browser we target is little-endian, but be explicit.
  const dv = new DataView(buf);
  const out = new Float32Array(buf.byteLength / 4);
  for (let i = 0; i < out.length; i++) out[i] = dv.getFloat32(i * 4, true);
  return out;
}

export function verdictOf(item: IncidentItem): string | null {
  const v = item.verdict?.verdict ?? item.verdict?.label;
  return v ? String(v).toUpperCase() : null;
}

export function nameOf(item: IncidentItem): string {
  return item.card?.name ?? `Incident ${item.id}`;
}

// ---------------- summary.json ----------------
export interface Headline { id?: string; label: string; value: number | string; unit?: string; env: Env; source?: { file?: string } }

export function headlines(summary: any): Headline[] {
  const h = summary?.headline ?? summary?.headlines;
  return Array.isArray(h) ? h.filter((x) => x && x.label !== undefined && x.value !== undefined) : [];
}

// ---------------- statistics helpers (derived, never invented) ----------------
/** 95% Wilson score interval for k successes out of n (same formula as tools/verify.py). */
export function wilson(k: number, n: number, z = 1.959963984540054): [number, number] {
  if (n <= 0) return [0, 1];
  const p = k / n;
  const d = 1 + (z * z) / n;
  const c = (p + (z * z) / (2 * n)) / d;
  const h = (z * Math.sqrt((p * (1 - p)) / n + (z * z) / (4 * n * n))) / d;
  return [Math.max(0, c - h), Math.min(1, c + h)];
}

// ---------------- ci/v1_vs_v2.json ----------------
export interface Arm { k: number; n: number; ci: [number, number]; ciDerived: boolean }
export interface CiRow {
  id: string;
  name: string;
  split?: string;
  verdict: string; // fixed | regressed | unchanged | still_failing | ...
  v1: Arm | null;
  v2: Arm | null;
  p?: number;
  seeds?: { seed: string | number; v1: boolean | null; v2: boolean | null }[];
  raw: any;
}

function arm(o: any, flat: any, tag: string): Arm | null {
  const src = o ?? {};
  const k = src.k ?? flat?.[`k_${tag}`] ?? flat?.[`${tag}_k`];
  const n = src.n ?? flat?.[`n_${tag}`] ?? flat?.[`${tag}_n`];
  if (typeof k !== "number" || typeof n !== "number") return null;
  const w = src.wilson95 ?? src.ci95 ?? flat?.[`wilson95_${tag}`];
  if (Array.isArray(w) && w.length === 2) return { k, n, ci: [w[0], w[1]], ciDerived: false };
  return { k, n, ci: wilson(k, n), ciDerived: true };
}

export function ciRows(doc: any): CiRow[] {
  const list = Array.isArray(doc) ? doc : doc?.cards ?? doc?.rows ?? [];
  return (list as any[]).map((c, i) => {
    const seedsRaw = c.seeds ?? c.per_seed;
    let seeds: CiRow["seeds"];
    if (Array.isArray(seedsRaw)) {
      seeds = seedsRaw.map((s: any, j: number) => ({
        seed: s.seed ?? j,
        v1: typeof s.v1 === "boolean" ? s.v1 : s.v1?.success ?? null,
        v2: typeof s.v2 === "boolean" ? s.v2 : s.v2?.success ?? null,
      }));
    }
    const mc = c.mcnemar ?? c.McNemar ?? {};
    return {
      id: String(c.card_id ?? c.id ?? i),
      name: String(c.name ?? c.card_name ?? c.card_id ?? `card ${i + 1}`),
      split: c.split,
      verdict: String(c.verdict ?? "unknown").toLowerCase(),
      v1: arm(c.v1, c, "v1"),
      v2: arm(c.v2, c, "v2"),
      p: typeof mc.p_exact === "number" ? mc.p_exact : typeof c.p_exact === "number" ? c.p_exact : undefined,
      seeds,
      raw: c,
    };
  });
}

export function gateOf(doc: any): { verdict: string | null; reason?: string } {
  const g = doc?.gate ?? doc?.release_gate;
  if (!g) return { verdict: null };
  if (typeof g === "string") return { verdict: g.toUpperCase() };
  return { verdict: g.verdict ? String(g.verdict).toUpperCase() : null, reason: g.reason };
}

// ---------------- generic table rows (detectors, faults) ----------------
export function rowsOf(doc: any, keys: string[]): any[] {
  if (Array.isArray(doc)) return doc;
  for (const k of keys) if (Array.isArray(doc?.[k])) return doc[k];
  if (doc && typeof doc === "object") {
    // {name: {...}} map form
    return Object.entries(doc)
      .filter(([, v]) => v && typeof v === "object" && !Array.isArray(v))
      .map(([k, v]) => ({ name: k, ...(v as object) }));
  }
  return [];
}

export function fmt(v: unknown, digits = 3): string {
  if (typeof v === "number") {
    if (Number.isInteger(v)) return String(v);
    return v.toFixed(digits).replace(/0+$/, "").replace(/\.$/, "");
  }
  if (v === null || v === undefined) return "—";
  if (Array.isArray(v)) return v.map((x) => fmt(x, digits)).join(", ");
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

// ---------------- summary values by id (same formatting as tools/render_devpost.py) ----------------
export type SummaryIndex = Record<string, Headline>;

export function summaryIndex(summary: any): SummaryIndex {
  const out: SummaryIndex = {};
  for (const h of headlines(summary)) if (h.id) out[h.id] = h;
  return out;
}

function num(v: unknown): string {
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "number") {
    if (Number.isInteger(v)) return String(v);
    if (v !== 0 && Math.abs(v) < 1e-3) return v.toExponential(1).replace(/e([+-])(\d)$/, "e$10$2");
    return v.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
  }
  return String(v ?? "n/a");
}

/** Value of summary id `id`, formatted like the Devpost renderer; `spec` "pct" or a digit count. Missing -> null. */
export function sv(idx: SummaryIndex, id: string, spec?: string): string | null {
  const h = idx[id];
  if (!h) return null;
  const v = h.value as unknown;
  if (spec === "pct" && typeof v === "number") return `${Math.round(v * 100)}%`;
  if (spec && /^\d$/.test(spec) && typeof v === "number") return v.toFixed(+spec);
  if (Array.isArray(v)) return `[${v.map(num).join(", ")}]`;
  return num(v);
}

// =====================================================================================================
// Typed evidence accessors. Pages read evidence only through these, so new evidence (another detector
// table, a coverage metric, a new QNX lane) is added here once and every section can use it.
// Every accessor resolves to null (never throws) when its file is not staged, and pages render an
// empty state rather than a guess.
// =====================================================================================================

/** True when the manifest lists `rel` (path relative to evidence/). */
export function hasFile(man: Manifest | null, rel: string): boolean {
  return !!man && Object.prototype.hasOwnProperty.call(man.files, rel);
}

/** Any staged evidence JSON by its path under evidence/, or null if it is not in this build. */
export async function getEvidence<T = any>(man: Manifest | null, rel: string): Promise<T | null> {
  if (!hasFile(man, rel)) return null;
  try { return await getJSON<T>(`${DATA}${rel}`); } catch { return null; }
}

/** Newline-delimited JSON (log.jsonl). Unparseable lines are skipped, never invented. */
export async function getJSONL<T = any>(path: string): Promise<T[]> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  const out: T[] = [];
  for (const line of (await r.text()).split("\n")) {
    if (!line.trim()) continue;
    try { out.push(JSON.parse(line)); } catch { /* skip */ }
  }
  return out;
}

export async function getSummaryIndex(man: Manifest | null): Promise<SummaryIndex> {
  if (!man?.summary) return {};
  try { return summaryIndex(await getJSON(`${DATA}${man.summary}`)); } catch { return {}; }
}

/** Raw value of a summary id (number, string, list) or undefined. */
export function sraw(ix: SummaryIndex, id: string): unknown {
  return ix[id]?.value;
}
/** Numeric summary value, or null when missing / not a number. */
export function snum(ix: SummaryIndex, id: string): number | null {
  const v = ix[id]?.value;
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}
/** A two-number interval from a summary id, e.g. a bootstrap CI. */
export function sci(ix: SummaryIndex, id: string): [number, number] | null {
  const v = ix[id]?.value;
  return Array.isArray(v) && v.length === 2 && v.every((x) => typeof x === "number") ? [v[0], v[1]] : null;
}
/** Where a summary id came from (the evidence file), for data-src attributes. */
export function ssrc(ix: SummaryIndex, id: string): string {
  return ix[id]?.source?.file ?? "evidence/summary.json";
}
export function senv(ix: SummaryIndex, id: string): string {
  return String(ix[id]?.env ?? "HOST");
}

// ---------------- bodies.json (pose layout + logical tick rate) ----------------
export interface Bodies { names: string[]; rateHz: number | null }

export async function getBodies(man: Manifest | null): Promise<Bodies | null> {
  if (!man?.bodies) return null;
  try {
    const raw = await getJSON<any>(`${DATA}${man.bodies}`);
    const list = Array.isArray(raw) ? raw : raw.bodies ?? raw.names ?? [];
    return {
      names: list.map((b: any) => (typeof b === "string" ? b : b.name)),
      rateHz: typeof raw?.rate_hz === "number" ? raw.rate_hz : null,
    };
  } catch { return null; }
}

// ---------------- CI ----------------
export interface CiDoc { raw: any; rows: CiRow[]; gate: { verdict: string | null; reason?: string }; env: string }

export async function getCi(man: Manifest | null): Promise<CiDoc | null> {
  if (!man?.ci) return null;
  try {
    const raw = await getJSON(`${DATA}${man.ci}`);
    return { raw, rows: ciRows(raw), gate: gateOf(raw), env: String(raw?.env ?? "HOST") };
  } catch { return null; }
}

export function ciRowForCard(ci: CiDoc | null, cardId: string | undefined | null): CiRow | null {
  if (!ci || !cardId) return null;
  return ci.rows.find((r) => r.id === cardId) ?? null;
}

/** Short card id as the CLI prints it: first 12 hex characters after "sha256:". */
export function shortCard(id: string | undefined | null): string {
  return String(id ?? "").replace(/^sha256:/, "").slice(0, 12);
}

// ---------------- eval/helpiq.json (detector comparison) ----------------
export interface DetectorScore { name: string; value: number | null; ci: [number, number] | null }
export interface HelpIq { env: string; shipped: string | null; shippedDescription: string | null; headlineBudget: number | null;
  budgets: number[]; headline: DetectorScore[]; lowBudget: DetectorScore[] }

export async function getHelpIq(man: Manifest | null): Promise<HelpIq | null> {
  const doc = await getEvidence<any>(man, "eval/helpiq.json");
  const m = doc?.models?.v1;
  if (!m) return null;
  const rows = (xs: any[]): DetectorScore[] => (xs ?? []).map((r) => ({
    name: String(r.name),
    value: typeof r.net_rescue_per_ask === "number" ? r.net_rescue_per_ask : null,
    ci: Array.isArray(r.boot95?.net_rescue_per_ask) ? [r.boot95.net_rescue_per_ask[0], r.boot95.net_rescue_per_ask[1]] : null,
  }));
  return {
    env: String(doc.env ?? "HOST"), shipped: m.selection?.selected ?? null, shippedDescription: m.shipped_description ?? null,
    headlineBudget: typeof m.headline_budget === "number" ? m.headline_budget : null,
    budgets: Array.isArray(m.budgets) ? m.budgets.filter((b: unknown) => typeof b === "number") : [],
    headline: rows(m.headline_test), lowBudget: rows(m.low_budget_test),
  };
}

// ---------------- QNX kernel trace (event ORDER only; never timing) ----------------
export interface TraceEvent { i: number; actor: string; event: string; thread?: number }
export interface QnxTrace { file: string; env: string; events: TraceEvent[]; anchors: Record<string, number>;
  checks: Record<string, boolean>; nTotal: number | null; source: string | null }

export async function getQnxTrace(man: Manifest | null): Promise<QnxTrace | null> {
  const f = Object.keys(man?.files ?? {}).find((x) => /^qnx\/trace_order_[^/]+\.json$/.test(x));
  if (!f) return null;
  const d = await getEvidence<any>(man, f);
  if (!d) return null;
  return {
    file: f, env: String(d.env ?? "QNX"),
    events: (d.events ?? []).filter((e: any) => typeof e?.i === "number").sort((a: TraceEvent, b: TraceEvent) => a.i - b.i),
    anchors: d.anchors ?? {}, checks: d.checks ?? {}, nTotal: typeof d.n_events_total === "number" ? d.n_events_total : null,
    source: typeof d.source === "string" ? d.source : null,
  };
}

// ---------------- incidents ----------------
export interface IncidentEvent { tick: number; type: string; detail?: Record<string, any> }
export interface LogRecord { kind: string; tick: number; seq?: number; mode?: string; reason?: string; decision?: { from?: string; to?: string }; inputs?: Record<string, any> }

export interface IncidentFiles {
  item: IncidentItem; base: string; events: IncidentEvent[]; verdict: any; card: any;
  /** only MODE and CLAMP records are kept: the rest of log.jsonl is not read by the site */
  log: LogRecord[];
}

export function incidentBase(id: string): string {
  return `${DATA}incidents/${encodeURIComponent(id)}/`;
}

export async function getIncidentFiles(man: Manifest | null, id: string): Promise<IncidentFiles | null> {
  const item = man?.incidents.find((i) => i.id === id);
  if (!item) return null;
  const base = incidentBase(id);
  const has = (f: string) => item.files.includes(f);
  const [events, log] = await Promise.all([
    has("events.json") ? getJSON<any>(`${base}events.json`).then((e) => (Array.isArray(e) ? e : e.events ?? [])).catch(() => []) : Promise.resolve([]),
    has("log.jsonl") ? getJSONL<LogRecord>(`${base}log.jsonl`).then((rs) => rs.filter((r) => r.kind === "MODE" || r.kind === "CLAMP")).catch(() => []) : Promise.resolve([]),
  ]);
  return { item, base, events, log, verdict: item.verdict ?? null, card: item.card ?? null };
}

export async function getPoses(item: IncidentItem): Promise<{ real: Float32Array; ghost: Float32Array | null } | null> {
  if (!item.files.includes("real.f32")) return null;
  const base = incidentBase(item.id);
  const [real, ghost] = await Promise.all([
    getF32(`${base}real.f32`),
    item.files.includes("ghost.f32") ? getF32(`${base}ghost.f32`) : Promise.resolve(null),
  ]);
  return { real, ghost };
}

export { FEATURE_RULES } from "./incident/select";
export interface Featured { verdict: string; rule: string; item: IncidentItem; row: CiRow }

/** Applies FEATURE_RULES (src/incident/select.ts) to this build's incidents and CI rows. */
export function featuredIncidents(man: Manifest | null, ci: CiDoc | null): Featured[] {
  if (!man || !ci) return [];
  return selectFeatured(man.incidents, ci.rows);
}

/** "seed 620021, ask 1" — the incident's seed and which ask in the episode it is (ask_index + 1). */
export function incidentTitle(item: IncidentItem): string {
  const seed = item.card?.sim?.seed ?? item.verdict?.seed;
  const m = item.id.match(/-ask(\d+)$/);
  const ask = m ? Number(m[1]) + 1 : null;
  return seed !== undefined ? `Seed ${seed}${ask ? `, ask ${ask}` : ""}` : item.id;
}

// ---------------- slots for evidence other agents are adding (render only when the file is staged) ----------------

/** QNX open image vs secure image, same hostile actions, outcomes only (CONTRACTS §14). evidence/qnx/open_vs_secure.json
 *  is a list of {action, open, secure, open_uid1100, secure_uid1100, source_log}, each column {outcome, errno}. */
export interface Outcome { outcome: string; errno: string }
export interface AblationRow { action: string; cols: Record<string, Outcome | null> }
export const ABLATION_COLS: [string, string][] = [["open", "open image, uid 0"], ["secure", "secure image, uid 0"],
  ["open_uid1100", "open image, uid 1100 (deployed identity)"], ["secure_uid1100", "secure image, uid 1100 (deployed identity)"]];
export async function getOpenVsSecure(man: Manifest | null): Promise<{ file: string; env: string; cols: [string, string][]; rows: AblationRow[] } | null> {
  const f = "qnx/open_vs_secure.json";
  const d = await getEvidence<any>(man, f);
  const list: any[] = Array.isArray(d) ? d : Array.isArray(d?.rows) ? d.rows : [];
  const o = (v: any): Outcome | null => (v && typeof v === "object" ? { outcome: String(v.outcome ?? "?"), errno: String(v.errno ?? "") } : null);
  const rows = list.filter((r) => r && typeof r === "object" && r.action).map((r) => ({
    action: String(r.action), cols: Object.fromEntries(ABLATION_COLS.map(([k]) => [k, o(r[k])])),
  }));
  if (!rows.length) return null;
  const cols = ABLATION_COLS.filter(([k]) => rows.some((r) => r.cols[k]));
  return { file: f, env: "QNX", cols, rows };
}

/** Recoverability-gate headline entries (evidence/recgate_summary.json, same convention as summary.json). */
export async function getRecgateSummary(man: Manifest | null): Promise<{ file: string; env: string; note: string | null; entries: Headline[] } | null> {
  const f = "recgate_summary.json";
  const d = await getEvidence<any>(man, f);
  const entries = Array.isArray(d?.entries) ? d.entries.filter((e: any) => e && e.label !== undefined && e.value !== undefined) : [];
  if (!entries.length) return null;
  return { file: f, env: String(d.env ?? "HOST"), note: typeof d.note === "string" ? d.note : null, entries };
}

/** Asks-vs-rescues frontier (CONTRACTS §13): evidence/frontier.json, points grouped by `series`
 *  ("detector" | "clock_curve" | "gate_curve" | "never"); x = n_asks, y = rescues. */
export interface FrontierPoint { label: string; x: number; y: number; ci?: [number, number] | null; highlight?: boolean }
export interface FrontierSeries { name: string; key: string; points: FrontierPoint[]; line: boolean }
export interface Frontier { file: string; env: string; xLabel: string; yLabel: string; series: FrontierSeries[]; note?: string; episodes?: number; split?: string }

const SERIES_LABEL: Record<string, string> = { detector: "detectors", clock_curve: "clock, by deadline D", gate_curve: "recoverability gate, by α", never: "never ask" };

export async function getFrontier(man: Manifest | null): Promise<Frontier | null> {
  const f = "frontier.json";
  const d = await getEvidence<any>(man, f);
  const pts: any[] = Array.isArray(d?.points) ? d.points : [];
  if (!pts.length) return null;
  const groups = new Map<string, FrontierPoint[]>();
  for (const p of pts) {
    if (typeof p?.n_asks !== "number" || typeof p?.rescues !== "number") continue;
    const k = String(p.series ?? "points");
    const label = [p.name, p.budget !== undefined ? `budget ${p.budget}` : "", p.D !== undefined ? `D ${p.D}` : "", p.alpha !== undefined ? `α ${p.alpha}` : ""].filter(Boolean).join(", ");
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k)!.push({ label, x: p.n_asks, y: p.rescues, highlight: k === "gate_curve" && p.alpha === 0.1 });
  }
  // curves (one detector swept over D or α) are joined; independent detectors are drawn as points only
  const series = [...groups.entries()].map(([k, points]) => ({ name: SERIES_LABEL[k] ?? k.replace(/_/g, " "), key: k, points, line: /_curve$/.test(k) }));
  if (!series.length) return null;
  return { file: f, env: String(d.env ?? "HOST"), xLabel: "asks (n_asks)", yLabel: "rescues", series,
    note: typeof d.note === "string" ? d.note : undefined, episodes: typeof d.episodes === "number" ? d.episodes : undefined,
    split: typeof d.split === "string" ? d.split : undefined };
}

// ---------------- QNX secure lane: one held HELP, from the committed decision log ----------------
export interface DecisionRecord { kind: string; seq: number; tick: number; mode?: string; reason?: string; decision?: Record<string, any>; inputs?: Record<string, any> }
export async function getQnxLane(man: Manifest | null, lane = "x86_64-tcg-secure"): Promise<{ lane: any; log: DecisionRecord[]; dir: string } | null> {
  const dir = `qnx/${lane}`;
  const l = await getEvidence<any>(man, `${dir}/lane.json`);
  if (!l || !hasFile(man, `${dir}/decision_log.jsonl`)) return null;
  try {
    const log = await getJSONL<DecisionRecord>(`${DATA}${dir}/decision_log.jsonl`);
    return { lane: l, log, dir };
  } catch { return null; }
}

// ---------------- thumbnails (scripts/thumbs.mjs) ----------------
/** Rendered stills of incidents, keyed by id. A still is used only while the pose files it was drawn from are the
 *  staged ones (sha256 match), so a thumbnail can never show a recording the evidence no longer contains. */
export async function getThumbs(man: Manifest | null): Promise<Record<string, string>> {
  const d = await getJSON<{ thumbs: Record<string, { real_sha256: string | null; ghost_sha256: string | null }> }>(`${BASE}thumbs/index.json`).catch(() => null);
  const out: Record<string, string> = {};
  for (const [id, t] of Object.entries(d?.thumbs ?? {})) {
    const f = (n: string) => man?.files[`incidents/${id}/${n}`]?.sha256 ?? null;
    if (f("real.f32") && f("real.f32") === t.real_sha256 && f("ghost.f32") === t.ghost_sha256) out[id] = `${BASE}thumbs/${encodeURIComponent(id)}.jpg`;
  }
  return out;
}

// ---------------- live server discovery ----------------
/** Where the live API is, without probing blindly: the live server marks pages it serves (same origin), and a
 *  hosted site can be built with VITE_LIVE_URL. null = no live server known (the page shows how to start one). */
export function liveBase(): string | null {
  if (document.querySelector('meta[name="lockstep-live"][content="same-origin"]')) return location.origin;
  const env = import.meta.env.VITE_LIVE_URL as string | undefined;
  return env ? env.replace(/\/+$/, "") : null;
}
