// HELP inbox: a replay of one held HELP request from the committed QNX secure-lane evidence, as an operator
// would see it. Steps come from decision_log.jsonl (rt-core's hash-chained log) in log order; the policy
// thread's kernel state comes from the trace-order file of the same request. Order only: no timing, and no
// tick values from the QNX lane are shown.
import { getQnxLane, getQnxTrace, type DecisionRecord, type Manifest, type QnxTrace } from "../data";
import { qnxLaneKey, qnxOrderLane } from "../ui/qnxlane";
import { beatIcon, chip, emptyState, envChip, esc, setTitle, type BeatIcon } from "../ui/ui";

interface Step { key: string; icon: BeatIcon; title: string; body: string; status: string; tone: "help" | "review" | "ok" | "flat"; rec: DecisionRecord; anchors: string[] }

function policyStateAfter(tr: QnxTrace | null, anchor: string | undefined): string | null {
  if (!tr || !anchor || tr.anchors[anchor] === undefined) return null;
  const i = tr.anchors[anchor];
  const pol = tr.events.filter((e) => e.actor === "policy" && e.i <= i);
  const last = pol[pol.length - 1];
  if (!last) return null;
  const held = last.event === "REPLY" && last.i === tr.anchors.policy_reply_blocked;
  return held ? "REPLY-blocked on rt-core (held reply)" : last.event;
}

