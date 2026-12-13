// Live run: connect to `make live` (tools/live_server.py) and watch a fresh episode computed on the spot.
// The arm moves as each control tick arrives, the help score is drawn against the calibrated threshold, each ghost
// fork lands in the grid as it finishes, then the verdict. For seeds the evaluation also ran, the server compares
// what it just computed with the committed evidence and this page shows the result of that comparison.
// Nothing on this page is read from evidence/ except the 3D scene and the body list.
import { getBodies, liveBase, type Manifest } from "../data";
import type { ReplayViewer } from "../viewer/replay";
import { esc, setTitle } from "../ui/ui";
import { f32, stream } from "../ui/sse";

const DEFAULT_URL = "http://127.0.0.1:8765";
const store = { get: (k: string) => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k: string, v: string) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } } };

interface Health { ok: boolean; model: string; model_sha256: string; bodies: string[]; rate_hz: number; dists: string[];
  fork: { K: number; K_expanded: number; tau: number }; threshold: number; heldout_seeds: [number, number]; committed: number[]; busy: boolean }

const short = (h: string) => `${h.slice(0, 12)}…`;
const MODE_TONE: Record<string, string> = { POLICY: "dim", HELP: "amber", HOLD: "amber", HUMAN: "violet", BOOT: "dim" };

