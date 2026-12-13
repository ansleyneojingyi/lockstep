import { DATA, fmt, getJSON, getSummaryIndex, rowsOf, ssrc, sv, type Manifest } from "../data";
import { chip, emptyState, envChip, esc, observedCell, setTitle } from "../ui/ui";

export default async function faults(el: HTMLElement, man: Manifest | null) {
  setTitle("Host fault matrix");
  const ix = await getSummaryIndex(man);
  const ub = sv(ix, "unsafe_bus_writes"), ht = sv(ix, "hostile_ticks"), fp = sv(ix, "fault_matrix_pass"), ft = sv(ix, "fault_matrix_total");
  const head = `<header class="page-head"><h1>Host fault matrix</h1>
    <p>Each fault is injected repeatedly. A row passes only when the core reacted with the expected reason every time.</p>
    <nav class="subnav" aria-label="QNX pages"><a href="#/qnx">QNX target</a><a href="#/operator">HELP inbox replay</a><a href="#/faults" aria-current="page">Host fault matrix</a></nav></header>
  ${ub && ht ? `<p class="fault-head" data-src="${esc(ssrc(ix, "unsafe_bus_writes"))}"><b class="mono">${esc(ub)}</b> unsafe bus writes across <b class="mono">${esc(ht)}</b> control ticks under hostile inputs${fp && ft ? `; <b class="mono">${esc(fp)}/${esc(ft)}</b> injected runs passed` : ""}. ${envChip("HOST")}</p>` : ""}
  <p class="src-line">This is the host-shim matrix: the same C core with real processes on the build machine. The matrix run on the QNX 8.0 target is on the <a href="#/qnx">QNX page</a> ${envChip("QNX")}.</p>`;
  if (!man?.faults) {
    el.innerHTML = head + emptyState("No fault matrix yet", "The fault runner writes <code>evidence/faults/fault_matrix.json</code>.");
    return;
  }
  const doc = await getJSON(`${DATA}${man.faults}`);
  const rows = rowsOf(doc, ["rows", "faults", "matrix"]);
  el.innerHTML = head + `
  <div class="table-wrap"><table>
    <caption class="sr-only">Fault injection results</caption>
    <thead><tr><th scope="col">Fault</th><th scope="col">Result</th><th scope="col" class="num">Passed</th><th scope="col">Expected</th><th scope="col">Observed</th><th scope="col">Env</th></tr></thead>
    <tbody>${rows.map((r) => {
      const n = r.n ?? r.trials, k = r.n_pass ?? r.passed ?? r.k;
      const ok = typeof n === "number" && typeof k === "number" ? k === n : null;
      const obs = r.observed ?? r.observed_reasons;
      return `<tr><th scope="row">${esc(r.fault ?? r.name ?? r.kind)}</th>
        <td>${ok === null ? chip("Unknown", "flat") : ok ? chip("Pass", "ok") : chip("Fail", "bad")}</td>
        <td class="num">${typeof k === "number" ? `${k}/${n}` : "—"}</td>
        <td><code>${esc(fmt(r.expected ?? r.expected_reason))}</code></td>
        <td>${observedCell(obs, n, k)}</td>
        <td>${envChip(r.env ?? doc?.env ?? "HOST")}</td></tr>`;
    }).join("")}</tbody>
  </table></div>`;
}