export default async function operator(el: HTMLElement, man: Manifest | null) {
  setTitle("HELP inbox");
  const head = `<header class="page-head"><h1>HELP inbox</h1>
    <p>A replay of one recorded help request on the QNX target, step by step, as the operator console sees it. Nothing here is live: every step is a record in the committed evidence.</p>
    <nav class="subnav" aria-label="QNX pages"><a href="#/qnx">QNX target</a><a href="#/operator" aria-current="page">HELP inbox replay</a><a href="#/faults">Host fault matrix</a></nav></header>`;
  const [ln, tr] = await Promise.all([getQnxLane(man), getQnxTrace(man)]);
  const att = ln?.lane?.help_traced?.attempts?.[0] ?? ln?.lane?.help_held?.attempts?.[0];
  const hev = att?.help_events?.[0];
  if (!ln || !att || !hev) {
    el.innerHTML = head + emptyState("No held HELP recorded on the QNX lane", "The secure QNX lane writes <code>evidence/qnx/x86_64-tcg-secure/lane.json</code> and <code>decision_log.jsonl</code>.", "make qnx-lanes");
    return;
  }
  const log = [...ln.log].sort((a, b) => a.seq - b.seq);
  const start = log.findIndex((r) => r.kind === "HELP" && r.tick === hev.tick);
  const steps: Step[] = [];
  if (start >= 0) {
    const h = log[start];
    const sc = h.inputs?.score_e6, th = h.inputs?.threshold_e6;
    steps.push({ key: "arrive", icon: "ask", status: "Held", tone: "help", rec: h, anchors: ["help_send", "policy_reply_blocked"],
      title: "Request arrives; the arm is held",
      body: `The policy sends HELP${typeof sc === "number" && typeof th === "number" ? ` (score ${(sc / 1e6).toFixed(3)} over threshold ${(th / 1e6).toFixed(3)})` : ""}. rt-core moves ${esc(h.decision?.from ?? "?")} to ${esc(h.decision?.to ?? "?")} and does not reply, so the policy stays blocked and no policy command reaches the arm.` });
    for (const r of log.slice(start + 1)) {
      const op = r.inputs?.op;
      if ((r.kind === "TAKEOVER" || r.kind === "RESOLVE") && op === "TAKE") {
        steps.push({ key: "take", icon: "takeover", status: "Taken", tone: "review", rec: r, anchors: ["takeover_take"],
          title: "Operator: TAKE", body: `The console takes control: ${esc(r.decision?.from)} to ${esc(r.decision?.to)}${r.inputs?.permitted ? "; the security policy permitted the call" : ""}.` });
      } else if (r.kind === "TAKEOVER" && op && op !== "TAKE" && op !== "RESOLVE") {
        steps.push({ key: `cmd-${r.seq}`, icon: "takeover", status: "Taken", tone: "review", rec: r, anchors: [],
          title: `Operator: ${esc(op)}`, body: `Console ${esc(op)}: ${esc(r.decision?.from)} to ${esc(r.decision?.to)}, reason ${esc(r.reason)}.` });
      } else if (r.kind === "RESOLVE") {
        steps.push({ key: "resolve", icon: "test", status: "Resolved", tone: "ok", rec: r, anchors: ["takeover_resolve", "policy_ready"],
          title: `Operator: RESOLVE${r.decision?.released ? ` (${esc(r.decision.released)})` : ""}`,
          body: `The request is answered. rt-core moves ${esc(r.decision?.from)} to ${esc(r.decision?.to)} and replies to the blocked policy.` });
      } else if (r.kind === "MODE" && r.decision?.to === "POLICY" && steps.some((s) => s.key === "resolve")) {
        steps.push({ key: "release", icon: "policy", status: "Released", tone: "flat", rec: r, anchors: ["help_replied"],
          title: "Release: the policy drives again", body: `The policy's next command is accepted: ${esc(r.decision?.from)} to POLICY.` });
        break;
      } else if (r.kind === "HELP") break;
    }
  }
  if (!steps.length) {
    el.innerHTML = head + emptyState("The held HELP is not in the decision log", "lane.json names a HELP that decision_log.jsonl does not contain.", "make qnx-lanes");
    return;
  }
  const card = att.card ?? {};
  const trig = ln.lane?.help_traced?.help_trigger ?? ln.lane?.help_held?.help_trigger;

  el.innerHTML = head + `
  <p class="replay-note">${chip("Replay of recorded evidence", "flat")} ${envChip("QNX")} Steps are shown in decision-log order (record sequence numbers), never with times.
    The log records console commands; in this lane they were issued by the lane's test script <span class="nowrap">(<code>qnx/target_lane.py</code>),</span> not by a person.</p>
  <div class="inbox">
    <aside class="inbox-list" aria-label="Inbox">
      <h2>Inbox</h2>
      <article class="req" data-req>
        <header>${beatIcon("ask")}<b>Help requested</b><span data-status>${chip(steps[0].status, steps[0].tone)}</span></header>
        <dl>
          <div><dt>Scenario</dt><dd class="mono">${esc(card.card_name ?? card.seed ?? "?")}</dd></div>
          ${Array.isArray(card.faults) && card.faults.length ? `<div><dt>Injected faults</dt><dd class="mono">${esc(card.faults.join(", "))}</dd></div>` : ""}
          ${trig ? `<div><dt>Asked by</dt><dd class="mono">${esc(trig)}${hev.trigger ? ` (${esc(hev.trigger)})` : ""}</dd></div>` : ""}
          ${typeof hev.detector_score === "number" && typeof hev.threshold === "number" ? `<div><dt>Score / threshold</dt><dd class="mono">${hev.detector_score.toFixed(3)} / ${hev.threshold.toFixed(3)}</dd></div>` : ""}
          <div><dt>Policy thread</dt><dd data-kstate>—</dd></div>
        </dl>
      </article>
      <p class="src-line">Sources: <span class="mono">evidence/${esc(ln.dir)}/lane.json</span>, <span class="mono">decision_log.jsonl</span>${tr ? `, <span class="mono">evidence/${esc(tr.file)}</span>` : ""}</p>
    </aside>
    <section class="inbox-steps" aria-label="Replay steps">
      <div class="step-ctl">
        <button class="btn ghost" type="button" data-prev>Previous step</button>
        <button class="btn" type="button" data-next>Next step</button>
        <span class="mono muted" data-pos aria-live="polite"></span>
      </div>
      <ol class="steps2" role="list">${steps.map((s, i) => `
        <li data-step="${i}">
          <span class="st-ic">${beatIcon(s.icon)}</span>
          <div><h3>${s.title}</h3><p>${s.body}</p><p class="mono muted small">decision_log seq ${s.rec.seq} · ${esc(s.rec.kind)} · reason ${esc(s.rec.reason ?? "?")}</p></div>
        </li>`).join("")}</ol>
      <p class="src-line">Whether this ask was needed is judged by ghost forks on the host build ${envChip("HOST")}, not on the target. <a href="#/">See one judged in the Incident Scrubber</a>.</p>
    </section>
  </div>
  ${tr ? `<section class="qnx-sec" aria-labelledby="k-h"><h2 id="k-h">The same request in the kernel trace</h2><p>Kernel event order, not time. ${envChip("QNX")}</p>${qnxLaneKey()}${qnxOrderLane(tr)}</section>` : ""}`;

  let cur = 0;
  const items = [...el.querySelectorAll<HTMLElement>("[data-step]")];
  const show = (i: number) => {
    cur = Math.max(0, Math.min(steps.length - 1, i));
    items.forEach((li, k) => { li.classList.toggle("done", k < cur); li.classList.toggle("now", k === cur); li.classList.toggle("todo", k > cur); });
    const s = steps[cur];
    el.querySelector("[data-status]")!.innerHTML = chip(s.status, s.tone);
    el.querySelector("[data-kstate]")!.textContent = policyStateAfter(tr, s.anchors[s.anchors.length - 1]) ?? "not in the trace window";
    el.querySelector("[data-pos]")!.textContent = `step ${cur + 1} of ${steps.length}`;
    (el.querySelector("[data-prev]") as HTMLButtonElement).disabled = cur === 0;
    (el.querySelector("[data-next]") as HTMLButtonElement).disabled = cur === steps.length - 1;
  };
  el.querySelector("[data-prev]")!.addEventListener("click", () => show(cur - 1));
  el.querySelector("[data-next]")!.addEventListener("click", () => show(cur + 1));
  items.forEach((li, k) => li.addEventListener("click", () => show(k)));
  show(0);
}
