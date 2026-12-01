// QNX kernel-trace lane: the policy thread's states around one HELP, in kernel EVENT ORDER.
// The x axis is the event's position in the trace ring, never time; QNX timing is never shown on this site.
// Colours match the Safety core lane of the Incident Scrubber: amber = the held HELP (REPLY-blocked), bone = running.
import type { QnxTrace, TraceEvent } from "../data";
import { esc } from "./ui";

const human = (s: string) => s.replace(/^ls:/, "").replace(/_/g, " ");

export function qnxOrderLane(t: QnxTrace): string {
  const evs: TraceEvent[] = t.events;
  if (!evs.length) return "";
  const lo = evs[0].i, hi = evs[evs.length - 1].i + 1;
  const L = 112, W = 940, R = 12;
  const x = (i: number) => L + ((i - lo) / (hi - lo)) * (W - L - R);
  const pol = evs.filter((e) => e.actor === "policy");
  const marks = evs.filter((e) => e.actor !== "policy");
  const held = t.anchors.policy_reply_blocked;
  const segs = pol.map((e, k) => {
    const end = k + 1 < pol.length ? pol[k + 1].i : hi;
    const w = x(end) - x(e.i);
    const isHeld = e.event === "REPLY" && e.i === held;
    return `<rect class="q-${esc(e.event)}${isHeld ? " held" : ""}" x="${x(e.i).toFixed(1)}" y="118" width="${Math.max(1, w - 2).toFixed(1)}" height="30" rx="2"><title>${esc(e.event)} (trace event ${e.i - lo} of this window; ring index ${e.i})</title></rect>
      ${w > 50 ? `<text class="q-ev${isHeld || e.event === "RUNNING" ? " on-held" : ""}" x="${(x(e.i) + 6).toFixed(1)}" y="138">${isHeld ? "REPLY (held)" : esc(e.event)}</text>` : ""}`;
  }).join("");
  const ticks = marks.map((e, k) => {
    const y = 22 + (k % 3) * 24, help = /help/.test(e.event);
    return `<line class="q-tick${help ? " help" : ""}" x1="${x(e.i).toFixed(1)}" x2="${x(e.i).toFixed(1)}" y1="${y + 5}" y2="112"/>
      <text class="q-ev" x="${(x(e.i) + 4).toFixed(1)}" y="${y}">${esc(human(e.event))}</text>`;
  }).join("");
  const idx = evs.map((e) => `<text class="q-idx" x="${x(e.i).toFixed(1)}" y="168">${e.i - lo}</text>`).join("");
  return `<div class="qlane" role="img" aria-label="QNX kernel trace in event order: the policy thread is REPLY-blocked from the help request until the console resolves it, then becomes READY and RUNNING. Event order only, not time.">
    <svg viewBox="0 0 ${W} 178" aria-hidden="true">
      <text class="q-label" x="0" y="54">Lockstep</text><text class="q-label" x="0" y="70">markers</text>
      <text class="q-label" x="0" y="131">policy</text><text class="q-label" x="0" y="147">thread</text>
      <text class="q-label" x="0" y="168">trace event #</text>
      <line class="q-rule" x1="${L}" x2="${W - R}" y1="112" y2="112"/>
      ${ticks}${segs}${idx}
    </svg></div>`;
}

export function qnxLaneKey(): string {
  return `<p class="lane-key"><span><i class="k-held"></i>held reply (REPLY-blocked on rt-core)</span><span><i class="k-run"></i>running</span><span><i class="k-ready"></i>ready</span><span><i class="k-wait"></i>other reply waits</span></p>`;
}

export function traceChecks(t: QnxTrace, chipFn: (l: string, tone: "ok" | "bad") => string): string {
  const e = Object.entries(t.checks);
  if (!e.length) return "";
  return `<ul class="chips" role="list" aria-label="Order checks computed from the trace">${e.map(([k, v]) => `<li>${chipFn(k.replace(/_/g, " "), v ? "ok" : "bad")}</li>`).join("")}</ul>`;
}
