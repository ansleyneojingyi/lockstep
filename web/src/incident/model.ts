// IncidentModel: everything the Incident Scrubber draws, derived from one incident's evidence files.
// Pure (no DOM, no fetch). Inputs: events.json, verdict.json, card.json, log.jsonl (MODE + CLAMP records),
// the CI row for the card, and the pose-file frame counts. Nothing here is invented: where a file is silent
// the field is null and the UI says so.
import type { CiRow, IncidentEvent, LogRecord } from "../data";

export type CoreMode = "BOOT" | "HOLD" | "POLICY" | "HELP" | "HUMAN" | string;
export interface Span { from: number; to: number }
export interface ModeSpan extends Span { mode: CoreMode; clamps: number }
export type BeatKey = "ask" | "hold" | "takeover" | "fork" | "test";
export interface Beat { key: BeatKey; label: string; tick: number | null }
export interface ForkStats { k: number; K: number }

export interface IncidentModel {
  id: string;
  /** first and last tick on the shared axis (sim ticks) */
  t0: number; t1: number;
  /** last tick of the recorded episode (real arm); after it the real arm holds its final pose */
  realEnd: number;
  ghostStart: number | null; ghostEnd: number | null;
  askTick: number | null; askScore: number | null;
  modes: ModeSpan[];
  clamps: number[];
  /** ticks where the core entered HELP (all asks in the episode); `askTick` is this incident's own */
  asks: number[];
  operator: (Span & { by: string | null; label: string; resolution: string | null }) | null;
  helpWindow: Span | null;
  fork: { alone: ForkStats | null; help: ForkStats | null };
  ghost: { success: boolean | null; reason: string | null };
  episode: { success: boolean | null; reason: string | null };
  verdict: string | null; reason: string | null;
  cardId: string | null;
  gate: CiRow | null;
  beats: Beat[];
}

