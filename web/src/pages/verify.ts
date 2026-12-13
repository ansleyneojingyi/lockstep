import { BASE, DATA, getJSON, type Manifest } from "../data";
import { chip, esc, setTitle } from "../ui/ui";

// Pyodide is optional and only loaded when the visitor presses the button (≈10 MB from jsDelivr).
const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";

declare global { interface Window { loadPyodide?: (o: { indexURL: string }) => Promise<any> } }

function loadScript(src: string): Promise<void> {
  return new Promise((res, rej) => {
    const s = document.createElement("script");
    s.src = src;
    s.crossOrigin = "anonymous";
    s.onload = () => res();
    s.onerror = () => rej(new Error(`could not load ${src}`));
    document.head.appendChild(s);
  });
}

function lineHTML(l: string): string {
  const m = l.match(/^\[verify\]\s+(PASS|FAIL|SKIP)\s+(\S+)\s+(.*)$/);
  if (!m) return `<li class="vl-plain">${esc(l)}</li>`;
  const tone = m[1] === "PASS" ? "ok" : m[1] === "FAIL" ? "bad" : "flat";
  return `<li>${chip(m[1].toLowerCase().replace(/^./, (c) => c.toUpperCase()), tone)}<span class="mono vl-check">${esc(m[2])}</span><span class="vl-detail">${esc(m[3])}</span></li>`;
}

export default async function verify(el: HTMLElement, man: Manifest | null) {
  setTitle("Verify");
  const nFiles = man ? Object.keys(man.files).length : 0;
  el.innerHTML = `
  <header class="page-head"><h1>Verify it yourself</h1>
    <p>Re-check the shipped evidence in your browser with the same script <code>make verify</code> runs: hashes, hash chains, card IDs, pose file shapes, Wilson intervals, McNemar p-values and the no-timing rule.</p></header>
  <section class="verify">
    <p>This build ships <b class="mono">${nFiles}</b> evidence file${nFiles === 1 ? "" : "s"}. Running the check downloads Python (Pyodide, about 10 MB) from jsDelivr, then runs <code>tools/verify.py</code> unmodified against those files. Nothing is uploaded.</p>
    <p><button class="btn" data-run>Run checks in this browser</button></p>
    <p class="muted">Prefer a terminal? From the repository root:</p>
    <pre class="cmd"><code>make verify\n# or: python3 tools/verify.py evidence</code></pre>
    <div data-out aria-live="polite"></div>
  </section>`;
  const btn = el.querySelector<HTMLButtonElement>("[data-run]")!;
  const out = el.querySelector<HTMLElement>("[data-out]")!;
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    const status = (t: string) => { out.innerHTML = `<p class="muted">${esc(t)}</p>`; };
    try {
      status("Loading Python…");
      if (!window.loadPyodide) await loadScript(`${PYODIDE}pyodide.js`);
      const py = await window.loadPyodide!({ indexURL: PYODIDE });
      status("Copying the verifier and evidence into the in-browser file system…");
      const idx = await getJSON<{ tools: string[] }>(`${BASE}generated/verify/index.json`);
      py.FS.mkdirTree("/repo/tools");
      for (const f of idx.tools) {
        const src = await fetch(`${BASE}generated/verify/tools/${f}`).then((r) => r.text());
        py.FS.writeFile(`/repo/tools/${f}`, src);
      }
      py.FS.mkdirTree("/repo/evidence");
      for (const rel of Object.keys(man?.files ?? {})) {
        const ab: ArrayBuffer = await (await fetch(`${DATA}${rel.split("/").map(encodeURIComponent).join("/")}`)).arrayBuffer();
        const buf = new Uint8Array(ab);
        const dir = rel.split("/").slice(0, -1).join("/");
        if (dir) py.FS.mkdirTree(`/repo/evidence/${dir}`);
        py.FS.writeFile(`/repo/evidence/${rel}`, buf);
      }
      status("Running tools/verify.py…");
      const res = py.runPython(`
import sys, io, os, contextlib
os.chdir('/repo'); sys.path.insert(0, '/repo')
from tools import verify as _v
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    _rc = _v.main(['evidence'])
(_buf.getvalue(), _rc)
`).toJs();
      const [text, rc] = res as [string, number];
      out.innerHTML = `<p>${rc === 0 ? chip("No failures", "ok") : chip("Failures found", "bad")}</p>
        <ul class="vlines" role="list">${text.trim().split("\n").map(lineHTML).join("")}</ul>`;
    } catch (e) {
      console.warn(e);
      out.innerHTML = `<p>${chip("Could not run", "review")} ${esc(String(e))}. Use <code>make verify</code> instead.</p>`;
    } finally {
      btn.disabled = false;
    }
  });
}
