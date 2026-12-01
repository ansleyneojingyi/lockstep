// The Incident Scrubber: one playhead (in sim ticks) drives the three.js replay, six evidence lanes and a live
// caption. Lanes: Policy, Safety core, Operator, Ghost fork, Verdict, Gate card. Each lane is bound to one
// evidence file and tagged [HOST]. The three.js chunk is only fetched when the scrubber nears the viewport.
import { DATA, getBodies, getCi, getIncidentFiles, getPoses, ciRowForCard, shortCard, type Manifest } from "../data";
import { buildIncidentModel, captionAt, gateSentence, human, isHeld, modeAt, type IncidentModel } from "../incident/model";
import { beatIcon, envChip, esc, toneOf, verdictChip, type BeatIcon } from "./ui";
import type { ReplayViewer, Mode } from "../viewer/replay";

export interface ScrubberOpts {
  man: Manifest;
  id: string;
  /** play once from tick 0 when first in view (never with reduced motion) */
  autoplay: boolean;
  /** called once when the playhead first reaches the gate lane (the end) */
  onGate?: (cardId: string | null) => void;
  variant?: "hero" | "page";
}
export interface ScrubberHandle { model: IncidentModel; seek(t: number): void; dispose(): void }

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

const MODE_NOTE: Record<string, string> = {
  BOOT: "booting", HOLD: "holding the latched position", POLICY: "executing policy commands",
  HELP: "holding while the help request is open", HUMAN: "console operator in control",
};

function pct(m: IncidentModel, t: number): number {
  return ((t - m.t0) / Math.max(1, m.t1 - m.t0)) * 100;
}
function seg(m: IncidentModel, from: number, to: number, cls: string, inner = "", attrs = ""): string {
  const l = pct(m, from), w = Math.max(0, pct(m, to) - l);
  return `<span class="sg ${cls}" style="left:${l.toFixed(2)}%;width:${w.toFixed(2)}%" ${attrs}>${inner}</span>`;
}
function mark(m: IncidentModel, t: number, cls: string, title: string): string {
  return `<span class="mk2 ${cls}" style="left:${pct(m, t).toFixed(2)}%" title="${esc(title)}"></span>`;
}
function dots(s: { k: number; K: number } | null, filled: boolean, label: string): string {
  if (!s) return "";
  const n = Math.min(s.K, 24);
  return `<span class="dots" role="img" aria-label="${esc(label)} ${s.k} of ${s.K} forks succeeded"><span class="dots-l">${esc(label)}</span>${
    Array.from({ length: n }, (_, i) => `<i class="${i < s.k ? "on" : ""} ${filled ? "help" : "alone"}"></i>`).join("")}<b class="mono">${s.k}/${s.K}</b></span>`;
}