export interface ModelInput {
  id: string; events: IncidentEvent[]; verdict: any; card: any; log: LogRecord[]; gate: CiRow | null;
  realFrames: number; ghostFrames: number;
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

export function human(s: string | null | undefined): string {
  return String(s ?? "").replace(/_/g, " ").toLowerCase();
}

/** "oracle" is a scripted operator in evaluation; anything else is named as the file names it. */
export function operatorLabel(by: string | null): string {
  if (!by) return "Operator";
  if (by.toLowerCase() === "oracle") return "Scripted operator (oracle)";
  return `Operator "${by}"`;
}

export function buildIncidentModel(inp: ModelInput): IncidentModel {
  const v = inp.verdict ?? {};
  const evs = [...inp.events].sort((a, b) => a.tick - b.tick);
  const f0 = num(v.frame0_tick) ?? num(evs.find((e) => num(e.detail?.frame0_tick) !== null)?.detail?.frame0_tick) ?? 0;
  const realEnd = f0 + Math.max(0, inp.realFrames - 1);
  const ghostStart = num(v.ghost_start_tick) ?? num(evs.find((e) => e.type === "FORK")?.detail?.ghost_start_tick) ?? num(evs.find((e) => e.type === "FORK")?.tick);
  // ghost end: from the pose file length (ghost frames start at ghost_start_tick); cross-checked against
  // verdict.ghost_outcome.end_tick by tools/verify.py, so either gives the same tick on real evidence
  const ghostEndFile = ghostStart !== null && inp.ghostFrames > 0 ? ghostStart + inp.ghostFrames - 1 : null;
  const ghostEnd = ghostEndFile ?? num(v.ghost_outcome?.end_tick);
  const t1 = Math.max(realEnd, ghostEnd ?? realEnd);

  const helpEv = evs.find((e) => e.type === "HELP");
  const askTick = num(v.ask_tick) ?? helpEv?.tick ?? null;
  const askScore = num(helpEv?.detail?.score_w);

  // core modes from log.jsonl MODE records (seq order); consecutive records of one mode are merged
  const modeRecs = inp.log.filter((r) => r.kind === "MODE" && typeof r.tick === "number")
    .sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0) || a.tick - b.tick);
  const clamps = inp.log.filter((r) => r.kind === "CLAMP" && typeof r.tick === "number").map((r) => r.tick);
  const modes: ModeSpan[] = [];
  for (const r of modeRecs) {
    const m = String(r.decision?.to ?? r.mode ?? "");
    if (!m || r.tick > realEnd) continue;
    const last = modes[modes.length - 1];
    if (last && last.mode === m) continue;
    if (last) last.to = r.tick;
    modes.push({ mode: m, from: r.tick, to: realEnd, clamps: 0 });
  }
  for (const s of modes) s.clamps = clamps.filter((t) => t >= s.from && (t < s.to || (s.to === realEnd && t <= s.to))).length;
  const asks = modes.filter((s) => s.mode === "HELP").map((s) => s.from);

  const helpSpan = askTick !== null ? modes.find((s) => s.mode === "HELP" && s.from <= askTick && askTick <= Math.max(s.from, s.to)) : undefined;
  const helpWindow = helpSpan ? { from: helpSpan.from, to: helpSpan.to } : null;

  const tk = evs.find((e) => e.type === "TAKEOVER" && (askTick === null || e.tick >= askTick));
  let operator: IncidentModel["operator"] = null;
  if (tk) {
    const by = typeof tk.detail?.by === "string" ? tk.detail.by : null;
    const resume = evs.find((e) => e.type === "RESUME" && e.tick >= tk.tick);
    const leaveHuman = modes.find((s) => s.from > tk.tick && s.mode !== "HUMAN");
    const to = resume?.tick ?? leaveHuman?.from ?? realEnd;
    operator = { from: tk.tick, to, by, label: operatorLabel(by),
      resolution: typeof resume?.detail?.resolution === "string" ? resume.detail.resolution : resume ? "RESUME" : null };
  }

  const fs = (o: any): ForkStats | null => (o && typeof o.k_success === "number" && typeof o.K === "number" ? { k: o.k_success, K: o.K } : null);
  const verdict = typeof v.verdict === "string" ? v.verdict.toUpperCase() : null;
  const model: IncidentModel = {
    id: inp.id, t0: f0, t1, realEnd, ghostStart, ghostEnd, askTick, askScore, modes, clamps, asks, operator, helpWindow,
    fork: { alone: fs(v.fork?.alone), help: fs(v.fork?.help) },
    ghost: { success: typeof v.ghost_outcome?.success === "boolean" ? v.ghost_outcome.success : null, reason: v.ghost_outcome?.reason ?? null },
    episode: { success: typeof v.episode_outcome?.success === "boolean" ? v.episode_outcome.success : null, reason: v.episode_outcome?.reason ?? null },
    verdict, reason: typeof v.reason === "string" ? v.reason : null,
    cardId: v.card_id ?? inp.card?.id ?? null,
    gate: inp.gate,
    beats: [],
  };
  model.beats = [
    { key: "ask", label: "Ask", tick: askTick },
    { key: "hold", label: "Hold", tick: helpWindow?.from ?? askTick },
    { key: "takeover", label: "Take over", tick: operator?.from ?? null },
    { key: "fork", label: "Fork", tick: ghostEnd },
    { key: "test", label: "Test", tick: t1 },
  ];
  return model;
}

export function modeAt(m: IncidentModel, t: number): CoreMode | null {
  if (t > m.realEnd) return null;
  let cur: CoreMode | null = null;
  for (const s of m.modes) { if (s.from <= t) cur = s.mode; else break; }
  return cur;
}

export function isHeld(m: IncidentModel, t: number): boolean {
  const md = modeAt(m, t);
  return md === "HOLD" || md === "HELP";
}

