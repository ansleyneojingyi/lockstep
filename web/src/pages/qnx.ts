import { DATA, getJSON, getOpenVsSecure, getQnxTrace, getSummaryIndex, ssrc, sv, type Manifest } from "../data";
import { qnxLaneKey, qnxOrderLane, traceChecks } from "../ui/qnxlane";
import { chip, emptyState, envChip, envTag, esc, observedCell, setTitle } from "../ui/ui";

const REPO = (import.meta.env.VITE_REPO_URL as string | undefined)?.replace(/\/$/, "");

interface Row { id: string; title: string; criteria: string[]; locations: { file: string; line: number; note: string }[]; requirements: string[]; qnx_evidence: string[] }
interface FeatureEv { status: string; evidence?: string[]; checks?: Record<string, boolean> }

function loc(file: string, line?: number): string {
  const t = line ? `${file}:${line}` : file;
  return REPO ? `<a class="mono" href="${REPO}/blob/main/${file}${line ? `#L${line}` : ""}">${esc(t)}</a>` : `<code>${esc(t)}</code>`;
}

const human = (s: string) => s.replace(/^ls:/, "").replace(/_/g, " ");

function faultTable(fm: any): string {
  const rows: any[] = Array.isArray(fm?.rows) ? fm.rows : [];
  if (!rows.length) return "";
  const k = rows.reduce((a, r) => a + (r.n_pass ?? 0), 0), n = rows.reduce((a, r) => a + (r.n ?? 0), 0);
  return `<p class="fm-total"><b class="mono" data-qnx-fm>${k}/${n}</b> runs over <b class="mono">${rows.length}</b> fault scenarios ended in the expected mode and reason ${envTag("QNX")}</p>
  <div class="table-wrap"><table class="fm-table">
    <caption class="sr-only">QNX fault matrix: each scenario injected repeatedly on the QNX 8.0 guest</caption>
    <thead><tr><th scope="col">Fault</th><th scope="col">Expected</th><th scope="col">Observed</th><th scope="col">Runs</th><th scope="col" class="num">Passed</th></tr></thead>
    <tbody>${rows.map((r) => {
      const ok = r.n_pass === r.n;
      const obs = observedCell(r.observed, r.n, r.n_pass);
      const cells = Array.from({ length: r.n ?? 0 }, (_, i) => `<i class="${i < (r.n_pass ?? 0) ? "w-ok" : "w-bad"}"></i>`).join("");
      return `<tr><th scope="row">${esc(human(String(r.row ?? r.name ?? "")))}</th>
        <td><code>${esc(r.expected ?? "—")}</code></td><td>${obs}</td>
        <td><div class="w-row" aria-hidden="true">${cells}</div></td>
        <td class="num">${ok ? chip(`${r.n_pass}/${r.n}`, "ok") : chip(`${r.n_pass}/${r.n}`, "bad")}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

export default async function qnx(el: HTMLElement, man: Manifest | null) {
  setTitle("QNX");
  const head = `<header class="page-head"><h1>On the QNX target</h1>
    <p>What a held HELP looks like to the QNX 8.0 kernel, what the fault matrix did on the target, and which line of code implements each QNX feature. Every log here is from the x86_64 guest in QEMU (TCG), scrubbed of all timing.</p>
    <nav class="subnav" aria-label="QNX pages"><a href="#/qnx" aria-current="page">QNX target</a><a href="#/operator">HELP inbox replay</a><a href="#/faults">Host fault matrix</a></nav></header>`;
  const files = Object.keys(man?.files ?? {});
  const has = (f: string) => files.includes(f);
  const [ix, trace0, ab] = await Promise.all([getSummaryIndex(man), getQnxTrace(man), getOpenVsSecure(man)]);
  const [tbl, fe, fm] = await Promise.all([
    getJSON<{ available: boolean; features: Row[]; note?: string }>(`${DATA}qnx.json`).catch(() => null),
    has("qnx/feature_evidence.json") ? getJSON(`${DATA}qnx/feature_evidence.json`).catch(() => null) : Promise.resolve(null),
    has("qnx/fault_matrix_qnx.json") ? getJSON(`${DATA}qnx/fault_matrix_qnx.json`).catch(() => null) : Promise.resolve(null),
  ]);
  if (!tbl?.available && !fe) {
    el.innerHTML = head + emptyState("No QNX evidence staged", "Run <code>npm run prepare-data</code>; it reads <code>evidence/qnx/</code>, <code>docs/requirements.yaml</code> and the <code>QNX-EVIDENCE:Fnn</code> tags in source.", "make site");
    return;
  }
  const feats: Record<string, FeatureEv> = fe?.features ?? {};
  const ids = Object.keys(feats).sort();
  const shown = ids.filter((k) => feats[k].status === "SHOWN [QNX]").length;
  const rows: Row[] = tbl?.features ?? ids.map((id) => ({ id, title: id, criteria: [], locations: [], requirements: [], qnx_evidence: [] }));
  const located = rows.filter((f) => f.locations.length).length;

  const trace = trace0;
  const seed = sv(ix, "qnx_help_seed"), trig = sv(ix, "qnx_help_trigger");
  const traceSec = trace ? `
  <section class="qnx-sec" aria-labelledby="lane-h" data-qnx-section>
    <h2 id="lane-h">A held HELP, as the kernel saw it</h2>
    <p>${trig ? `The HELP was raised by <span class="mono" data-src="${esc(ssrc(ix, "qnx_help_trigger"))}">${esc(trig)}</span>` : "The HELP"}${seed ? ` on scenario seed <span class="mono" data-src="${esc(ssrc(ix, "qnx_help_seed"))}">${esc(seed)}</span>` : ""}. The kernel trace shows the policy thread REPLY-blocked on rt-core from the help request until the console resolved it. Left to right is the order of events in the trace, not time. ${envChip("QNX")}</p>
    ${qnxLaneKey()}
    ${qnxOrderLane(trace)}
    ${traceChecks(trace, (l, t) => chip(l, t))}
    <p class="src-line">Source: ${loc(`evidence/${trace.file}`)}. ${esc(trace.nTotal ?? "?")} events in the ring; the window around the ask is shown. <a href="#/operator">Replay this kind of request as the operator sees it</a>.</p>
  </section>` : "";

  const tone = (o: { outcome: string } | null) => (o?.outcome === "denied" ? "ok" : o?.outcome === "allowed" ? "bad" : "flat");
  const abSec = ab ? `
  <section class="qnx-sec" aria-labelledby="ab-h" data-qnx-section>
    <h2 id="ab-h">Same hostile actions, open image vs secure image</h2>
    <p>Each action is tried from a process typed <code>policy_t</code>, on a QNX image without the security policy and on the shipped secure image, as uid 0 and as the deployed identity (uid 1100). Outcome and errno only. ${envChip(ab.env)}</p>
    <p class="lane-key"><span>${chip("denied", "ok")} the action was refused</span><span>${chip("allowed", "bad")} the action went through</span></p>
    <div class="table-wrap"><table class="ab-table">
      <caption class="sr-only">Outcome of each hostile action on the open and the secure QNX image</caption>
      <thead><tr><th scope="col">Action</th>${ab.cols.map(([, l]) => `<th scope="col">${esc(l)}</th>`).join("")}</tr></thead>
      <tbody>${ab.rows.map((r) => `<tr><th scope="row" class="mono">${esc(r.action)}</th>${ab.cols.map(([k]) => {
        const o = r.cols[k];
        return `<td>${o ? `${chip(o.outcome, tone(o))} <span class="mono muted">${esc(o.errno)}</span>` : "—"}</td>`;
      }).join("")}</tr>`).join("")}</tbody>
    </table></div>
    <p class="src-line">Source: ${loc(`evidence/${ab.file}`)}, derived from <code>evidence/qnx/open_vs_secure/hostile_actions.jsonl</code>.</p>
  </section>` : "";

  const fmSec = fm ? `
  <section class="qnx-sec" aria-labelledby="fm-h">
    <h2 id="fm-h">Fault matrix on the QNX target</h2>
    <p>Each fault is injected ${esc(fm.reps_per_row ?? "repeatedly")} times on the secure image. A square is one run; it is filled when rt-core ended in the expected mode and reason.</p>
    ${faultTable(fm)}
    <p class="src-line">Source: ${loc("evidence/qnx/fault_matrix_qnx.json")}. The larger host-shim matrix is on the <a href="#/faults">host fault matrix</a> page, labelled [HOST].</p>
    <p class="src-line">Why the HELP flood reports STALE_EPOCH (our explanation of the code, not a measured value): the flood comes from an older connection of the policy. A newer connection owns the current epoch and holds the one pending HELP, and rt-core checks the epoch first (<code>check_lease_msg()</code> in ${loc("core/gate.c")}; a new attach bumps the epoch in the <code>LS_EV_ATTACH</code> case of <code>ls_gate_step()</code>, same file), so every flooded HELP is refused as STALE_EPOCH and the newest HELP stays held.</p>
  </section>` : "";

  el.innerHTML = head + `
  <p class="qnx-count"><b class="mono" data-qnx-shown>${shown}/${ids.length || rows.length}</b> features shown in QNX target logs, <b class="mono">${located}/${rows.length}</b> tagged in source. ${envTag("QNX")}</p>
  ${traceSec}
  ${abSec}
  ${fmSec}
  <section class="qnx-sec" aria-labelledby="ft-h">
    <h2 id="ft-h">Feature table</h2>
    <p>Status comes from <code>evidence/qnx/feature_evidence.json</code>, computed from the secure-image lane logs by <code>qnx/feature_evidence.py</code>.</p>
    <div class="table-wrap"><table class="qnx-table">
      <caption class="sr-only">QNX feature, source location and on-target status</caption>
      <thead><tr><th scope="col">ID</th><th scope="col">Feature</th><th scope="col">Implemented at</th><th scope="col">On target</th></tr></thead>
      <tbody>${rows.map((f) => {
        const ev = feats[f.id];
        const failed = ev?.checks ? Object.entries(ev.checks).filter(([, v]) => v !== true).map(([k]) => k) : [];
        const onT = ev
          ? `${chip(ev.status === "SHOWN [QNX]" ? "Shown [QNX]" : ev.status, ev.status === "SHOWN [QNX]" ? "ok" : "flat")}
             <div class="mono small">${(ev.evidence ?? []).slice(0, 2).map((x) => esc(x.replace(/^evidence\/qnx\//, ""))).join("<br>")}</div>
             ${failed.length ? `<div class="small">not shown: ${esc(failed.join(", "))}</div>` : ""}`
          : chip("No on-target record", "flat");
        return `<tr>
        <td class="mono">${esc(f.id)}</td>
        <th scope="row">${esc(f.title)}${f.requirements.length ? `<span class="reqs mono">${esc(f.requirements.join(" "))}</span>` : ""}</th>
        <td>${f.locations.length ? f.locations.map((l) => `<div>${loc(l.file, l.line)}${l.note ? ` <span class="muted">${esc(l.note)}</span>` : ""}</div>`).join("") : chip("Not tagged yet", "flat")}</td>
        <td>${onT}</td></tr>`;
      }).join("")}</tbody></table></div>
  </section>
  <p class="src-line">${esc(tbl?.note ?? "")} Logs are scrubbed of all timing values before they are committed; we publish no QNX timing.</p>`;
}
