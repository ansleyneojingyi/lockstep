# ML research notes and design record (owner: ML)

Scope: `ml/`, which covers oracle demonstrations, ensemble training, `.lsw` export, parity, help scores, conformal calibration, the shadow rollout, and the HG-DAgger retrain.

All numbers here are [HOST] simulation results: macOS arm64, MuJoCo 4.0.1, torch 2.15 CPU. Each one is produced by a command in the last section and stored in a JSON file under `ml/artifacts/`. Where a number appears in this file, its source JSON is named next to it.

## 1. Data: scripted oracle + DART
- **Source of demonstrations.** `sim.oracle.Oracle` (SIM). Its success rate is 100 % on nominal and 98.4 % on perturbed (docs/research/SIM.md §7).
- **DART** (Laskey et al. 2017, [arXiv:1703.09327](https://arxiv.org/abs/1703.09327)). Gaussian noise σ = 0.01 rad is added to the *executed* joint targets, while the *clean* label is recorded (`Oracle.act_with_label`). The demonstrations therefore contain small recovery states.
  - σ = 0.01 follows SIM's measurement: σ = 0.02 drops the oracle to 77.5 %.
- **Clean hold after success.** After the oracle reaches `done` with `env.success()`, 10 more ticks are recorded with the clean hold (no noise) so the policy learns to stop.
  - Without this, DART noise in the hold phase made 39/444 episodes sag below the 5 cm retreat criterion. They were wrongly rejected in a first run of the generator.
- **Filtering.** Only successful episodes are kept. For the 400-demo set, 420 seeds were rolled out (one parallel batch), 2 failed, and the first 400 successful seeds were kept (`ml/data/demos_nominal_400.npz.json`).
- **Labels.** Chunk labels are `Y[t] = (a_t … a_{t+9})`, the clean labels along the executed trajectory, padded with the last label.
- **Training distribution.** Training data is **nominal only**. The perturbed distribution (pushes, friction drops, nudges, tracker dropout/latency) is used only for calibration and evaluation, so it measures out-of-distribution robustness.
- **Disjoint seed ranges** (`ml/common.py`):

  | use | seeds |
  |---|---|
  | train | 100000.. |
  | extra control demos | 150000.. |
  | validation | 200000.. |
  | calibration | 250000.. |
  | intervention | 300000.. |
  | **evaluation** | **400000..** |

## 2. Policy: deep ensemble of action-chunk MLPs
- **Architecture.** 5 members, each 3×256 ReLU, mapping the 25-d input (CONTRACTS §5) to an H=10 × 6 chunk of absolute joint targets. This is the deep-ensembles recipe (Lakshminarayanan et al. 2017, [arXiv:1612.01474](https://arxiv.org/abs/1612.01474)):
  - a different init seed per member;
  - an **episode-level** bootstrap resample per member;
  - MSE loss.
- **Action chunking + temporal ensembling** (ACT, Zhao et al. 2023, [arXiv:2304.13705](https://arxiv.org/abs/2304.13705)). The rollout averages all chunks that cover tick t with weights w_i = exp(−m·i), where i = 0 is the oldest prediction.
- **Residual normalisation, exact inside the contract format (deviation, justified).**
  - **What the network learns.** Targets are `t = (a − q_j − out_mean)/out_std`, so `out_mean`/`out_std` are the statistics of the chunk *relative to the current joint position*. A precise absolute target is then an O(1) regression problem instead of a 2 %-of-std one.
  - **How it stays a plain MLP.** `ml/export.py` appends 12 pass-through units per hidden layer, `relu(xn_q)` and `relu(−xn_q)`, and folds q back in through the last layer. This works because relu(z) − relu(−z) = z exactly.
  - **What C sees.** The exported file is a plain ReLU MLP (dims 25-268-268-268-60), and the C semantics `a = yn·out_std + out_mean` return absolute radians unchanged.
  - **Effect on the help score.** The score is normalised by the residual std, i.e. disagreement relative to typical motion per tick. We find this more meaningful than normalising by the std of absolute joint positions.
  - **Proof it works.** Parity tests show the exported network equals the PyTorch model to ≤ 3e-6 rad on in-distribution inputs.
- **Training.**
  - AdamW, lr 1e-3, weight decay 1e-4, cosine schedule with 500 warm-up steps, 20 000 steps, batch 256, CPU.
  - `torch.use_deterministic_algorithms(True)`, 4 threads.
  - Re-running `python -m ml.train` reproduces the scaling-run n=200 file bit-for-bit (sha256 `a4031297…`).
- **Ablations** (100 demos, validation seeds, n = 200 each; scratch runs, not artifacts):

  | variant | nominal | perturbed |
  |---|---|---|
  | 20 k steps (scaling n100) | 63.0 % | 58.5 % |
  | 5 k steps | 58.5 % | 58.5 % |
  | 5 k steps + input noise 0.1 std | 50.5 % | 50.0 % |

  Input noise hurt, so it is off.

## 3. Execution mode
Chosen on validation seeds (`ml/artifacts/v1/rollout.json`, n = 200 per distribution):

| mode | nominal | perturbed |
|---|---|---|
| TE m = 0.01 (ACT default) | 157 | 148 |
| TE m = 0.1 | 159 | 148 |
| TE m = 0.5 | 137 | 133 |
| **TE m = −0.5 (favours newest, smoothed)** | **164** | **158** |
| latest chunk only | 137 | 132 |

- **Selected: m = −0.5.** Its edge over m = 0.01 is within the Wilson CI. The selection used validation seeds only; final numbers are on separate evaluation seeds.
- **For SYS:** the C policy process should use the same weighting to match the Python shadow runner.
  - It currently forwards chunks to rt-core, and rt-core executes them.
  - We have filed a change request (§8) so the C side either implements the same weighting or the difference is documented.

## 4. Data-scaling curve and operating point (`ml/artifacts/scaling/scaling.json`, `scaling.png`)
Validation seeds, n = 200 per point, TE m = 0.01 (before the execution-mode choice):

| demos | nominal | perturbed |
|---|---|---|
| 25 | 11.0 % | 11.5 % |
| 50 | 27.0 % | 26.5 % |
| 100 | 63.0 % | 58.5 % |
| 200 | 78.5 % | 74.0 % |
| 400 | 87.5 % | 85.5 % |

- **v1 = 200 demos.** It is the point that lands in the planned 60–80 % band on the perturbed distribution while leaving clear headroom (400 demos ≈ 86 %) for the retrain to show.
- **v1 on EVAL seeds** (n = 500 per distribution, TE m = −0.5; `ml/artifacts/v1/metrics.json`):

  | distribution | success | 95 % Wilson |
  |---|---|---|
  | nominal | 412/500 = 82.4 % | 78.8–85.5 % |
  | perturbed | 384/500 = 76.8 % | 72.9–80.3 % |

  The dominant failure is `cube_not_in_target` at the 400-tick cap (grasp misses / regrasp loops), followed by `cube_fell_off_table` under pushes.

## 5. Help scores and calibration
**Primary score** (CONTRACTS §5): `mean_{h,j} var_m / out_std²`.
- The C library computes it bit-identically to the numpy reference (`ml/artifacts/v1/parity.json`: 12 000/12 000 observations bitwise equal for members, mean and score).
- An ask fires when the 3-tick trailing mean exceeds the threshold, with a refractory period of 20 ticks.

**Split-conformal calibration** (Vovk et al. 2005; Angelopoulos & Bates, [arXiv:2107.07511](https://arxiv.org/abs/2107.07511)):
- The non-conformity score is the per-episode maximum windowed score, taken over the *successful* calibration episodes. These are 155 of 200 perturbed episodes, run in shadow mode with no asks.
- Threshold = s_(k) with k = ⌈(n+1)(1−α)⌉. With α = 0.1, k = 141 and threshold = 0.6775 (`calib.json`).
- Using the per-episode maximum makes episodes the exchangeable unit. Rewind-IL pools per-frame scores instead, and frames within one episode are not exchangeable.
- **Empirical check on the EVAL set:** false-ask rate on successful episodes is 7.0 % (nominal) and 7.6 % (perturbed), both ≤ α = 0.1.
- Thresholds for ask budgets of 0.5 / 1 / 2 asks per episode, and for α ∈ {0.05, 0.1, 0.2}, are also stored.

**Comparison detectors** (`ml/help_scores.py`; EVAL owns the official table):
- **TIDE** (Rewind-IL, [arXiv:2604.16683](https://arxiv.org/abs/2604.16683)): the paper's Eq. 2 MSE between the temporal ensembler's previous plan and the fresh chunk over the overlap. Our deviation is to divide by out_std² so joints are comparable.
- **kNN** distance in normalised input space, k = 5, over 20 000 training inputs.
- **Stall** (velocity) baseline.
- **Steps-since-progress** of the cube-target distance.
- **Direction-reversal rate** over 10 ticks ([arXiv:2605.28726](https://arxiv.org/abs/2605.28726)). The paper does not define the window or the signal; we use the sign of the commanded joint step with a 1 mrad deadband.
- **Clock and random** baselines with budget-matched period/rate.

**Detector results** (perturbed EVAL rollouts; see the `card.md` table):

| detector | AUROC, first 50 ticks |
|---|---|
| kNN | 0.836 |
| ensemble | 0.777 |
| no_progress | 0.758 |
| TIDE | 0.679 |
| stall | 0.513 |
| reversal | 0.379 (reversals are *more* common in successful episodes) |

- **Use the first-50-ticks AUROC, not the whole-episode one.** Failed episodes run to the 400-tick cap, so an AUROC over the whole-episode maximum is inflated for any score that grows with elapsed time. no_progress reaches 0.998 on the whole episode, and that is an artefact.
- The first-50-ticks AUROC is the length-controlled number above.
- **Honest takeaway:** kNN novelty is a competitive alternative to ensemble disagreement here. The C runtime only computes the ensemble score.

## 6. Retrain: HG-DAgger + Sirius weighting
- **Methods.** HG-DAgger (Kelly et al. 2019, [arXiv:1810.02890](https://arxiv.org/abs/1810.02890)) and Sirius (Liu et al. 2022, [arXiv:2211.08416](https://arxiv.org/abs/2211.08416)).
- **Interventions.** The oracle takes over for 20 ticks on each ask. Takeover ticks become correction samples with oracle chunk labels, masked to the takeover segment.
- **Weighting.**
  - JUSTIFIED corrections get weight 2.
  - Robot (policy) samples get weight 1, with their executed chunk as the label.
  - The 20 ticks (1 s) before a JUSTIFIED ask get weight 0.
- **Verdict sources.** EVAL's verdicts are used when a file is supplied. Otherwise ML uses a provisional fork verdict: snapshot at the ask, then let the policy continue unaided in the fork.
- **Control.** v1 data plus fresh oracle demos from the same distribution, with oracle-labelled ticks ≥ correction ticks.
- **Training.** Both models train from scratch with v1's configuration.
- **Data hygiene.** Robot samples come only from episodes that ended in success. Samples whose observed cube lies outside a workspace box are dropped (520 ticks). A first run without this filter let fallen-cube states (z ≈ −1 km) dominate the input normalisation; that run was discarded.

### 6.1 Results [HOST]
- **Intervention collection.** v1 ran with the conformal threshold and a 20-tick oracle takeover on 200 perturbed episodes (seeds 300000..). The helped success rate was 176/200 = 88.0 %, with 0.5 asks per episode.
- **Asks and provisional verdicts.** There were 100 asks:

  | verdict | asks |
  |---|---|
  | JUSTIFIED | 15 |
  | UNNECESSARY | 24 |
  | TOO_LATE | 61 |

  Most TOO_LATE asks come from episodes that failed even with help and kept re-asking.
- **Samples.** 1885 correction ticks and 11750 robot ticks; 173 robot ticks were zeroed.

EVAL seeds 400000..400499, n = 500 per distribution, paired on the same seeds, with exact McNemar tests against v1 (`ml/artifacts/compare_v1.json`):

| model | nominal | perturbed | McNemar vs v1 (nominal / perturbed) |
|---|---|---|---|
| v1 | 412/500 = 82.4 % [78.8, 85.5] | 384/500 = 76.8 % [72.9, 80.3] | – |
| v2 (HG-DAgger + Sirius robot data) | 424/500 = 84.8 % [81.4, 87.7] | 403/500 = 80.6 % [76.9, 83.8] | b=47, c=35, p=0.22 / b=54, c=35, p=0.056 |
| v2_control (v1 + matched oracle demos) | 422/500 = 84.4 % [81.0, 87.3] | 392/500 = 78.4 % [74.6, 81.8] | p=0.34 / p=0.50 |
| v2_hgdagger_only (corrections, no robot data) | 398/500 = 79.6 % [75.8, 82.9] | 371/500 = 74.2 % [70.2, 77.8] | p=0.20 / p=0.24 |

**Honest reading:**
- v2 is the best model on the perturbed distribution, +3.8 points over v1 and +2.2 over the data-matched control. However, no difference is significant at 0.05; the closest is v1 vs v2 on perturbed, p = 0.056.
- Corrections alone (1885 ticks with mostly TOO_LATE labels) slightly *hurt*.
- These are one training seed per model. Seed-to-seed variance has not been measured, so the ranking should be treated as provisional.
- A larger intervention set, EVAL's verdicts, or several seeds would be needed to claim an improvement.

## 7. Engineering notes
- **Bit-exactness.** `ml/ref_forward.py` reproduces `core/mlp.c`'s float32 operation order: sequential sums, separate multiply and add, no FMA, no libm. It is vectorised over a batch, so a 12 000-observation parity run takes seconds.
- **Input builder.** `ml.ref_forward.obs_to_input` is bitwise equal to `ls_mlp_obs_to_input` on 2 040 simulator observations.
- **PyTorch vs reference.**
  - In distribution: ≤ 3e-6 rad.
  - On closed-loop inputs where the cube has fallen off the table and keeps falling (cube z down to −1.7 km; the scene has no floor below the table): outputs reach ~7e4 rad, and the relative float32 difference is ≤ 8.5e-4. Those targets are meaningless; rt-core's gate clamps them.
- **Success definition for policy rollouts.** `env.success()` must hold for 5 consecutive ticks, within 400 ticks. The oracle's own runner instead requires its phase to be `done`, which a learned policy does not have.

## 8. Sources
- DART: https://arxiv.org/abs/1703.09327
- Deep ensembles: https://arxiv.org/abs/1612.01474
- ACT / temporal ensembling: https://arxiv.org/abs/2304.13705
- Conformal prediction tutorial: https://arxiv.org/abs/2107.07511
- Rewind-IL / TIDE: https://arxiv.org/abs/2604.16683 (HTML v2 read for Eq. 1–3)
- Direction reversal / SafeContract: https://arxiv.org/abs/2605.28726
- HG-DAgger: https://arxiv.org/abs/1810.02890
- Sirius: https://arxiv.org/abs/2211.08416

## Commands (from repo root)
```
PYTHONPATH=. .venv/bin/python -m ml.datagen --n 400 --out ml/data/demos_nominal_400.npz
PYTHONPATH=. .venv/bin/python -m ml.scaling                       # 25..400 demos, val seeds
PYTHONPATH=. .venv/bin/python -m ml.train                         # v1 = 200 demos (make train)
PYTHONPATH=. .venv/bin/python -m ml.select_exec --model ml/artifacts/v1
PYTHONPATH=. .venv/bin/python -m ml.calibrate --model ml/artifacts/v1
PYTHONPATH=. .venv/bin/python -m ml.parity --model ml/artifacts/v1
PYTHONPATH=. .venv/bin/python -m ml.report --model ml/artifacts/v1 --n 500
PYTHONPATH=. .venv/bin/python -m ml.retrain --base ml/artifacts/v1 --collect 200 --name v2 --control v2_control
.venv/bin/python -P -m pytest -q -o pythonpath=. tests/py/test_ml_*.py
```