function lanesHTML(m: IncidentModel, files: string): string {
  const realOver = m.realEnd < m.t1 ? seg(m, m.realEnd, m.t1, "over", `<span>episode ended</span>`) : "";
  // 1 Policy: bone where the core executes policy commands; amber notch at every ask (this incident's ask is large)
  const policy = m.modes.filter((s) => s.mode === "POLICY").map((s) => seg(m, s.from, s.to, "pol")).join("")
    + m.asks.map((t) => mark(m, t, t === m.askTick ? "ask own" : "ask", t === m.askTick ? `This incident's ask, tick ${t}` : `Another ask in the episode, tick ${t}`)).join("") + realOver;
  // 2 Safety core: mode band from log.jsonl MODE records; CLAMP records as ticks
  const core = m.modes.map((s) => {
    const w = pct(m, s.to) - pct(m, s.from);
    return seg(m, s.from, s.to, `md md-${esc(s.mode)}${s.to === s.from ? " instant" : ""}`, w > 11 ? `<span>${esc(s.mode)}</span>` : "",
      `title="${esc(`${s.mode} from tick ${s.from} to ${s.to}: ${MODE_NOTE[s.mode] ?? ""}${s.clamps ? `; ${s.clamps} CLAMP record(s)` : ""}`)}"`);
  }).join("") + m.clamps.map((t) => mark(m, t, "clamp", `CLAMP record, tick ${t}`)).join("") + realOver;
  // 3 Operator
  const op = m.operator
    ? seg(m, m.operator.from, m.operator.to, "op", `<span>${esc(m.operator.by ?? "operator")}</span>`, `title="${esc(`${m.operator.label}: TAKEOVER tick ${m.operator.from} to ${m.operator.resolution ?? "end"} tick ${m.operator.to}`)}"`)
    : `<span class="lane-none">no takeover in this incident</span>`;
  // 4 Ghost fork: dashed ice branch from the fork to the ghost's last frame
  const gh = m.ghostStart !== null && m.ghostEnd !== null
    ? seg(m, m.ghostStart, m.ghostEnd, "gh", `<span>nobody answers</span>`, `title="ghost from tick ${m.ghostStart} to ${m.ghostEnd}"`)
      + `<span class="gh-end ${m.ghost.success ? "ok" : "bad"}" style="left:${pct(m, m.ghostEnd).toFixed(2)}%" title="${esc(m.ghost.success ? "ghost succeeds" : `ghost fails: ${human(m.ghost.reason)}`)}"></span>`
    : `<span class="lane-none">no ghost recorded</span>`;
  // 5 Verdict, 6 Gate card: hidden until the playhead reaches the end of the ghost
  const tone = m.verdict ? toneOf(m.verdict) : "flat";
  const verdict = `<div class="reveal" data-reveal="verdict" data-tone="${tone}">${verdictChip(m.verdict)}${dots(m.fork.alone, false, "alone")}${dots(m.fork.help, true, "help")}</div>
    <span class="lane-wait" data-wait="verdict">waits for the ghost to finish (tick ${m.ghostEnd ?? m.t1})</span>`;
  const g = m.gate;
  const gate = `<div class="reveal" data-reveal="gate">
      <span class="mono card-id">card ${esc(shortCard(m.cardId))}</span>
      ${g?.v1 && g.v2 ? `<span class="mono">v1 ${g.v1.k}/${g.v1.n} <span aria-hidden="true">→</span><span class="sr-only">to</span> v2 ${g.v2.k}/${g.v2.n}</span>${verdictChip(g.verdict)}` : `<span class="muted">no CI row</span>`}
      ${m.cardId ? `<a href="#/gate?card=${encodeURIComponent(m.cardId)}">Open in the gate</a>` : ""}
    </div><span class="lane-wait" data-wait="gate">enters the gate at the end</span>`;

  const row = (key: string, icon: BeatIcon, name: string, short: string, src: string, body: string, note = "") =>
    `<div class="lane-row" data-lane="${key}">
      <div class="lane-label" title="${esc(`Source: ${src}`)}">${beatIcon(icon)}<span class="ln-full">${esc(name)}</span><span class="ln-short">${esc(short)}</span>${envChip("HOST", note)}</div>
      <div class="lane-track">${body}</div>
    </div>`;
  const axisTicks = (() => {
    const span = m.t1 - m.t0, step = span > 300 ? 100 : span > 120 ? 50 : 20;
    const out: string[] = [];
    for (let t = Math.ceil(m.t0 / step) * step; t <= m.t1; t += step) out.push(`<span style="left:${pct(m, t).toFixed(2)}%">${t}</span>`);
    return out.join("");
  })();
  return `<div class="lanes" data-lanes>
    ${row("policy", "policy", "Policy", "Policy", `${files}events.json, log.jsonl`, policy)}
    ${row("core", "hold", "Safety core", "Core", `${files}log.jsonl (MODE, CLAMP)`, core, "Same C core that runs on QNX; this run is the host build")}
    ${row("operator", "takeover", "Operator", "Op.", `${files}events.json (TAKEOVER, RESUME)`, op)}
    ${row("ghost", "fork", "Ghost fork", "Ghost", `${files}verdict.json, ghost.f32`, gh)}
    ${row("verdict", "verdict", "Verdict", "Verdict", `${files}verdict.json`, verdict)}
    ${row("gate", "test", "Gate card", "Gate", "ci/v1_vs_v2.json", gate)}
    <div class="lane-axis" aria-hidden="true"><div class="lane-label"><span class="ln-full">sim tick</span><span class="ln-short">tick</span></div><div class="lane-track">${axisTicks}</div></div>
    <p class="mode-key"><span><i class="k-POLICY"></i>POLICY</span><span><i class="k-HELP"></i>HELP (held)</span><span><i class="k-HUMAN"></i>HUMAN (operator)</span><span><i class="k-HOLD"></i>HOLD</span><span><i class="k-CLAMP"></i>CLAMP record</span></p>
    <div class="lane-hit" data-hit aria-hidden="true"><div class="playhead" data-playhead><i></i></div></div>
  </div>`;
}

