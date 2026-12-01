// One incident: the full Incident Scrubber plus an evidence drawer (files with hashes, verdict.json, card.json).
import { DATA, incidentBase, incidentTitle, nameOf, shortCard, verdictOf, type Manifest } from "../data";
import { mountScrubber } from "../ui/scrubber";
import { emptyState, envChip, esc, setTitle, verdictChip } from "../ui/ui";

export default async function incident(el: HTMLElement, man: Manifest | null, [rawId]: string[]) {
  const id = decodeURIComponent(rawId);
  const item = man?.incidents.find((i) => i.id === id);
  setTitle(item ? incidentTitle(item) : "Incident");
  if (!man || !item) {
    el.innerHTML = `<header class="page-head"><h1>Incident not found</h1></header>
      ${emptyState(`No incident called ${id}`, `This build has ${man?.incidents.length ?? 0} incidents. <a href="#/incidents">See all incidents</a>.`)}`;
    return;
  }
  const verdict = verdictOf(item);
  const card = item.card ?? {};
  const base = incidentBase(id);
  const meta: string[] = [];
  if (card.split) meta.push(`split ${esc(card.split)}`);
  if (Array.isArray(card.tags) && card.tags.length) meta.push(esc(card.tags.filter((t: string) => !/^verdict-/.test(t)).join(", ")));
  const cardId = item.verdict?.card_id ?? card.id;

  el.innerHTML = `
  <header class="page-head inc-head">
    <p class="crumb"><a href="#/incidents">All incidents</a></p>
    <h1>${esc(incidentTitle(item))}</h1>
    <p class="inc-sub">${verdictChip(verdict)} <span>${esc(nameOf(item))}</span> ${envChip("HOST")}</p>
    <p class="inc-meta2"><span class="mono">${esc(id)}</span>${meta.length ? ` <span class="muted">${meta.join("; ")}</span>` : ""}</p>
  </header>
  <section class="scrubber" data-scrubber aria-label="Incident Scrubber"></section>
  <section class="drawer" aria-labelledby="ev-h">
    <h2 id="ev-h">Evidence for this incident</h2>
    <div class="drawer-grid">
      <div>
        <h3>Files</h3>
        <ul class="files" role="list">${item.files.map((f) => {
          const sha = man.files[`incidents/${id}/${f}`]?.sha256;
          return `<li><a href="${base}${encodeURIComponent(f)}" download>${esc(f)}</a>${sha ? `<span class="mono muted" title="sha256 ${sha}">${sha.slice(0, 12)}</span>` : ""}</li>`;
        }).join("")}
        ${item.media.overlay ? `<li><a href="${DATA}${item.media.overlay}">overlay.mp4</a><span class="muted">offline render</span></li>` : ""}
        ${item.media.split ? `<li><a href="${DATA}${item.media.split}">split.mp4</a><span class="muted">offline render</span></li>` : ""}</ul>
        ${cardId ? `<p>Scenario card <span class="mono">${esc(shortCard(cardId))}</span>: <a href="#/gate?card=${encodeURIComponent(cardId)}">see its row in the gate</a>.</p>` : ""}
      </div>
      <div>
        ${item.verdict ? `<details open><summary>verdict.json</summary><pre class="mono">${esc(JSON.stringify(item.verdict, null, 1))}</pre></details>` : ""}
        ${item.card ? `<details><summary>card.json</summary><pre class="mono">${esc(JSON.stringify(item.card, null, 1))}</pre></details>` : ""}
      </div>
    </div>
  </section>`;
  const handle = await mountScrubber(el.querySelector<HTMLElement>("[data-scrubber]")!, { man, id, autoplay: true, variant: "page" });
  return () => handle?.dispose();
}