export default async function live(el: HTMLElement, man: Manifest | null, _p: string[], query: URLSearchParams) {
  setTitle("Live run");
  const known = liveBase();   // this page came from a live server, or the site was built with one
  let base = query.get("live") ?? known ?? store.get("ls-live-url") ?? DEFAULT_URL;
  const bodies = await getBodies(man);
  el.innerHTML = `
  <div class="lv">
    <div class="lv-conn" data-conn>
      <span class="lv-dot" data-dot></span>
      <span class="lv-state" data-state>Not connected</span>
      <label class="lv-url"><span class="sr-only">Live server address</span><input data-url value="${esc(base)}" spellcheck="false" autocomplete="off"></label>
      <button type="button" class="tool" data-connect>Connect</button>
    </div>
    <div class="lv-off" data-off>
      <p class="lv-lead">Live mode runs the real system on your machine: the MuJoCo scene, the C policy ensemble and the C safety gate, the same code that produced the evidence. Start the server, then connect.</p>
      <div class="lv-steps">
        <div><p class="insp-k">From a checkout</p><div class="insp-cmd"><code>make setup live</code><button type="button" data-copy="make setup live">Copy</button></div></div>
        <div><p class="insp-k">Or in Docker, nothing else to install</p><div class="insp-cmd"><code>make docker-live</code><button type="button" data-copy="make docker-live">Copy</button></div></div>
      </div>
    </div>
    <div class="lv-target" data-target-bar hidden role="tablist" aria-label="Where it runs">
      <button type="button" role="tab" aria-selected="true" data-target="host">Host simulation <span>MuJoCo + C core</span></button>
      <button type="button" role="tab" aria-selected="false" data-target="qnx">QNX 8.0 target <span>QEMU x86_64, secure image</span></button>
    </div>
    <div class="lv-qnx" data-qnx hidden>
      <p class="lv-lead" data-qnx-state>Checking the QNX target…</p>
      <div class="lv-ctl">
        <button type="button" class="lv-run" data-qboot>Boot QNX</button>
        <span data-qscenes></span>
        <label>Card seed <input type="number" min="0" step="1" value="400119" data-qseed></label>
        <button type="button" class="tool" data-qstop>Stop QNX</button>
      </div>
      <div class="lv-grid">
        <div class="lv-stage" data-qstage><p class="lv-hint" data-qhint>The arm appears here once QNX is driving it.</p>
          <div class="lv-hud"><span data-qmode></span><span>[QNX] event order only, no timing</span></div></div>
        <div class="lv-side">
          <p class="insp-k">What happened on the target</p>
          <ol class="lv-log" data-qlog></ol>
        </div>
      </div>
      <p class="insp-k lv-con-h">QNX console <span class="lv-sub">as the guest printed it; lines with timing are removed</span></p>
      <pre class="lv-console" data-qcon></pre>
    </div>
    <div class="lv-on" data-on hidden>
      <div class="lv-ctl">
        <label>Seed <input type="number" min="0" step="1" data-seed></label>
        <label>Card <select data-dist></select></label>
        <label>Forks <select data-forks><option value="first">First ask</option><option value="all">Every ask</option><option value="none">None</option></select></label>
        <span class="seg" role="group" aria-label="Speed" data-speed>${[["1", "1×"], ["2", "2×"], ["4", "4×"], ["0", "Max"]].map(([v, l], i) => `<button type="button" data-v="${v}" aria-pressed="${i === 0}">${l}</button>`).join("")}</span>
        <button type="button" class="tool" data-rand>Random seed</button>
        <button type="button" class="lv-run" data-run>Run live</button>
      </div>
      <p class="lv-seeds" data-seeds></p>
      <div class="lv-grid">
        <div class="lv-stage" data-stage><p class="lv-hint" data-hint>Pick a seed and press Run live.</p>
          <div class="lv-hud"><span data-hud-mode></span><span class="mono" data-hud-tick></span></div></div>
        <div class="lv-side">
          <p class="insp-k">Ask rule <span class="lv-sub" data-score-name></span></p>
          <svg class="lv-spark" viewBox="0 0 300 80" preserveAspectRatio="none" data-spark aria-label="Help score over time"></svg>
          <p class="insp-k">Safety core</p>
          <div class="lv-modes" data-modes></div>
          <p class="insp-k">Ghost forks <span class="lv-sub" data-fork-sub></span></p>
          <div class="lv-forks" data-forks-grid></div>
          <div class="lv-verdict" data-verdict></div>
        </div>
      </div>
      <div class="lv-scrub" data-scrub hidden><label><span class="sr-only">Replay tick</span><input type="range" min="0" value="0" data-range></label><span class="mono" data-rtick></span></div>
      <div class="lv-bottom">
        <div><p class="insp-k">Events</p><ol class="lv-log" data-log></ol></div>
        <div><p class="insp-k">Against the committed evidence</p><div data-parity><p class="lv-muted">Seeds the evaluation also ran are checked here, file by file, when the run ends.</p></div></div>
      </div>
    </div>
  </div>`;
  const $ = <T extends Element = HTMLElement>(s: string) => el.querySelector<T>(s)!;
  el.querySelectorAll<HTMLButtonElement>("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy!); b.textContent = "Copied"; } catch { b.textContent = "Select it"; }
    setTimeout(() => (b.textContent = "Copy"), 1400);
  }));

  let autoRan = false;
  let health: Health | null = null, ctl: AbortController | null = null, viewer: ReplayViewer | null = null, disposed = false;
  const setConn = (s: "off" | "trying" | "on" | "busy", text: string) => { $("[data-dot]").dataset.s = s; $("[data-state]").textContent = text; };

  const connect = async () => {
    base = $<HTMLInputElement>("[data-url]").value.trim().replace(/\/+$/, "");
    setConn("trying", "Connecting…");
    try {
      const r = await fetch(`${base}/api/health`, { cache: "no-store" });
      health = await r.json();
      if (!health?.ok) throw new Error("unexpected reply");
      if (bodies && health.bodies.join() !== bodies.names.join()) throw new Error("the server's body list differs from this site's scene; rebuild the site from the same checkout");
      store.set("ls-live-url", base); store.set("ls-live-auto", "1");
      setConn("on", `Live · model ${health.model} ${short(health.model_sha256)} · ${health.rate_hz} Hz`);
      $("[data-off]").hidden = true; $("[data-target-bar]").hidden = false; showTarget(store.get("ls-live-target") === "qnx" ? "qnx" : "host");
      $<HTMLSelectElement>("[data-dist]").innerHTML = health.dists.map((d) => `<option>${esc(d)}</option>`).join("");
      const seed = $<HTMLInputElement>("[data-seed]");
      const qs = query.get("seed");
      if (qs && /^\d+$/.test(qs)) { seed.value = qs; showTarget("host"); }
      if (!seed.value) seed.value = String(health.committed[0] ?? health.heldout_seeds[0]);
      if (query.get("run") === "1" && !autoRan) { autoRan = true; setTimeout(() => run(), 0); }
      $("[data-seeds]").innerHTML = health.committed.length ? `Seeds the evaluation also ran (results checked bit for bit): ${health.committed.map((s) => `<button type="button" data-pick="${s}">${s}</button>`).join("")}` : "";
      el.querySelectorAll<HTMLButtonElement>("[data-pick]").forEach((b) => b.addEventListener("click", () => { seed.value = b.dataset.pick!; $<HTMLSelectElement>("[data-dist]").value = "perturbed"; }));
    } catch (e) {
      health = null;
      setConn("off", `No live server at ${base} (${e instanceof Error ? e.message : String(e)})`);
      $("[data-off]").hidden = false; $("[data-on]").hidden = true; $("[data-qnx]").hidden = true; $("[data-target-bar]").hidden = true;
    }
  };
  $("[data-connect]").addEventListener("click", connect);
  $<HTMLInputElement>("[data-url]").addEventListener("keydown", (e) => { if (e.key === "Enter") connect(); });
  el.querySelectorAll<HTMLButtonElement>("[data-speed] button").forEach((b) => b.addEventListener("click", () =>
    el.querySelectorAll("[data-speed] button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)))));
  $("[data-rand]").addEventListener("click", () => {
    // 900000..999999 is outside every seed pool in the pre-registration, so a random seed is always a new episode
    $<HTMLInputElement>("[data-seed]").value = String(900000 + Math.floor(Math.random() * 100000));
  });

  // ---------------- QNX target ----------------
  let qctl: AbortController | null = null, qviewer: ReplayViewer | null = null, qbuf: Float32Array | null = null;
  const qlog = (html: string, tone = "") => { const li = document.createElement("li"); li.className = tone; li.innerHTML = html; $("[data-qlog]").prepend(li); };
  const qcon = (line: string) => {
    const c = $("[data-qcon]"); c.textContent += line + "\n";
    const lines = c.textContent!.split("\n"); if (lines.length > 500) c.textContent = lines.slice(-500).join("\n");
    c.scrollTop = c.scrollHeight;
  };
  const qstatus = async () => {
    const st = await fetch(`${base}/api/qnx/status`, { cache: "no-store" }).then((r) => r.json()).catch(() => null);
    const el2 = $("[data-qnx-state]");
    if (!st) { el2.textContent = "The live server did not answer."; return null; }
    if (!st.image || !st.secure) {
      el2.innerHTML = `No secure QNX image on this machine. It needs your own QNX SDP 8.0 (free non-commercial licence): <code>QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh</code>, then come back. Nothing from the SDP is in this repository.`;
      $<HTMLButtonElement>("[data-qboot]").disabled = true;
      return st;
    }
    el2.textContent = st.booted ? "QNX 8.0 is running in QEMU (secure image). Pick a scene." : "The secure QNX 8.0 image is built. Boot it in QEMU (pure emulation, so this takes a few minutes).";
    $<HTMLButtonElement>("[data-qboot]").hidden = st.booted;
    $("[data-qscenes]").innerHTML = Object.entries(st.scenes as Record<string, { title: string; what: string }>).map(([k, v]) =>
      `<button type="button" class="tool" data-qscene="${esc(k)}" title="${esc(v.what)}" ${st.booted ? "" : "disabled"}>${esc(v.title)}</button>`).join(" ");
    el.querySelectorAll<HTMLButtonElement>("[data-qscene]").forEach((b) => b.addEventListener("click", () => qrun(`scene?name=${encodeURIComponent(b.dataset.qscene!)}&seed=${Math.max(0, Math.floor(+$<HTMLInputElement>("[data-qseed]").value || 0))}`)));
    return st;
  };
  const qpose = async (b64: string) => {
    const p = f32(b64);
    if (!qviewer && webglOk && health) {
      const { ReplayViewer } = await import("../viewer/replay");
      qbuf = new Float32Array(p.length * 2); qbuf.set(p, 0); qbuf.set(p, p.length);
      const v = new ReplayViewer($("[data-qstage]"));
      await v.load(health.bodies, qbuf, null, null, null);
      qviewer = v; $("[data-qhint]").hidden = true;
    }
    if (qviewer && qbuf) { qbuf.set(p, 0); qviewer.setFrame(0); }
  };
  let webglOk = true;
  const qrun = async (path: string) => {
    qctl?.abort(); qctl = new AbortController();
    el.querySelectorAll<HTMLButtonElement>("[data-qscene], [data-qboot]").forEach((b) => (b.disabled = true));
    try {
      await stream(`${base}/api/qnx/${path}`, qctl.signal, (ev, d) => {
        if (disposed) return;
        if (ev === "console") qcon(d.line);
        else if (ev === "pose") qpose(d.pose);
        else if (ev === "scene") { $("[data-qlog]").innerHTML = ""; qlog(`<b>${esc(d.title)}</b>. ${esc(d.what)}`); }
        else if (ev === "step") qlog(d.type ? `QNX: <code>${esc(d.type)}</code>` : d.wait ? `Waiting for the policy's <b>${esc(d.wait)}</b> event…` : `HOST: ${esc(d.host)}`, d.host ? "dim" : "");
        else if (ev === "event") {
          const e = d.event;
          if (e === "help") qlog(`The policy asks for help: <b>${esc(d.trigger)}</b> trigger, detector ${(+d.detector_score).toFixed(2)} over ${(+d.threshold).toFixed(2)} (task tick ${d.task_tick}).`, "amber");
          else if (e === "resolved") qlog(`The console resolved the request; the policy runs again.`, "acc");
          else if (e === "ready") qlog(`Policy started as <b>policy_t</b> (${esc(d.detector ?? "")}).`);
        } else if (ev === "mode") { $("[data-qmode]").innerHTML = `rt_core <b data-mode="${esc(d.mode)}">${esc(d.mode)}</b>`; qlog(`rt_core mode <b>${esc(d.mode)}</b>`, d.mode === "HELP" || d.mode === "HOLD" ? "amber" : d.mode === "HUMAN" ? "violet" : ""); }
        else if (ev === "reason") qlog(`reason <b>${esc(d.reason)}</b>`);
        else if (ev === "blocked") qlog(`pidin: the policy thread is <b>REPLY</b>-blocked on rt_core (held).`, "amber");
        else if (ev === "booted") qlog(`QNX booted; console prepared.`, "acc");
        else if (ev === "error") qlog(`Error: ${esc(d.error)}`, "bad");
        else if (ev === "done") qlog(`Scene finished.`);
      });
    } catch (e) {
      if ((e as Error).name !== "AbortError") qlog(`Failed: ${esc(e instanceof Error ? e.message : String(e))}`, "bad");
    }
    await qstatus();
  };
  $("[data-qboot]").addEventListener("click", () => qrun("boot"));
  $("[data-qstop]").addEventListener("click", async () => { qctl?.abort(); await fetch(`${base}/api/qnx/stop`).catch(() => null); qviewer?.dispose(); qviewer = null; $("[data-qhint]").hidden = false; await qstatus(); });
  const showTarget = (t: "host" | "qnx") => {
    store.set("ls-live-target", t);
    el.querySelectorAll<HTMLButtonElement>("[data-target]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.target === t)));
    $("[data-on]").hidden = t !== "host"; $("[data-qnx]").hidden = t !== "qnx";
    if (t === "qnx") import("../viewer/replay").then((m) => { webglOk = m.webglAvailable(); }).then(qstatus);
  };
  el.querySelectorAll<HTMLButtonElement>("[data-target]").forEach((b) => b.addEventListener("click", () => showTarget(b.dataset.target as "host" | "qnx")));

  // ---------------- one run ----------------
  const run = async () => {
    if (!health) return;
    ctl?.abort(); ctl = new AbortController();
    const seed = Math.max(0, Math.floor(+$<HTMLInputElement>("[data-seed]").value || 0));
    const dist = $<HTMLSelectElement>("[data-dist]").value, forks = $<HTMLSelectElement>("[data-forks]").value;
    const speed = el.querySelector<HTMLButtonElement>('[data-speed] [aria-pressed="true"]')?.dataset.v ?? "1";
    const runBtn = $<HTMLButtonElement>("[data-run]");
    runBtn.disabled = true; runBtn.textContent = "Running…";
    const log = $("[data-log]"), spark = $("[data-spark]"), modes = $("[data-modes]"), grid = $("[data-forks-grid]");
    log.innerHTML = ""; modes.innerHTML = ""; grid.innerHTML = ""; $("[data-verdict]").innerHTML = ""; $("[data-scrub]").hidden = true;
    $("[data-parity]").innerHTML = `<p class="lv-muted">${health.committed.includes(seed) && dist === "perturbed" ? "This seed is committed evidence: the run will be compared with it when it ends." : "This seed is not in the committed evidence, so there is nothing to compare it with: it is a new run."}</p>`;
    $("[data-hint]").hidden = true;
    const line = (html: string, tone = "") => { const li = document.createElement("li"); li.className = tone; li.innerHTML = html; log.prepend(li); };
    const nB = health.bodies.length, per = nB * 7, MAXF = 2400;
    let real = new Float32Array(MAXF * per), frames = 0, threshold = health.threshold, lastMode = "", modeStart = 0, deadline: number | null = null;
    const sw: { t: number; v: number | null }[] = [], asks: number[] = [];
    let ghost = null as { start: number; poses: Float32Array } | null, help = null as [number, number] | null, T = 400;
    viewer?.dispose(); viewer = null;
    const stage = $("[data-stage]");
    const { ReplayViewer, webglAvailable } = await import("../viewer/replay");
    const drawSpark = (upto: number) => {
      const pts = sw.filter((p) => p.v !== null) as { t: number; v: number }[];
      const hi = Math.max(threshold * 1.4, ...pts.map((p) => p.v)), X = (t: number) => (t / Math.max(1, T)) * 300, Y = (v: number) => 76 - (v / hi) * 72;
      spark.innerHTML = `<path class="thr" d="M0 ${Y(threshold)}H300"/>` +
        (pts.length ? `<path class="sw" d="${pts.map((p, i) => `${i && p.t - pts[i - 1].t <= 1 ? "L" : "M"}${X(p.t).toFixed(1)} ${Y(p.v).toFixed(1)}`).join("")}"/>` : "") +
        (deadline !== null ? `<path class="dl" d="M${X(deadline)} 0V80"/>` : "") +
        asks.map((t) => `<path class="ask" d="M${X(t)} 2V78"/>`).join("") + `<path class="now" d="M${X(upto)} 0V80"/>`;
    };
    const modeSeg = (m: string, from: number, to: number) => {
      let s = modes.querySelector<HTMLElement>(`[data-from="${from}"]`);
      if (!s) { s = document.createElement("i"); s.dataset.from = String(from); s.className = MODE_TONE[m] ?? "dim"; s.title = `${m} from tick ${from}`; modes.append(s); }
      s.style.left = `${(from / T) * 100}%`; s.style.width = `${Math.max(0.4, ((to - from + 1) / T) * 100)}%`;
    };
    const cells: Record<string, HTMLElement[]> = {};
    try {
      await stream(`${base}/api/run?seed=${seed}&dist=${encodeURIComponent(dist)}&speed=${speed}&forks=${forks}`, ctl.signal, async (ev, d) => {
        if (disposed) return;
        if (ev === "start") {
          threshold = d.threshold; deadline = d.ask_rule?.deadline ?? null;
          $("[data-score-name]").textContent = `${d.ask_rule?.score ?? "score"} against its calibrated threshold${deadline !== null ? `; dashed: the deadline at tick ${deadline}` : ""}`;
          const p0 = f32(d.pose0);
          for (let f = 0; f < MAXF; f++) real.set(p0, f * per);
          frames = 1;
          const fx = (d.card?.perturbations ?? []).concat(d.card?.faults ?? []).map((e: any) => e.kind).join(", ");
          line(`Seed <b>${d.seed}</b>, ${esc(d.dist)} card${fx ? `: ${esc(fx)}` : ""}. Model ${esc(d.model)} <span class="mono">${short(d.model_sha256)}</span>.`);
          if (webglAvailable() && bodies) {
            const v = new ReplayViewer(stage);
            await v.load(health!.bodies, real, null, null, null);
            if (disposed) { v.dispose(); return; }
            viewer = v; stage.classList.add("live");
          }
        } else if (ev === "tick") {
          const t = d.t as number;
          real.set(f32(d.pose), t * per);
          frames = Math.max(frames, t + 1);
          if (t >= T) T = t + 50;
          sw.push({ t, v: d.score });
          if (d.mode !== lastMode) { lastMode = d.mode; modeStart = t; line(`Tick ${t}: safety core <b class="${MODE_TONE[d.mode] ?? ""}">${esc(d.mode)}</b>`); }
          modeSeg(d.mode, modeStart, t);
          $("[data-hud-mode]").innerHTML = `Safety core <b data-mode="${esc(d.mode)}">${esc(d.mode)}</b>`;
          $("[data-hud-tick]").textContent = `tick ${t}`;
          drawSpark(t);
          if (viewer) { viewer.setFrame(t); viewer.setHeld(d.mode === "HELP" || d.mode === "HOLD"); }
        } else if (ev === "ask") {
          asks.push(d.tick); help = help ?? [d.tick, d.tick + d.latency_ticks];
          sw.push({ t: d.tick, v: d.score }); sw.sort((a, b) => a.t - b.t);
          const why = d.score > threshold ? `${(+d.score).toFixed(2)} over the threshold ${threshold.toFixed(2)}` : deadline !== null && d.tick >= deadline ? `the deadline at tick ${deadline}` : `forced`;
          line(`Tick ${d.tick}: the policy asks for help (${why}). The arm is held.`, "amber");
        } else if (ev === "episode") {
          T = Math.max(d.ticks, 1); drawSpark(d.ticks);
          real = real.slice(0, d.frames * per); frames = d.frames;
          line(`Episode over at tick ${d.ticks}: ${d.success ? "the cube reached the target" : esc(String(d.reason).replace(/_/g, " "))}. ${d.n_asks} ask${d.n_asks === 1 ? "" : "s"}. Hash-chained log head <span class="mono">${short(d.log_head)}</span>.`, d.success ? "acc" : "bad");
          if (d.n_asks && forks !== "none") $("[data-fork-sub]").textContent = `${health!.fork.K} with nobody answering, ${health!.fork.K} with help`;
          else $("[data-fork-sub]").textContent = d.n_asks ? "skipped" : "no ask, so nothing to fork";
        } else if (ev === "fork") {
          const key = `${d.i}${d.branch}`;
          if (!cells[`${d.i}A`]) {
            const wrap = document.createElement("div"); wrap.className = "lv-fork";
            wrap.innerHTML = `<p>Ask ${d.i + 1}</p><div><span>Alone</span><span data-row="${d.i}A"></span></div><div><span>Helped</span><span data-row="${d.i}B"></span></div>`;
            grid.append(wrap); cells[`${d.i}A`] = []; cells[`${d.i}B`] = [];
          }
          const c = document.createElement("i"); c.className = d.success ? "ok" : "no"; c.title = `${d.branch === "A" ? "nobody answers" : "help"}, fork ${d.k}: ${d.success ? "success" : "failure"} (ends tick ${d.end_tick})`;
          grid.querySelector(`[data-row="${key}"]`)!.append(c); cells[key].push(c);
        } else if (ev === "ghost") {
          if (d.i === 0) ghost = { start: d.start_tick, poses: f32(d.poses) };
          line(`Ask ${d.i + 1}: ghost fork from tick ${d.start_tick} ${d.success ? "succeeds" : `fails (${esc(String(d.reason).replace(/_/g, " "))})`}.`, "ice");
        } else if (ev === "verdict") {
          const word = String(d.verdict).replace(/_/g, " ").toLowerCase();
          $("[data-verdict]").insertAdjacentHTML("beforeend", `<p><i class="vd ${({ justified: "acc", too_late: "bad", unnecessary: "amber" } as Record<string, string>)[d.verdict.toLowerCase()] ?? "violet"}"></i><b>${esc(word[0].toUpperCase() + word.slice(1))}</b> ask ${d.i + 1}: alone ${d.alone.k_success}/${d.K}, with help ${d.help.k_success}/${d.K}${d.expanded ? " (expanded)" : ""}</p>`);
          line(`Ask ${d.i + 1}: verdict <b>${esc(d.verdict)}</b>.`, "acc");
        } else if (ev === "parity") {
          const head = d.all_match
            ? `Bit-identical to the committed evidence (computed on ${esc(d.live_on)}, where it was recorded).`
            : d.outcome_match
              ? `Same outcome as the committed evidence. The poses differ only in floating-point bits: computed on ${esc(d.live_on)}, recorded on ${esc(d.recorded_on ?? "another platform")}.`
              : `Differs from the committed evidence. Computed on ${esc(d.live_on)}; the evidence was recorded on ${esc(d.recorded_on ?? "another platform")}.`;
          const note = d.same_platform ? "" : `<p class="lv-muted">Replays are bit-exact on the platform that recorded them. This simulation is contact-rich and chaotic, so last-bit float differences between MuJoCo, NumPy and libm builds on another platform can grow into a different episode. Run <code>make live</code> on ${esc(d.recorded_on ?? "the recording platform")} for a bit-for-bit comparison.</p>`;
          $("[data-parity]").innerHTML = `<p class="lv-par ${d.all_match || d.outcome_match ? "acc" : d.same_platform ? "bad" : "amber"}">${head}</p>${note}
            <ul class="lv-checks">${d.checks.map((c: any) => `<li class="${c.match ? "acc" : c.level === "bytes" && d.outcome_match ? "dim" : "bad"}"><b>${c.match ? "Match" : "Differs"}</b> <span class="lv-lvl">${esc(c.level)}</span> ${esc(c.what)} <code>${esc(c.file)}</code><span class="mono">${esc(c.live.length === 64 ? short(c.live) : c.live)}</span></li>`).join("")}</ul>`;
        } else if (ev === "error") {
          line(`Server error: ${esc(d.error)}`, "bad");
        } else if (ev === "done") {
          line(`Done in ${d.elapsed_s} s, computed live.`);
        }
      });
      // replay: the recorded run and its first ghost on one slider
      const cur = viewer as ReplayViewer | null;
      if (cur && !disposed) {
        cur.dispose(); viewer = null;
        const v = new ReplayViewer(stage);
        const g = ghost as { start: number; poses: Float32Array } | null;
        await v.load(health.bodies, real, g?.poses ?? null, g?.start ?? null, help);
        viewer = v;
        const len = Math.max(frames, g ? g.start + g.poses.length / per : 0);
        const range = $<HTMLInputElement>("[data-range]"), rt = $("[data-rtick]");
        range.max = String(len - 1); range.value = String(len - 1);
        const show = () => { v.setFrame(+range.value); rt.textContent = `tick ${range.value}${g && +range.value >= g.start ? " · ghost forked" : ""}`; };
        range.oninput = show; show();
        $("[data-scrub]").hidden = false;
      }
    } catch (e) {
      if ((e as Error).name !== "AbortError") line(`Run failed: ${esc(e instanceof Error ? e.message : String(e))}`, "bad");
    } finally {
      runBtn.disabled = false; runBtn.textContent = "Run live";
    }
  };
  $("[data-run]").addEventListener("click", run);
  // reconnect on its own only if this browser has reached a live server before (no probe on a first visit)
  if (known || store.get("ls-live-auto") === "1" || query.get("live")) connect();
  return () => { disposed = true; ctl?.abort(); qctl?.abort(); viewer?.dispose(); qviewer?.dispose(); };
}
