import type { Manifest } from "../data";
import { incidentGallery } from "../ui/incidentCard";
import { emptyState, setTitle } from "../ui/ui";

export default async function incidents(el: HTMLElement, man: Manifest | null) {
  setTitle("Incidents");
  el.innerHTML = `
    <header class="page-head"><h1>Incidents</h1>
      <p>Each time the robot asked for help, the moment was forked and judged. Open one to scrub through what happened and what the ghost did.</p></header>
    ${man && man.incidents.length ? incidentGallery(man.incidents) : emptyState("No incidents recorded yet", "The evaluation run writes one folder per help request to <code>evidence/incidents/</code>.")}`;
}
