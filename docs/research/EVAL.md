# EVAL research notes and design record (owner: EVAL)

Scope: `evalx/`, `cards/`, `schemas/scenario-card.v1.json`, and the content of `evidence/` (with DEVOPS tooling).
Every number EVAL produces is **[HOST]**: in-process MuJoCo plant (`sim.env.So101Env`) + the C MLP and the C gate
through `lspy` (bit-exact with the QNX build of `core/`), or the host-shim processes for the fault matrix.
No QNX timing is measured or published. All thresholds, seed pools and rules are frozen in
`evalx/preregistration.yaml`, whose sha256 is written to `evidence/eval/prereg.lock.json` before the final run.

Reproduce: `make eval` (= `python -m evalx.run all`), then `make evidence` and `make verify`.
CI plumbing check: `python -m evalx.run --smoke` (tiny sizes, writes only `build/evalx/smoke/`).

## 1. Sources and what was taken from each

| Source | Used for |
|---|---|
| **RESCUE**: Ahmedt-Aristizabal, Khamis, Armin, Petersson, "Is This Alarm Worth Acting On? Counterfactual Evaluation of VLA Runtime Monitors", [arXiv:2610.13516](https://arxiv.org/abs/2610.13516) | Counterfactual branching from restored simulator + policy state; latest recoverable checkpoint at τ = 0.5 with a *lower* Jeffreys quantile (they use Q₀.₂₅ of Beta(k+½, K−k+½), K = 4 → 16); "Timely" = alarm at or before the horizon; end/early AUROC; the **fixed-step clock** as a mandatory decoy baseline (their failures are time-outs, so step count alone reaches AUROC 1.0); rate-matched random alarm; decision cost vs never-intervene and the break-even false-alarm rate f\*. |
| **How VLAs Fail Differently**, K. Gupta, [arXiv:2605.28726](https://arxiv.org/abs/2605.28726) | Direction-reversal rate as a black-box failure signal; velocity checks as a (weak) baseline. The abstract does not define the window; we use ML's definition (10 ticks, 1 mrad deadband, `ml/help_scores.py`). |
| **Rewind-IL / TIDE**, [arXiv:2604.16683](https://arxiv.org/abs/2604.16683) | Chunk-discrepancy detector (prev ensembled plan vs fresh chunk), normalised by out_std² (ML's deviation). |
| ACT temporal ensembling, Zhao et al. 2023, [arXiv:2304.13705](https://arxiv.org/abs/2304.13705) | Execution mode of the evaluated policy (m = −0.5, ML-1). |
| HG-DAgger, Kelly et al. 2019, [arXiv:1810.02890](https://arxiv.org/abs/1810.02890); Sirius, Liu et al. 2022, [arXiv:2211.08416](https://arxiv.org/abs/2211.08416) | Retrain loop that consumes EVAL's verdict-keyed interventions (`ml/retrain.py`, run by `evalx.retrain`). |
| Split-conformal calibration, Angelopoulos & Bates, [arXiv:2107.07511](https://arxiv.org/abs/2107.07511) | ML's ask threshold that the deployed runs use unchanged. |
| McNemar 1947 (Psychometrika 12:153); exact form = binomial test on discordant pairs | Paired v1/v2 comparison per card and per split. |
| Wilson 1927 (JASA 22:209); Brown, Cai & DasGupta 2001 (Stat. Sci. 16:101) | 95% score intervals for every k/n (re-checked by `tools/verify.py`). |
| Benjamini & Hochberg 1995 (JRSS-B 57:289) | FDR control across all per-card / per-split McNemar tests. |
| Jeffreys prior Beta(½,½) for binomial proportions (Brown et al. 2001) | Fork success posteriors, as in RESCUE. |
| Efron & Tibshirani 1993, *An Introduction to the Bootstrap* | 1000× paired (same resample for all detectors) percentile CIs over episodes. |
| Cross-entropy method, Rubinstein 1999 (Methodol. Comput. Appl. Probab. 1:127); used for AV falsification e.g. O'Kelly et al. 2018, [arXiv:1809.06208](https://arxiv.org/abs/1809.06208) | Falsifier: CEM vs uniform at equal simulation budget. |
| Pre-registration practice (Nosek et al. 2018, PNAS 115:2600) | Metrics, thresholds and seed pools frozen and hashed before the final run. |

## 2. Shadow evaluator (`evalx/shadow.py`)
One tick: `obs → ls_mlp_obs_to_input (C) → ls_mlp_forward (C) → temporal ensembling → [HELP | ACT] →
ls_gate_step TICK (C) → env.step(cmd)`. The gate is the real `core/gate.c`; its decisions are written as a
§8 hash-chained log (integers only). Ask = 3-tick windowed score > ML's conformal threshold outside a 20-tick
refractory period. In deployed mode an ask holds the arm (gate HELP) for a sampled human latency of 10–40
ticks (0.5–2 s), then the scripted oracle (`sim.oracle`) takes over for 40 ticks via console CMDs, then
RESOLVE(RESUME). Deviation from the runtime: ACT for tick t is applied at tick t (synchronous); the C policy
process sends the raw mean chunk and asks on the raw score (ML-1 items 2/6, assigned to integration).

**Finding (EVAL-1).** With the gate in the loop, v1 as built is disarmed on most episodes: late chunk rows
command the gripper below its limit by more than the gate's 0.05 rad margin → `LIMIT_POS` hard reject →
HOLD. All EVAL numbers therefore use a pre-registered policy-side clip of chunk rows to the joint ranges;
the as-built result is in `evidence/eval/gate_integration.json`.

## 3. Ghost fork and verdicts (`evalx/ghost.py`)
Snapshot = env snapshot (MuJoCo integration state, model record, RNG, schedule) + gate state bytes + oracle
state + runner context. Branch A ("continue alone", ask not sent, no further asks) and branch B ("held +
oracle", HELP at the ask tick, sampled latency, 40-tick takeover, resume, no further asks), K = 8 each, fork k
reseeding the tracker-noise RNG with `PCG64([seed, tick, k, branch, key])`; A fork 0 keeps the original RNG
and is the recorded ghost. Rules (Jeffreys quantiles 0.05/0.95, τ = 0.5): UNNECESSARY if Q₀₅(p_alone) ≥ τ;
JUSTIFIED if Q₉₅(p_alone) < τ ≤ Q₀₅(p_help); TOO_LATE if both Q₉₅ < τ; else expand to K = 32, then
AMBIGUOUS. Horizon = latest 10-tick checkpoint on the no-help trajectory with Q₂₅(p_help) ≥ τ (RESCUE rule),
binary search assuming monotone recoverability (an assumption, not checked exhaustively). Replay fidelity:
every deployed episode is re-run from scratch and every ghost fork twice; both must be bit-identical
(`evidence/eval/verdicts.json → replay_fidelity`).

**Our novelty vs RESCUE**: the alarms are *robot-initiated held requests* in a gated runtime (not an
external monitor's stop-and-reset), a rate-matched random-ask baseline at the same budget, and the verdicts
are wired live into the retrain + regression CI (verdict-keyed HG-DAgger weights, incident cards, release gate).

## 4. Detector table (`evalx/detectors.py` → `evidence/detectors.json`)
Shadow episodes (no help) on disjoint EVAL seeds: calibration split sets each detector's threshold to spend
0.5 / 1 / 2 asks per episode (clock: period; random: Bernoulli rate); the test split is scored. Precision
counts an ask only if it is **timely** (failing episode, tick ≤ that episode's horizon). Lead = horizon − first
timely ask. Cost model (reset-equivalents; adapted from RESCUE Eq. 7–8 to asks): c_tick = 1/400, c_ask = 0.05,
a false alarm also costs the held + takeover ticks; a failure costs 1 + A_π with A_π from never-intervene
calibration episodes; a timely ask converts a failure into a success that ends like the horizon's help forks.
f\* = S / (S + Δ) with S the mean net saving of a timely ask and Δ the false-alarm cost; a detector is
decision-positive when its realised false-alarm rate is below its own f\*. Caveat (RESCUE): `auroc_end` is
inflated for anything that grows with elapsed ticks because failures run to the 400-tick cap; the clock's
`auroc_end` is that artefact, and `auroc_early` (first 40 ticks) is the length-controlled number.

## 5. Cards, splits, falsifier
Card = CONTRACTS §7, `id = sha256(canonical JSON without id)`, schema `schemas/scenario-card.v1.json`. Incident
cards pin the scene (cube pose/yaw/size/mass, target, friction) and the perturbation/fault schedule of an
episode where v1 alone failed; seeds vary tracker noise and the initial arm pose. Splits: **seen** (from the
pool whose interventions trained v2), **heldout** (never used for training), **falsifier** (CEM failures),
plus iid **nominal** / **perturbed** fresh cards. Falsifier: 8-d perturbation vector (cube push magnitude /
angle / tick / duration, friction drop, tracker dropout), 500 uniform vs 5×100 CEM sims, failures per 500.

## 6. Regression, release gate
Each card × 10 seeds (and 200 fresh cards per iid split) is run by every model in shadow mode (policy alone).
Per card: Wilson CIs, exact McNemar, fixed = v1 ≤ 0.3 ∧ v2 ≥ 0.7, regressed = v1 ≥ 0.7 ∧ v2 ≤ 0.3; BH at
q = 0.05 over all tests. Gate (fail-closed): INVALID on pre-registration hash mismatch, missing model or
calibration, card-id mismatch or < 10 seeds; FAIL on any regressed card or any BH-significant decrease; else
PASS. The pipeline also runs a deliberately broken policy (v1 with out_mean +0.35 rad on shoulder_lift and
elbow_flex) and records whether the gate FAILs it (`v1_vs_v2.json → known_bad`), and the data-matched control.

## 7. Fault matrix (`evalx/faults.py`)
Real host-shim processes (rt_core, policy with v1 weights, console_cli, SYS's adversary test double) against
SIM's bus emulator over TCP, 20 repeats per row, pass counts + observed reasons + unsafe-write counters only;
every run's decision log must verify as a hash chain. Rows present in SYS's QNX lane (`evidence/qnx/*/lane.json`)
are compared in `qnx_agreement`; disagreements (e.g. confinement attacks on a lane run as root without secpol)
are reported as they are.

## 8. Known limitations
- Shadow ordering is synchronous; the multi-process loop is not. Host↔QNX agreement is only checked on gate
  outcomes of shared fault scenarios, not on per-tick MLP outputs (the QNX lane does not log policy inputs).
- Horizon search assumes monotone recoverability; K = 8 per probe.
- The oracle is the "human"; human latency is sampled, not measured.
- Incident cards vary only noise and initial arm pose across seeds, so card outcomes are strongly correlated
  across seeds (the pooled McNemar treats pairs as independent and says so).

## 9. Findings of the 2026-12-01 run [HOST] (all re-derivable; `make verify` re-checks the summary)
Numbers below are copied from the evidence files named; if they disagree with a later run, the files win.
- **Gate integration (EVAL-1)**, `evidence/eval/gate_integration.json`: v1 as built (no clip) succeeds on
  20–21% of fresh cards vs 70–76% with the policy-side clip; most as-built episodes hit a gate hard reject.
- **Detectors**, `evidence/detectors.json` (600 test episodes, 124 failures, 115 with a horizon; median horizon
  tick 310): at 1 ask/episode the ensemble score's timely precision (0.16) is *below* the rate-matched random
  ask (0.35, lift 0.47×) and far below the fixed-step clock (0.61); paired bootstrap CIs of ensemble − clock
  exclude 0. TIDE and stall (≈0.51) are the best learned/heuristic signals but still lose to the clock.
  Reason: v1's failures are mostly time-outs that stay recoverable until late (oracle takeover fixes them),
  so any ask during a long episode is timely; the ensemble spends much of its budget at episode start on
  successful episodes. All detectors are decision-positive under our cheap-ask cost model (f\* ≈ 0.92). This
  replicates RESCUE's warning that the clock decoy must be reported.
- **Verdicts**, `evidence/eval/verdicts.json`: 130 asks in 350 deployed v1 episodes → 26 JUSTIFIED, 25
  UNNECESSARY, 71 TOO_LATE, 8 AMBIGUOUS; 57 failures had no ask at all. Replay fidelity 480/480 bit-exact.
- **Retrain**, `evidence/ci/v1_vs_v2.json`: v2 (HG-DAgger + Sirius on EVAL verdicts) — gate PASS, 6/20
  held-out and 12/60 cards fixed, 0 regressed; on 200 fresh perturbed cards 70.5% → 78.5%, exact McNemar
  p = 0.040, BH-adjusted 0.18 (not significant). The data-matched control also fixes 6/20 held-out cards and
  its gate FAILs on one regressed seen card: the improvement is not shown to come from the verdict keying.
  The known-bad policy FAILs as required.
- **Falsifier**, `evidence/eval/falsifier.json`: CEM 167/500 vs uniform 150/500 failures — no meaningful gain.
- **Fault matrix**, `evidence/faults/fault_matrix.json`: 400/400 host-shim runs pass, 0 unsafe writes; on
  the QNX lane the four confinement rows disagree (that lane ran as root without a secpol policy).

## 10. Revision 2 (2026-12-01): gate provenance, hybrid detector, summary restructure
- **Gate provenance.** `evalx.common.gate_provenance()` dumps `ls_gate_default_cfg` from the library actually
  loaded in the process, hashes it (`gate_cfg_sha256`) and refuses to run if the loaded envelope differs from the
  generated `core/so101_limits.h` (stale library). Every stage output in `build/evalx/` carries the block; `evalx.run`
  aborts if `libls_core` changes during a stage (spawned workers would mix builds); `evalx.evidence` refuses to
  assemble unless every stage output carries the current hash, and writes it into every evidence file. All stages
  (faults included) were re-run with `--force` from empty caches. The fault matrix now launches `policy --calib`, so
  the shipped detector is loaded exactly as deployed; the two rows that must provoke an ask use a test-double copy of
  the shipped head with threshold −1e30 (pre-registered, `faults_policy_launch`).
- **Hybrid "deadline OR head"** (`help_iq_hybrid`, appended and re-locked before scoring; commit `12952b1`). Motivation:
  the clock's information is real (failures are late time-outs) and the askvalue head is the only useful detector at
  a 10% ask rate. A hybrid asks at min(first head crossing, D). D is chosen on cal from a fixed grid by cal net rescues
  per ask (one extra degree of freedom, so cal is optimistic; test is clean). Shipping uses the unchanged HELP-IQ
  selection rule over the extended runtime candidate set. Runtime support: `.lsh` LSHELP02 (= LSHELP01 + f64
  deadline), `core/help_head.c` `ls_hh_deadline_due`, `runtime/policy_main.c` fires the deadline once per task, and
  `evalx/shadow.py` applies the identical rule; LSHELP01 files are unchanged. Results: §11.
- **Summary.** `evidence/summary.json` entries carry `group`; order = reading order (discovery → fix → shipped →
  verdicts → release gate → fault matrices [QNX] then [HOST] → original metric). `tools/verify.py` gained `sum` and
  `count_values` source forms and the rule *env QNX ⇔ source under `evidence/qnx/`*. `evidence/README.md` is
  generated from the summary.

## 11. EVAL-2 results [HOST] (copied from `evidence/eval/helpiq.json`, `evidence/summary.json`; the files win)
- **Re-run reproducibility.** With the current gate library every non-hybrid first-ask number reproduced the previous
  HELP-IQ run exactly (e.g. clock 0.603, risk 0.527, ensemble 0.105 at ask rate ≤ 0.25; askvalue 0.690 vs random 0.190
  at ≤ 0.1), and the detector table (109 test failures, median horizon 300) too. The gate envelope change did not move
  these shadow numbers.
- **Hybrid, v1.** Cal (selection, optimistic): deadline_or_risk 0.640 (D = 275), deadline_or_askvalue 0.627 (D = 250),
  best pure head risk 0.560, clock 0.613 → the rule picked **deadline_or_risk**, shipped as LSHELP02. Test, ask rate
  ≤ 0.25: deadline_or_risk **0.608** [0.516, 0.698] vs clock 0.603: Δ CI [−0.068, +0.078] → **tie, not a win over the
  clock**; vs random 0.198: Δ CI [+0.31, +0.52]; vs the previous shipped pure risk head 0.527 it removes the gap to the
  clock. At ≤ 0.1 every deadline is infeasible (the selection chose D = none), so the hybrids equal the pure heads; at
  ≤ 0.5 hybrids, clock, risk and random overlap.
- **Hybrid, v2** (`build/evalx/helpiq_v2.json`, exported to `ml/artifacts/v2/help_head.lsh`): cal tie 0.787 between both
  hybrids (tie-break kept candidate order → deadline_or_askvalue, D = 250); test 0.800 vs clock 0.797, Δ CI
  [−0.046, +0.053] → tie.
- **Deployed v1 with the hybrid** (350 episodes): 168 asks, 72 JUSTIFIED (43%), 16 UNNECESSARY, 70 TOO_LATE, 10
  AMBIGUOUS; replay 518/518 bit-exact. The real-process loop (`tests/py/test_helpiq_e2e.py`, seed 400110) shows a
  `"trigger":"deadline"` HELP at task tick 275.
- **Regression.** v1→v2 gate PASS, 5/20 held-out cards fixed, 0 regressed; **the data-matched control also fixes 5/20**
  (its gate FAILs on a regressed card); fresh perturbed 0.77 → 0.79, exact McNemar p = 0.63 (no detectable change);
  known-bad FAIL. Host fault matrix 400/400 with the shipped detector loaded, 0 unsafe writes.
