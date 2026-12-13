// Unit tests for the pure incident model and featured-incident selection, against the committed evidence.
//   npm test            (node --test with TypeScript type stripping; no extra dependencies)
// Skips (does not fail) when evidence/ is absent, e.g. in a fixture-only checkout.
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { buildIncidentModel, captionAt, isHeld, modeAt, operatorLabel } from "../src/incident/model.ts";
import { selectFeatured } from "../src/incident/select.ts";

const EV = fileURLToPath(new URL("../../evidence/", import.meta.url));
const have = existsSync(join(EV, "incidents"));
const bodies = have ? JSON.parse(readFileSync(join(EV, "bodies.json"), "utf8")) : null;
const per = bodies ? (bodies.n_bodies ?? bodies.bodies.length) * 7 * 4 : 0;

function load(id) {
  const d = join(EV, "incidents", id);
  const rd = (f) => JSON.parse(readFileSync(join(d, f), "utf8"));
  const log = readFileSync(join(d, "log.jsonl"), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)).filter((r) => r.kind === "MODE" || r.kind === "CLAMP");
  const verdict = rd("verdict.json");
  const ci = JSON.parse(readFileSync(join(EV, "ci", "v1_vs_v2.json"), "utf8"));
  const row = ci.cards.find((c) => c.card_id === verdict.card_id);
  const gate = row ? { id: row.card_id, name: row.name, verdict: row.verdict, v1: { k: row.v1.k, n: row.v1.n, ci: row.v1.wilson95, ciDerived: false }, v2: { k: row.v2.k, n: row.v2.n, ci: row.v2.wilson95, ciDerived: false }, raw: row } : null;
  const frames = (f) => (existsSync(join(d, f)) ? statSync(join(d, f)).size / per : 0);
  return { verdict, m: buildIncidentModel({ id, events: rd("events.json"), verdict, card: rd("card.json"), log, gate, realFrames: frames("real.f32"), ghostFrames: frames("ghost.f32") }) };
}

test("620021-ask0: ghost runs past the real episode to its own end tick", { skip: !have }, () => {
  const { verdict, m } = load("heldout-620021-ask0");
  assert.equal(m.realEnd, verdict.episode_outcome.ticks);         // 217
  assert.equal(m.ghostStart, verdict.ghost_start_tick);            // 19
  assert.equal(m.ghostEnd, verdict.ghost_outcome.end_tick);        // 400, from the pose file length
  assert.equal(m.t1, Math.max(m.realEnd, m.ghostEnd));
  assert.ok(m.ghostEnd > m.realEnd, "ghost is longer than the real run");
});

test("620021-ask0: modes, held window and operator come from the logs, not constants", { skip: !have }, () => {
  const { m } = load("heldout-620021-ask0");
  assert.equal(modeAt(m, 0), "HOLD");
  assert.equal(modeAt(m, 10), "POLICY");
  assert.equal(modeAt(m, m.askTick), "HELP");
  assert.ok(isHeld(m, m.askTick));
  assert.deepEqual(m.helpWindow, { from: 19, to: 54 });           // HELP until the logged HUMAN transition
  assert.equal(m.operator.by, "oracle");
  assert.equal(m.operator.label, "Scripted operator (oracle)");
  assert.equal(modeAt(m, m.realEnd + 1), null);                    // after the episode: no mode
  assert.equal(m.gate.verdict, "still_failing");
  assert.match(captionAt(m, m.t1).text, /v1 0\/10, v2 0\/10\. Still failing/);
  assert.doesNotMatch(captionAt(m, 60).text, /human (took|answered)/i);
  assert.match(captionAt(m, 60).text, /scripted operator \(oracle\)/);
});

test("620028-ask1: a two-frame ghost and no takeover", { skip: !have }, () => {
  const { verdict, m } = load("heldout-620028-ask1");
  assert.equal(m.ghostEnd, verdict.ghost_outcome.end_tick);
  assert.equal(m.ghostEnd - m.ghostStart, 1);
  assert.equal(m.operator, null);
  assert.equal(m.beats.find((b) => b.key === "takeover").tick, null);
  assert.equal(m.verdict, "UNNECESSARY");
});

test("operatorLabel never says human for the oracle", () => {
  assert.equal(operatorLabel("oracle"), "Scripted operator (oracle)");
  assert.equal(operatorLabel(null), "Operator");
});

test("featured selection applies the stated rules", () => {
  const mk = (id, v, cid, split = "heldout") => ({ id, verdict: { verdict: v, card_id: cid }, card: { split } });
  const items = [mk("heldout-1-ask0", "TOO_LATE", "a"), mk("heldout-2-ask0", "TOO_LATE", "b"), mk("heldout-0-ask0", "JUSTIFIED", "c"), mk("seen-0", "UNNECESSARY", "d", "seen")];
  const rows = [{ id: "a", verdict: "unchanged" }, { id: "b", verdict: "fixed" }, { id: "c", verdict: "still_failing" }, { id: "d", verdict: "fixed" }];
  const f = selectFeatured(items, rows);
  assert.deepEqual(f.map((x) => [x.verdict, x.item.id]), [["JUSTIFIED", "heldout-0-ask0"], ["TOO_LATE", "heldout-2-ask0"]]);
});

test("featured selection on the committed evidence", { skip: !have }, () => {
  const ids = readFileSync(join(EV, "summary.json"), "utf8") && JSON.parse(readFileSync(join(EV, "summary.json"), "utf8")).incidents.map((i) => i.id);
  const items = ids.map((id) => ({ id, verdict: JSON.parse(readFileSync(join(EV, "incidents", id, "verdict.json"), "utf8")), card: JSON.parse(readFileSync(join(EV, "incidents", id, "card.json"), "utf8")) }));
  const ci = JSON.parse(readFileSync(join(EV, "ci", "v1_vs_v2.json"), "utf8"));
  const f = selectFeatured(items, ci.cards.map((c) => ({ id: c.card_id, verdict: c.verdict })));
  const late = f.find((x) => x.verdict === "TOO_LATE");
  if (late) assert.equal(late.row.verdict, "fixed");
  for (const x of f) assert.equal(x.item.card.split, "heldout");
});
