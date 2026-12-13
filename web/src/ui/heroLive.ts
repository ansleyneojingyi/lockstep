// Landing-page FIG. 1, live: when a live server is known (liveBase), the hero runs a fresh episode on it while the
// visitor watches: one of the evaluation's held-out seeds, so the server can also say whether the run it just
// computed is bit-identical to the committed incident. Afterwards the computed run loops. If no simulator is free
// (or there is no live server), the caller falls back to replaying a recorded incident, labelled as recorded.
import { f32, stream } from "./sse";

export interface LiveLine { t: number | null; kind: string; html: string }
export interface HeroLiveHandle { dispose(): void }

export async function mountHeroLive(host: HTMLElement, base: string, bodyNames: string[],
  on: { line(l: LiveLine): void; tick(t: number, mode: string): void; status(text: string, tone?: string): void; seed(seed: number): void }): Promise<HeroLiveHandle | null> {
  const h = await fetch(`${base}/api/health`, { cache: "no-store" }).then((r) => r.json()).catch(() => null);
  if (!h?.ok || h.busy || !h.committed?.length || h.bodies.join() !== bodyNames.join()) return null;
  // Where the evidence was recorded, a committed seed comes back bit-identical, so the hero says so. On any other
  // platform (e.g. a Linux host) float differences can change contact-rich episodes, so the hero runs a new seed
  // (outside every pre-registered pool) and makes no comparison.
  const same = !!h.same_platform;
  // #/?seed=N picks the seed (handy for filming); otherwise a random committed seed (same platform) or a new one
  const asked = Number(new URLSearchParams(location.hash.split("?")[1] ?? "").get("seed"));
  const seed = Number.isInteger(asked) && asked >= 0 && asked < 2 ** 31 && (!same || h.committed.includes(asked) || asked >= 900000) ? asked
    : same ? h.committed[Math.floor(Math.random() * h.committed.length)] as number : 900000 + Math.floor(Math.random() * 100000);
  const per = bodyNames.length * 7, MAXF = 2400;
  let buf = new Float32Array(MAXF * per), frames = 0, disposed = false, loop = 0, held: [number, number][] = [];
  const ctl = new AbortController();
  const { ReplayViewer, webglAvailable } = await import("../viewer/replay");
  if (!webglAvailable()) return null;
  const v = new ReplayViewer(host, { transparent: true, frameScale: 1.0, interactive: !matchMedia("(pointer: coarse)").matches, azimuth: -0.35 });
  let ready = false, lastMode = "";
  on.seed(seed);
  const run = stream(`${base}/api/run?seed=${seed}&dist=perturbed&speed=1&forks=none`, ctl.signal, async (ev, d) => {
    if (disposed) return;
    if (ev === "start") {
      const p0 = f32(d.pose0);
      for (let f = 0; f < MAXF; f++) buf.set(p0, f * per);
      await v.load(bodyNames, buf, null, null, null);
      ready = true; host.classList.add("live");
      on.status(same ? "LIVE" : "LIVE · NEW EPISODE");
    } else if (ev === "tick") {
      buf.set(f32(d.pose), d.t * per); frames = d.t + 1;
      const isHeld = d.mode === "HELP" || d.mode === "HOLD";
      if (isHeld) { const last = held[held.length - 1]; if (last && last[1] === d.t - 1) last[1] = d.t; else held.push([d.t, d.t]); }
      if (d.mode !== lastMode) {
        lastMode = d.mode;
        const what: Record<string, string> = { POLICY: "policy drives the arm", HELP: "asks for help · arm held", HUMAN: "operator has the arm", HOLD: "arm holds position" };
        on.line({ t: d.t, kind: d.mode, html: what[d.mode] ?? d.mode.toLowerCase() });
      }
      if (ready) { v.setFrame(d.t); v.setHeld(isHeld); }
      on.tick(d.t, d.mode);
    } else if (ev === "ask") {
      on.line({ t: d.tick, kind: "ASK", html: `help-head score ${(+d.score).toFixed(2)}` });
    } else if (ev === "episode") {
      on.line({ t: null, kind: "DONE", html: d.success ? "cube reached the target" : String(d.reason).split("(")[0].replace(/_/g, " ") });
      if (!same) {
        on.line({ t: null, kind: "NEW", html: `seed ${seed} is outside every evaluation pool: a new episode, computed now` });
        on.status(`LIVE · NEW EPISODE · ${d.success ? "SUCCESS" : "FAILED"}`, d.success ? "acc" : "bad");
      }
    } else if (ev === "parity") {
      const word = d.all_match ? "BIT-IDENTICAL" : d.outcome_match ? "SAME OUTCOME" : "DIFFERS";
      on.line({ t: null, kind: d.all_match || d.outcome_match ? "MATCH" : "DIFFERS",
        html: d.all_match ? `bit-identical to the committed incident (${d.live_on})` : d.outcome_match ? `same outcome as the committed incident; float bits differ (${d.live_on} vs ${d.recorded_on})` : "differs from the committed incident" });
      on.status(`LIVE · ${word}`, d.all_match || d.outcome_match ? "acc" : "bad");
    }
  }).then(() => {
    // the run is over: keep replaying what was just computed (nothing new is requested)
    if (disposed || !frames) return;
    buf = buf.slice(0, frames * per);
    let t = 0, hold = 0;
    loop = window.setInterval(() => {
      if (t >= frames - 1) { if (++hold < 60) return; hold = 0; t = 0; }
      t++;
      v.setFrame(t); v.setHeld(held.some(([a, b]) => t >= a && t <= b));
      on.tick(t, "");
    }, 50);
  }).catch((e) => { if (!disposed) on.status(`LIVE RUN FAILED: ${e instanceof Error ? e.message : e}`, "bad"); });
  void run;
  return { dispose: () => { disposed = true; ctl.abort(); clearInterval(loop); v.dispose(); } };
}
