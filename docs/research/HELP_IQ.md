# HELP-IQ: choosing, validating and shipping the "ask for help" detector

Owner: HELP-IQ. Files are `evalx/helpdata.py`, `evalx/helpeval.py`, `evalx/helpiq.py`, `ml/help_head.py`, `core/help_head.{c,h}`, `tests/c/test_help_head.c` and `tests/py/test_helpiq_{parity,e2e}.py`. The `runtime/policy_main.c` wiring is described in §5.

> **Update (EVAL-2, 2026-12-01):** a pre-registered hybrid "deadline OR risk" (D = 275 task ticks) won the same
> cal selection rule and now ships as `help_head.lsh` (format LSHELP02). On test it ties the clock (0.608 vs 0.603,
> Δ CI [−0.068, +0.078]). The "risk (shipped)" rows below describe the previous shipped head. See
> docs/research/EVAL.md §10–11.

Every number here is **[HOST]**: in-process MuJoCo, with the C MLP and C gate called through lspy. The numbers are copied from `build/evalx/helpiq_v1.json` and `evidence/eval/helpiq.json`. If a later run disagrees, the files win.

## 1. Problem
The first locked detector table measured timely precision at 1 ask per episode:

| Detector | Timely precision |
|---|---|
| Ensemble disagreement (the shipped help score) | 0.16 |
| Rate-matched random ask | 0.35 |
| Fixed-step clock | 0.61 |

v1's failures are mostly late time-outs that stay recoverable for a long time. The median horizon is tick ≈ 310.

## 2. Sources
These were read in full text unless marked "abstract".