export async function mountScrubber(host: HTMLElement, o: ScrubberOpts): Promise<ScrubberHandle | null> {
  const { man, id } = o;
  const [files, ci, bodies] = await Promise.all([getIncidentFiles(man, id), getCi(man), getBodies(man)]);
  if (!files) { host.innerHTML = `<p class="stage-msg">No incident ${esc(id)} in this build.</p>`; return null; }
  const per = (bodies?.names.length ?? 0) * 7;
  const fsize = (f: string) => man.files[`incidents/${id}/${f}`]?.bytes ?? 0;
  const realFrames = per ? fsize("real.f32") / 4 / per : 0;
  const ghostFrames = per ? fsize("ghost.f32") / 4 / per : 0;
  const m = buildIncidentModel({ id, events: files.events, verdict: files.verdict, card: files.card, log: files.log,
    gate: ciRowForCard(ci, files.verdict?.card_id ?? files.card?.id), realFrames, ghostFrames });
  const rate = bodies?.rateHz ?? null;
  const poster = files.item.media.poster ? `${DATA}${files.item.media.poster}` : null;
  const src = `evidence/incidents/${id}/`;

  host.innerHTML = `
  <div class="scrub-grid" data-variant="${o.variant ?? "page"}">
    <div class="stage" data-stage>
      ${poster ? `<img class="stage-poster" src="${poster}" alt="" decoding="async" width="1280" height="720" ${o.variant === "hero" ? `fetchpriority="high"` : ""} data-poster>` : ""}
      <div class="stage-hud" aria-hidden="true">
        <span class="hud-mode" data-hud-mode></span>
        <span class="hud-tick mono" data-hud-tick></span>
      </div>
      <div class="legend" aria-hidden="true"><span><i class="sw bone"></i>What happened</span><span><i class="sw ice"></i>If nobody answered</span><span><i class="sw amber"></i>Arm held</span></div>
      <div class="split-labels" aria-hidden="true"><span><b>${m.beats.some((b) => b.key === "takeover" && b.tick !== null) ? "What happened (with help)" : "What happened"}</b></span><span><b>Ghost: nobody answered</b></span></div>
      <p class="stage-msg" data-stage-msg hidden></p>
    </div>
    <div class="scrub-side">
      ${lanesHTML(m, src)}
      <p class="caption" data-caption aria-live="polite"></p>
    </div>
  </div>
  <div class="scrub-controls">
    <button class="btn play" type="button" data-play aria-label="Play">${playIcon(false)}<span>Play</span></button>
    <label class="range-wrap"><span class="sr-only">Playhead, simulated tick</span>
      <input type="range" min="${m.t0}" max="${m.t1}" value="${m.t0}" step="1" data-range></label>
    <div class="beats-nav" role="group" aria-label="Jump to a beat (keys 1 to 5)">
      ${m.beats.map((b, i) => `<button type="button" data-beat="${b.key}" ${b.tick === null ? "disabled" : ""} title="${esc(b.tick === null ? `${b.label}: not in this incident` : `${b.label}, tick ${b.tick} (key ${i + 1})`)}">${beatIcon(b.key)}<span>${esc(b.label)}</span></button>`).join("")}
    </div>
    <div class="seg" role="group" aria-label="View">
      <button type="button" aria-pressed="true" data-mode="overlay">Overlay</button><button type="button" aria-pressed="false" data-mode="split">Split</button>
    </div>
  </div>
  <p class="scrub-note">Axis: simulated control ticks${rate ? ` (${rate} Hz logical, from bodies.json)` : ""}, never wall-clock time. Play replays at 1× sim rate. Keys: ← → one tick, Shift for ten, Home and End, 1 to 5 for the beats. ${envChip("HOST")}</p>`;

  const $ = <T extends Element = HTMLElement>(s: string) => host.querySelector<T>(s)!;
  const stage = $("[data-stage]"), range = $<HTMLInputElement>("[data-range]"), playBtn = $<HTMLButtonElement>("[data-play]");
  const caption = $("[data-caption]"), hit = $("[data-hit]"), playhead = $("[data-playhead]");
  const hudMode = $("[data-hud-mode]"), hudTick = $("[data-hud-tick]");
  const msg = $<HTMLElement>("[data-stage-msg]");
  let viewer: ReplayViewer | null = null;
  let tick = m.t0, capKey = "", gateFired = false, disposed = false;

  const revealAt = m.ghostEnd ?? m.t1;
  const show = (t: number) => {
    tick = Math.max(m.t0, Math.min(m.t1, Math.round(t)));
    range.value = String(tick);
    playhead.style.left = `${pct(m, tick)}%`;
    const md = modeAt(m, tick), held = isHeld(m, tick);
    hudMode.innerHTML = md ? `Safety core <b data-mode="${esc(md)}">${esc(md)}</b>${held ? " · arm held" : ""}` : "Recorded episode over";
    hudMode.dataset.held = String(held);
    hudTick.textContent = `tick ${tick} / ${m.t1}`;
    const cap = captionAt(m, tick);
    range.setAttribute("aria-valuetext", `tick ${tick} of ${m.t1}: ${cap.text}`);
    if (cap.key !== capKey) { capKey = cap.key; caption.textContent = cap.text; }
    const on = tick >= revealAt;
    host.querySelectorAll<HTMLElement>("[data-reveal]").forEach((r) => {
      const isGate = r.dataset.reveal === "gate";
      r.classList.toggle("on", isGate ? tick >= m.t1 : on);
    });
    host.querySelectorAll<HTMLElement>("[data-wait]").forEach((w) => { w.hidden = w.dataset.wait === "gate" ? tick >= m.t1 : on; });
    if (tick >= m.t1 && !gateFired) { gateFired = true; o.onGate?.(m.cardId); }
    if (viewer) {
      viewer.setFrame(tick - m.t0);
      viewer.setHeld(held);
      if (tick >= m.t1) viewer.frameEnd();
      else if (tick < m.t1 - 10) viewer.frameHome();
    }
  };

  // ---- playback ----
  let timer = 0;
  const setPlaying = (on: boolean) => {
    playBtn.innerHTML = `${playIcon(on)}<span>${on ? "Pause" : "Play"}</span>`;
    playBtn.setAttribute("aria-label", on ? "Pause" : "Play");
  };
  const stop = () => { if (timer) clearInterval(timer); timer = 0; setPlaying(false); };
  const play = () => {
    if (tick >= m.t1) show(m.t0);
    setPlaying(true);
    const hz = rate ?? 20;
    timer = window.setInterval(() => { if (tick >= m.t1) { stop(); return; } show(tick + 1); }, 1000 / hz);
  };
  playBtn.addEventListener("click", () => (timer ? stop() : play()));
  let interacted = false;
  const user = () => { interacted = true; stop(); };

  range.addEventListener("input", () => { user(); show(+range.value); });
  range.addEventListener("keydown", (e) => {
    if (e.shiftKey && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
      e.preventDefault(); user(); show(tick + (e.key === "ArrowRight" ? 10 : -10));
    }
  });
  const root = host;
  const onKey = (e: KeyboardEvent) => {
    if (!/^[1-5]$/.test(e.key) || e.ctrlKey || e.metaKey || e.altKey) return;
    if ((e.target as HTMLElement)?.closest?.("input:not([type=range]),textarea")) return;
    const b = m.beats[+e.key - 1];
    if (b?.tick != null) { e.preventDefault(); user(); show(b.tick); }
  };
  root.addEventListener("keydown", onKey);
  host.querySelectorAll<HTMLButtonElement>("[data-beat]").forEach((b) => b.addEventListener("click", () => {
    const t = m.beats.find((x) => x.key === b.dataset.beat)?.tick;
    if (t != null) { user(); show(t); }
  }));
  // drag on the lane stack
  const fromX = (x: number) => { const r = hit.getBoundingClientRect(); return m.t0 + ((x - r.left) / r.width) * (m.t1 - m.t0); };
  hit.addEventListener("pointerdown", (e) => {
    user(); hit.setPointerCapture(e.pointerId); show(fromX(e.clientX));
    const move = (ev: PointerEvent) => show(fromX(ev.clientX));
    const up = () => { hit.removeEventListener("pointermove", move); hit.removeEventListener("pointerup", up); hit.removeEventListener("pointercancel", up); };
    hit.addEventListener("pointermove", move); hit.addEventListener("pointerup", up); hit.addEventListener("pointercancel", up);
  });
  host.querySelectorAll<HTMLButtonElement>("[data-mode]").forEach((b) => b.addEventListener("click", () => {
    host.querySelectorAll("[data-mode]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    stage.classList.toggle("is-split", b.dataset.mode === "split");
    viewer?.setMode(b.dataset.mode as Mode);
  }));

  show(m.t0);

  // ---- lazy viewer: poster first; three.js only when the stage nears the viewport ----
  const startViewer = async () => {
    const { ReplayViewer, webglAvailable } = await import("../viewer/replay");
    if (disposed) return;
    if (!bodies || !webglAvailable()) {
      msg.hidden = false;
      msg.textContent = !bodies ? "No body list (bodies.json) in this build, so the 3D replay is off. The lanes still work."
        : "WebGL is unavailable in this browser. The lanes and caption still work; the still image is the rendered final frame.";
      return;
    }
    const poses = await getPoses(files.item);
    if (!poses || disposed) { msg.hidden = false; msg.textContent = "This incident has no pose recording (real.f32)."; return; }
    const v = new ReplayViewer(stage);
    v.reducedMotion = reduced();
    const ghostStart = m.ghostStart !== null ? m.ghostStart - m.t0 : null;
    await v.load(bodies.names, poses.real, poses.ghost, ghostStart, m.helpWindow ? [m.helpWindow.from - m.t0, m.helpWindow.to - m.t0] : null);
    if (disposed) { v.dispose(); return; }
    viewer = v;
    stage.classList.add("live");
    show(tick);
  };
  let io: IntersectionObserver | null = null;
  let starting = false;
  // the poster paints first; the three.js chunk and meshes load when the main thread is idle
  const idle = (fn: () => void) => ("requestIdleCallback" in window ? (window as any).requestIdleCallback(fn, { timeout: 2500 }) : setTimeout(fn, 300));
  let autoplayed = false;
  const shouldAutoplay = o.autoplay && !reduced();
  io = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      if (!viewer && !starting) { starting = true; idle(() => startViewer().then(() => {
        if (shouldAutoplay && !autoplayed && !interacted && !disposed) { autoplayed = true; play(); }
      }).catch((err) => { console.warn(err); msg.hidden = false; msg.textContent = `The 3D replay failed to load: ${String(err)}`; })); }
    }
  }, { rootMargin: "200px" });
  io.observe(stage);

  return {
    model: m,
    seek: (t: number) => { user(); show(t); },
    dispose: () => { disposed = true; stop(); io?.disconnect(); root.removeEventListener("keydown", onKey); viewer?.dispose(); viewer = null; },
  };
}

function playIcon(playing: boolean): string {
  return playing
    ? `<svg viewBox="0 0 12 12" aria-hidden="true"><rect x="2" y="1.5" width="3" height="9" fill="currentColor"/><rect x="7" y="1.5" width="3" height="9" fill="currentColor"/></svg>`
    : `<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 1.5 10.5 6 2.5 10.5Z" fill="currentColor"/></svg>`;
}

export { gateSentence };
