// Landing-page "FIG. 1": the SO-101 arm replaying one recorded incident on a loop, as a product shot.
// Poses are the recorded MuJoCo poses (real.f32 + ghost.f32) exactly as the scrubber plays them; nothing is simulated.
// Each tick is reported to `onTick` so the hero terminal can print the same incident's events in step with the arm.
import { getBodies, getCi, getIncidentFiles, getPoses, ciRowForCard, type Manifest } from "../data";
import { buildIncidentModel, isHeld, type IncidentModel } from "../incident/model";

export interface HeroArm { model: IncidentModel; dispose(): void }

const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

export async function mountHeroArm(host: HTMLElement, man: Manifest, id: string,
  onTick: (t: number, m: IncidentModel) => void): Promise<HeroArm | null> {
  const [files, ci, bodies] = await Promise.all([getIncidentFiles(man, id), getCi(man), getBodies(man)]);
  if (!files || !bodies) return null;
  const per = bodies.names.length * 7;
  const fsize = (f: string) => man.files[`incidents/${id}/${f}`]?.bytes ?? 0;
  const m = buildIncidentModel({ id, events: files.events, verdict: files.verdict, card: files.card, log: files.log,
    gate: ciRowForCard(ci, files.verdict?.card_id ?? files.card?.id),
    realFrames: per ? fsize("real.f32") / 4 / per : 0, ghostFrames: per ? fsize("ghost.f32") / 4 / per : 0 });

  let disposed = false, timer = 0, hold = 0, tick = m.t0;
  const { ReplayViewer, webglAvailable } = await import("../viewer/replay");
  if (!webglAvailable()) { onTick(m.t1, m); return { model: m, dispose() {} }; }
  const poses = await getPoses(files.item);
  if (!poses || disposed) return null;
  const coarse = matchMedia("(pointer: coarse)").matches;
  const v = new ReplayViewer(host, { transparent: true, frameScale: 1.0, interactive: !coarse, azimuth: -0.35 });
  v.reducedMotion = reduced();
  const ghostStart = m.ghostStart !== null ? m.ghostStart - m.t0 : null;
  await v.load(bodies.names, poses.real, poses.ghost, ghostStart, m.helpWindow ? [m.helpWindow.from - m.t0, m.helpWindow.to - m.t0] : null);
  host.classList.add("live");

  const show = (t: number) => {
    tick = t;
    v.setFrame(t - m.t0);
    v.setHeld(isHeld(m, t));
    onTick(t, m);
  };
  if (reduced()) { show(m.t1); return { model: m, dispose: () => { disposed = true; v.dispose(); } }; }

  const hz = bodies.rateHz ?? 20;
  // Play once at sim rate, hold the final frame (the ghost's outcome is visible), then loop.
  const step = () => {
    if (disposed) return;
    if (tick >= m.t1) {
      if (++hold < hz * 3) return;
      hold = 0; show(m.t0); return;
    }
    show(tick + 1);
  };
  show(m.t0);
  // Only run while on screen.
  const io = new IntersectionObserver(([e]) => {
    if (e.isIntersecting && !timer) timer = window.setInterval(step, 1000 / hz);
    else if (!e.isIntersecting && timer) { clearInterval(timer); timer = 0; }
  });
  io.observe(host);
  return { model: m, dispose: () => { disposed = true; clearInterval(timer); io.disconnect(); v.dispose(); } };
}