export function gateSentence(m: IncidentModel): string {
  const id = m.cardId ? m.cardId.replace(/^sha256:/, "").slice(0, 12) : null;
  const g = m.gate;
  if (!g || !g.v1 || !g.v2) return id ? `Saved as card ${id}. It has no row in the v1 vs v2 comparison.` : "No scenario card recorded.";
  const kn = `v1 ${g.v1.k}/${g.v1.n}, v2 ${g.v2.k}/${g.v2.n}`;
  const tail: Record<string, string> = {
    still_failing: "Still failing, so it stays in the gate as a regression test.",
    fixed: "Fixed by v2 under the gate's rule.",
    regressed: "Regressed in v2: the gate would block this release.",
    unchanged: "Unchanged under the gate's rule.",
  };
  return `Saved as card ${id}: ${kn}. ${tail[g.verdict] ?? `Gate label: ${human(g.verdict)}.`}`;
}

export function verdictSentence(m: IncidentModel): string {
  const parts: string[] = [];
  if (m.fork.alone) parts.push(`alone ${m.fork.alone.k}/${m.fork.alone.K} forks succeeded`);
  if (m.fork.help) parts.push(`with help ${m.fork.help.k}/${m.fork.help.K}`);
  return `Verdict ${human(m.verdict ?? "none").toUpperCase()}${parts.length ? `: ${parts.join(", ")}` : ""}.`;
}

/** One live sentence for the playhead. Returns a stable `key` so the caption only re-announces on beat changes. */
export function captionAt(m: IncidentModel, t: number): { key: string; text: string } {
  const md = modeAt(m, t);
  if (m.ghostEnd !== null && t >= m.ghostEnd && t >= m.realEnd) {
    const g = m.ghost.success === null ? "" : m.ghost.success ? " The ghost succeeds." : ` The ghost fails: ${human(m.ghost.reason)}.`;
    return { key: "end", text: `Fork: from tick ${m.ghostStart}, nobody answers.${g} ${verdictSentence(m)} ${gateSentence(m)}` };
  }
  if (t > m.realEnd) {
    return { key: "real-over", text: `The recorded episode ended at tick ${m.realEnd} (${human(m.episode.reason)}). The ghost keeps running alone, to tick ${m.ghostEnd}.` };
  }
  if (m.operator && t >= m.operator.from && t < m.operator.to) {
    return { key: "op", text: `Tick ${m.operator.from}: ${m.operator.label.replace(/^./, (c) => c.toLowerCase())} takes over. The core is in ${md ?? "?"} mode.` };
  }
  if (m.askTick !== null && t >= m.askTick && md === "HELP" && m.helpWindow && t <= m.helpWindow.to) {
    const sc = m.askScore !== null ? ` (windowed ensemble score ${m.askScore.toFixed(2)})` : "";
    return { key: "ask", text: `Tick ${m.askTick}: the policy asks for help${sc}. The safety core enters HELP; the arm is held. From here the ghost forks: nobody answers.` };
  }
  const later = m.askTick !== null && t > m.askTick && (md === "HELP" || md === "HUMAN") && !(m.operator && t < m.operator.to);
  if (later) {
    const span = [...m.modes].reverse().find((s) => s.from <= t);
    return { key: `later-${span?.from}`, text: `Tick ${span?.from}: core mode ${md} for a later ask in the same episode; that ask is scored as its own incident.` };
  }
  if (m.operator && t >= m.operator.to) {
    return { key: `after-${md}`, text: `Tick ${m.operator.to}: the operator ${m.operator.resolution ? `resolves (${m.operator.resolution})` : "hands back"}. Core mode ${md ?? "?"}.` };
  }
  if (md === "HELP") return { key: `help-${t >= (m.askTick ?? Infinity)}`, text: "The safety core is in HELP: the arm is held." };
  if (md === "POLICY") return { key: "policy", text: "The learned policy drives the arm; the safety core is in POLICY mode." };
  return { key: `m-${md}`, text: `The safety core is in ${md ?? "no recorded"} mode; the arm holds its position.` };
}
