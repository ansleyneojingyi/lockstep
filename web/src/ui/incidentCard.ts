// Incident card for the gallery: poster, verdict, a mini-lane (real run, ask, ghost) on a shared tick axis.
import { DATA, incidentTitle, nameOf, verdictOf, type IncidentItem } from "../data";
import { esc, verdictChip } from "./ui";

const n = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** Shared axis for a set of incidents: the furthest tick any of them reaches (episode end or ghost end). */
export function galleryAxis(items: IncidentItem[]): number {
  let hi = 1;
  for (const i of items) {
    const v = i.verdict ?? {};
    hi = Math.max(hi, n(v.episode_outcome?.ticks) ?? 0, n(v.ghost_outcome?.end_tick) ?? 0);
  }
  return hi;
}

function miniLane(i: IncidentItem, axis: number): string {
  const v = i.verdict ?? {};
  const f0 = n(v.frame0_tick) ?? 0;
  const real = n(v.episode_outcome?.ticks), ask = n(v.ask_tick), gs = n(v.ghost_start_tick), ge = n(v.ghost_outcome?.end_tick);
  const X = (t: number) => (((t - f0) / Math.max(1, axis - f0)) * 100).toFixed(2);
  const parts: string[] = [];
  if (real !== null) parts.push(`<span class="ml-real" style="left:0;width:${X(real)}%"></span>`);
  if (gs !== null && ge !== null) parts.push(`<span class="ml-ghost" style="left:${X(gs)}%;width:${(+X(ge) - +X(gs)).toFixed(2)}%"></span>`);
  if (ask !== null) parts.push(`<span class="ml-ask" style="left:${X(ask)}%"></span>`);
  const label = `Real run to tick ${real ?? "?"}, ask at tick ${ask ?? "?"}, ghost from ${gs ?? "?"} to ${ge ?? "?"}, axis 0 to ${axis} sim ticks`;
  return `<span class="minilane" role="img" aria-label="${esc(label)}">${parts.join("")}</span>`;
}

export function incidentCard(i: IncidentItem, axis: number): string {
  const poster = i.media.poster ? `${DATA}${i.media.poster}` : null;
  const v = i.verdict ?? {};
  return `<li class="icard"><a href="#/incident/${encodeURIComponent(i.id)}">
    <span class="icard-img">${poster ? `<img src="${poster}" alt="" loading="lazy" decoding="async" width="640" height="360">` : ""}</span>
    <span class="icard-body">
      <span class="icard-top">${verdictChip(verdictOf(i))}<span class="mono muted icard-ask">ask tick ${esc(v.ask_tick ?? "?")}</span></span>
      <span class="icard-title">${esc(incidentTitle(i))}</span>
      <span class="icard-name">${esc(nameOf(i).replace(/\s*seed \d+$/, ""))}</span>
      ${miniLane(i, axis)}
    </span></a></li>`;
}

export function incidentGallery(items: IncidentItem[]): string {
  const axis = galleryAxis(items);
  return `<ul class="igrid" role="list">${items.map((i) => incidentCard(i, axis)).join("")}</ul>
    <p class="fine-note">Mini-lane: <span class="key-real"></span> recorded run, <span class="key-ask"></span> ask, <span class="key-ghost"></span> ghost (nobody answered), on one shared axis of 0 to ${axis} sim ticks. [HOST]</p>`;
}
