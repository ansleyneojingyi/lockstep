// One still frame of a recorded incident, drawn by the same three.js viewer as the replay (no re-simulation).
// Used by scripts/thumbs.mjs (via /?thumb=<id>) to render the playground's incident thumbnails.
import { getBodies, getIncidentFiles, getPoses, type Manifest } from "../data";
import { buildIncidentModel } from "../incident/model";

export async function renderStill(host: HTMLElement, man: Manifest, id: string): Promise<boolean> {
  const [files, bodies] = await Promise.all([getIncidentFiles(man, id), getBodies(man)]);
  if (!files || !bodies) return false;
  const per = bodies.names.length * 7;
  const fsize = (f: string) => man.files[`incidents/${id}/${f}`]?.bytes ?? 0;
  const m = buildIncidentModel({ id, events: files.events, verdict: files.verdict, card: files.card, log: files.log, gate: null,
    realFrames: per ? fsize("real.f32") / 4 / per : 0, ghostFrames: per ? fsize("ghost.f32") / 4 / per : 0 });
  const poses = await getPoses(files.item);
  if (!poses) return false;
  const { ReplayViewer } = await import("../viewer/replay");
  const v = new ReplayViewer(host, { transparent: true, frameScale: 0.95, interactive: false, azimuth: -0.35 });
  v.reducedMotion = true;
  const ghostStart = m.ghostStart !== null ? m.ghostStart - m.t0 : null;
  await v.load(bodies.names, poses.real, poses.ghost, ghostStart, null);
  // the last frame: the real arm's outcome and the ghost's outcome side by side
  v.setFrame(m.t1 - m.t0);
  await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  return true;
}