| Source | What we took |
|---|---|
| RESCUE [2610.13516](https://arxiv.org/abs/2610.13516) | Counterfactual branching, recoverability horizon, the clock and random decoys, and decision value. Their cost model implies one alarm per attempt (the first alarm stops it). We use that to justify scoring the first ask only. |
| SAFE [2506.09937](https://arxiv.org/abs/2506.09937) | A learned failure predictor that uses the episode-outcome label at every timestep. It notes that elapsed time can exploit fixed failure lengths. This gives our `risk` head. |
| ThriftyDAgger [2109.08273](https://arxiv.org/abs/2109.08273) | Novelty (ensemble variance) plus risk (a learned task-success Q). Thresholds are set as quantiles for a target intervention rate, which is what we do with ask budgets. |
| FIPER [2510.09459](https://arxiv.org/abs/2510.09459) | Window-aggregated OOD and chunk-entropy scores, with conformal thresholds calibrated on successful rollouts. We followed this to window the ensemble score. |
| FAIL-Detect [2503.08558](https://arxiv.org/abs/2503.08558) | Functional time-varying conformal bands. Not used; a time-aware head plays this role. |
| Conformal risk control [2208.02814](https://arxiv.org/abs/2208.02814) | Budget calibration as an empirical quantile on a disjoint cal split, so E[ask rate] ≤ b + 1/(n+1) (exchangeability). |
| Self-regulation / requesting interventions [2502.04576](https://arxiv.org/abs/2502.04576) | Value of help Δp = p_help − p_nohelp. This gives our `askvalue` label: the run failed alone AND held + oracle recovers. We found no robotics paper that trains on branched labels with time as an input. |
| KnowNo [2307.01928](https://arxiv.org/abs/2307.01928), Fleet-DAgger [2206.14349](https://arxiv.org/abs/2206.14349), BCVA [2302.04334](https://arxiv.org/abs/2302.04334) (abstract), PAINT [2210.10765](https://arxiv.org/abs/2210.10765) (abstract) | Context for "ask when the value of help is high". |

## 3. Audit of the metric, and the correction (pre-registered before any new detector was scored)
The addendum is `evalx/preregistration.yaml` → `help_iq`, re-locked in `evidence/eval/prereg.lock.json`. Two flaws apply to **every** detector:

- **F1, multi-counting.** Shadow precision credits every ask in an episode. In deployment, the first ask holds the robot and hands it to a human, so later recorded asks never happen. A detector that re-asks in long episodes collects several credits per failure. At 1 ask/episode the clock asks at ticks 100, 201 and 302, so it can earn 3 credits on one failure.
- **F2, credit from a single realisation.** "Timely" means the recorded run failed AND the ask came before a monotone binary-search horizon. Nobody checks whether that specific ask changes the outcome.

The corrected protocol (`evalx/helpeval.py`) is applied identically to all detectors, the clock and random included:
- **One ask per episode.** For a score detector this is the first threshold crossing. The clock becomes a deadline D: ask at D if the task is still running. Random is the first Bernoulli firing.
- **Budgets.** Thresholds are set on `detectors_cal` for ask rates 0.1, 0.25 and 0.5. The headline budget is 0.25.
- **The ask is executed counterfactually.** We replay to the ask tick bit-exactly, then run branch B: held for latency, 40 ticks of oracle, then resume. Branch B uses the original noise stream, so it shares random numbers with the recorded no-help run.
- **Outcome measures.**
  - A *rescue* is an episode that fails alone but succeeds in B.
  - A *harm* is an episode that succeeds alone but fails in B.
  - The headline is net rescues per ask, plus Δ success rate.
  - CIs come from a 1000× paired bootstrap.
- **Original metric kept.** The original table (`evidence/detectors.json`) is regenerated with the learned heads included.

## 4. Candidates
- The existing detectors: ensemble, tide, knn, stall, no_progress and reversal.
- Learned heads: a 27-32-32-1 ReLU MLP on [normalised policy input x (25), task tick/400, sw/(1+sw)], trained on 600 `help_train` episodes (seeds 530000..; 137 failures).
  - **risk:** label = the episode failed.
  - **askvalue:** label = failed AND recoverable. This comes from branch-B ghost-fork probes every 20 ticks with K = 4, using the Q₀.₂₅ ≥ 0.5 RESCUE rule and no monotonicity assumption.
  - **\*_notime:** the same heads without the time input.
- **Selection rule (pre-registered):** the highest net rescue per ask on **cal** at the headline budget, among detectors the C runtime can compute.

## 5. Results, v1, test split (600 episodes, 109 failures alone), first-ask protocol
**Headline: ask rate ≤ 0.25** (`by_split.test.by_budget["0.25"]`)

| Detector | Ask rate | Success | Net rescue/ask [95% CI] | Δ vs clock [CI] |
|---|---|---|---|---|
| clock (deadline) | 0.210 | 0.945 | **0.603** [0.517, 0.685] | — |
| no_progress | 0.218 | 0.948 | 0.595 [0.504, 0.678] | [−0.057, 0.046] |
| stall | 0.132 | 0.890 | 0.544 [0.429, 0.653] | [−0.141, 0.028] |
| **risk (shipped)** | 0.215 | 0.932 | 0.527 [0.431, 0.617] | [−0.170, 0.017] |
| askvalue | 0.238 | 0.917 | 0.413 [0.320, 0.510] | [−0.286, −0.093] |
| risk_notime | 0.188 | 0.895 | 0.407 [0.319, 0.492] | [−0.299, −0.094] |
| knn | 0.227 | 0.893 | 0.331 [0.244, 0.422] | [−0.376, −0.163] |
| random | 0.210 | 0.860 | 0.198 [0.100, 0.287] | [−0.501, −0.311] |
| ensemble (old) | 0.253 | 0.845 | 0.105 [0.058, 0.155] | [−0.591, −0.406] |

Never asking gives a success rate of 0.818.

**Low budget: ask rate ≤ 0.1.** Here the clock cannot operate. About 22% of episodes (the failures) run to the deadline, so any D below 400 exceeds the budget and the cal-matched D never asks.

| Detector | Ask rate | Net rescue/ask [CI] | Δ vs random [CI] |
|---|---|---|---|
| askvalue | 0.070 | **0.690** [0.538, 0.829] | [0.298, 0.698] |
| askvalue_notime | 0.077 | 0.543 | [0.148, 0.540] |
| risk | 0.082 | 0.306 | [−0.087, 0.312] |
| random | 0.070 | 0.190 | — |
| clock | 0.000 | — | — |

**Honest reading:**
- **Ensemble disagreement loses to the clock under both metrics.** The flaw fix did not rescue it: 0.105 against 0.603 net rescues per ask, and the CI of the difference excludes 0.
- **The shipped learned risk head ties the clock at the headline budget, and the clock's point estimate is higher.** The head does not beat it. Against the old detectors it is clearly better: 5× the net rescue per ask of the ensemble and 2.7× that of random (CI vs random [0.22, 0.44]). Without the time input it is significantly worse than the clock. So the clock's information is real, and the head uses it.
- **Below the failure rate only the counterfactual-trained askvalue head is useful.** At ask rate 0.1 it gets 0.69 net rescues per ask, which beats random. A clock or deadline cannot ask that sparingly. askvalue was not selected because the selection rule uses the 0.25 budget, where risk won on cal.
- **Fixing F1 and F2 did not change the clock's standing much** (0.61 → 0.60). The audit therefore does not explain the gap. The gap is a property of this benchmark: failures are time-outs and the oracle recovers them late.

**Original metric**, regenerated in `evidence/detectors.json` (all asks counted, 1 ask/episode, v1 test, current gate envelope):

| Detector | Timely precision | Notes |
|---|---|---|
| askvalue | **0.765** | Lift vs random 2.48. Δ vs clock CI [+0.19, +0.39], the only detector that beats the clock on this metric. |
| clock | 0.470 | |
| random | 0.308 | |
| risk | 0.163 | Lift 0.53. It keeps re-asking after the horizon in failing episodes, which F1 shows this metric penalises. |
| ensemble | 0.149 | |

So the ranking between learned heads depends on the metric. That is why the selection rule was fixed in advance, and the rule picked risk.

**Deployed v1 with the shipped head (verdicts, `evidence/eval/verdicts.json`), 350 episodes:**

| Detector | Asks | JUSTIFIED | TOO_LATE |
|---|---|---|---|
| risk head (now) | 161 | 72 (45%) | 58 |
| ensemble (previous run) | 130 | 26 (20%) | 71 |

The previous run used the older gate envelope, so the comparison is indicative only.

**v2 (`build/evalx/helpiq_v2.json`, head retrained on v2 rollouts, selected risk again on cal):**
- At ask rate 0.25 the clock has net rescue per ask 0.712 and **beats** risk at 0.480. The CI of the difference is [−0.31, −0.15].
- no_progress (0.736) and stall (0.741) tie the clock.
- At ask rate 0.1, askvalue gets 0.714 and stall 0.717, against random 0.346. The clock cannot ask at that rate.

**Regression after re-running with the new verdicts:** v1→v2 release gate PASS; 5/20 held-out cards fixed, 0 regressed; data-matched control fixes 4/20. Perturbed iid McNemar p = 0.89, i.e. no detectable change.

## 6. Shipping
- **`core/help_head.{c,h}`.** Pure C11, no libm, no allocation. It loads `.lsh`, computes features, runs the forward pass and keeps the task clock (ticks since the target appeared). It is part of `core/Makefile` SRCS, so `qnx/build.sh` cross-compiles it automatically.
- **`runtime/policy_main.c`.**
  - It uses the head when `--help-head F` is given, or automatically when `help_head.lsh` sits next to `--calib`.
  - `--no-help-head`, or an explicit `--threshold`, keeps the ensemble rule.
  - The ask rule is: logit > threshold, with the same refractory and the same resets after HELP.
  - The ready line reports `"detector"`. HELP events carry `task_tick` and `detector_score`.
- **`evalx/shadow.py` `Model.head`** applies the identical rule, so deployed incidents, verdicts and forks use the shipped detector.
- **Artifacts:**
  - `ml/artifacts/v1/help_head.lsh` (risk, threshold logit 7.4415 for ask rate 0.25 on cal).
  - `ml/artifacts/v1/help_heads/*.lsh` (all candidates).
  - The `help_detector` block in `calib.json`.
  - The same set for v2, from `evalx.run helpiq_v2`.
- **Parity:** `tests/py/test_helpiq_parity.py` gives float32-bit-identical C vs numpy logits and an identical task clock on 2508 closed-loop ticks over 32 episodes (16 asks, oracle takeovers included). `tests/c/test_help_head.c` covers parsing and hand-computed forwards.
- **Real processes:** `tests/py/test_helpiq_e2e.py` runs `sim.bus_emulator` ⇄ `rt_core` ⇄ `policy` with `--calib` only. The calibrated, unforced head asks on perturbed seeds 400119 and 400110. HELP is held until resolved and the policy resumes.

## 7. Known limitations
- **The task clock restarts only on a target change.** Two consecutive tasks with a bitwise-identical target would share a clock. The demo driver's random cards differ.
- **The clock still wins at budget 0.25.** We do not claim the learned detector beats it.
- **The askvalue labels are noisy.** They use K = 4 forks per probe at 20-tick spacing.
- **K = 1 per ask.** The counterfactual uses a single branch-B rollout per ask (common random numbers), so a rescue or harm is one realisation. Paired across detectors this is fair, but it is noisy per episode.
- **Seed range.** Heads were trained on nominal and perturbed data from v1 rollouts on seeds 530000.. only.

## 8. Conformal recoverability gate ("deadline AND recoverable"), pre-registered on fresh pools
Pre-registration `evalx/preregistration_v2.yaml`, hash-locked in `evidence/eval/prereg_v2.lock.json` (one later
comment-only amendment, recorded in the lock with an unchanged parsed-content hash; `make verify` checks the current
file and its parsed content against the lock). Every pipeline step refuses to run without the lock. Our process was to
lock before any of the new pools existed; the pre-amendment file is not published and git history alone cannot prove
that order, so it is stated as process, not as evidence.
Pipeline `evalx/recgate.py` (`make recgate`). Numbers: `evidence/eval/recgate.json`; headline entries
`evidence/recgate_summary.json`; frontier `evidence/frontier.json`; break-even `evidence/breakeven.json` (all
re-derived by `make verify`, check `sourced`). All [HOST].
- **Method.** The clock's own deadline D* (cal2, ask rate ≤ 0.25) AND a recoverability head (the same 27-32-32-1 MLP,
  trained only on failing `help_train` + `help_train2` episodes, label = RESCUE rule on K = 4 ghost forks). The head's
  threshold is cross-fitted split conformal at α = 0.10 (primary) / 0.05 (secondary). A vetoed ask becomes a
  **NEEDS_RESET** incident. Runtime: LSHELP03 AND mode in `core/help_head.c` / `runtime/policy_main.c`, parity with
  `evalx/shadow.py` in `tests/py/test_eval_recgate.py`.
- **Result.** Read the claim from `evidence/recgate_summary.json` (`rg_claim`, `rg_beats_clock`): the primary gate
  wins per ask (net rescues per ask, CI of the difference above 0) but **fails the pre-registered 15% rescue guard**,
  so by the pre-registered claim rule it does **not** beat the clock. The secondary α = 0.05 gate passes both tests.
  Under the pre-registered ask cost (c_ask = 0.05) the clock has the lower total cost for both gates; the break-even
  ask cost is `rg_breakeven_c_ask`.
- **Shipping.** The unchanged selection rule picks the gate on cal2 (`rg_selected_cal2`), but the shipped default
  `help_head.lsh` was **not** switched (pre-registered: that needs the deployed incident, fault-matrix, demo and QNX
  lanes re-run). The gate files are `ml/artifacts/v1/help_heads/gate_a10.lsh` / `gate_a05.lsh`.
- **Caveat.** q_α comes from fold heads and the exported head is the refit (cross-conformal approximation). The
  empirical veto rate of clock-rescued test2 episodes is in `rg_veto_rate_rescued`.
