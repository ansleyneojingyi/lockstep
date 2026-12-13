# Related work: who else works on this, what they struggle with, and what Lockstep adds

Lockstep sits where four lines of work meet: robots that **ask for help**, **interactive and fleet learning**
from human interventions, **runtime monitors** that keep a learned policy outside the safety path, and
**scenario-based testing** that turns failures into regression tests. Each line has a known problem. This page names
it and points to where Lockstep addresses it, and where it does not.

arXiv identifiers are given so each claim can be checked. Product descriptions are the vendors' own.

## 1. Deciding when to ask

| Work | What it does | The problem it leaves | Lockstep |
|---|---|---|---|
| KnowNo, *Robots That Ask For Help* (arXiv 2307.01928, CoRL 2023); Introspective Planning (2402.06529) | Conformal prediction decides when an LLM planner asks | Calibrated on prediction sets for language plans, not on whether a human could actually rescue the robot | The help head is split-conformal calibrated, and every real ask is then **graded by what happened without help** (ghost forks) |
| FIPER (2510.09459), SAFE (2506.09937), FAIL-Detect (2503.08558) | Failure predictors with conformal thresholds | SAFE warns that elapsed time can game fixed-length failures: a clock looks like a good detector | We report the **fixed clock as a baseline in every detector table**; the shipped detector ties it, and we say so |
| *Early Warning Signals for OpenVLA Failure* (2606.29699) | A probe with high AUROC still fires several warnings per clean episode | High AUROC is not a usable ask policy | We score detectors on **first ask per episode at a fixed ask budget**, by net rescues per ask, not by AUROC |
| RESCUE (2610.13516) | Counterfactual evaluation of whether acting on an alarm pays off | Evaluates monitors offline | Lockstep grades **each deployed ask** the same way, then turns it into a test |
| *Learning When a Robot Should Ask For Help* (2611.31925); RoboIntervene (2612.05133); MIND (2611.10400) | Learn when to request help, datasets of interventions, explaining failures from internal features | Stop at the decision; no link to the next release | The ask's verdict becomes a **scenario card the next model must pass** |
| *Strategic Decision Support for AI Agents* (2606.12587) | Minimise help requests while controlling the chance of missing a rescuable case | Theory | Our recoverability gate controls the rate of vetoed rescuable states the same way; it was pre-registered and **did not beat the clock on its rescue guard**, which we report |

## 2. Learning from interventions

| Work | What it does | The problem it leaves | Lockstep |
|---|---|---|---|
| HG-DAgger (1810.02890), ThriftyDAgger (2109.08273), Fleet-DAgger (2206.14349), Sirius (2211.08416) | Human-gated or robot-gated interactive imitation learning; allocate humans across a fleet | Assume interventions are worth their cost; rarely check each one | Each ask gets a verdict (justified, too late, unnecessary); retraining is keyed to those verdicts and compared with a **data-matched control** |
| π\*0.6 / RECAP (Physical Intelligence, 2511.14759) | Trains on demos, rollouts and expert interventions with a value function | Industrial scale, closed data | The same ingredient (a value of help) at hackathon scale, with every number re-derivable from committed files |
| Industry teleoperation fallback (Foundation, 1X, Pickle, Nimble, per ABI Research and Automate.org) | A remote human takes over edge cases | Pure teleoperation does not scale: roughly one operator per robot per shift | Asks are **budgeted** and their value measured (net rescues per ask, break-even ask cost), so a team can see whether its asks are worth an operator's time |

## 3. Keeping the learned policy outside the safety path

| Work | What it does | The problem it leaves | Lockstep |
|---|---|---|---|
| Simplex / runtime assurance; *The Safety Filter* (2309.05837); Mobileye RSS (1708.06374) | A verified fallback and a monitor around an unverified controller | The monitor is usually a thread or a convention the model process could break | On QNX the ask is a **held reply in the kernel**, the core is a separate process at a higher priority, death and stalls are OS events, and a custom security policy denies the policy the motor path |
| Rival entries in this hackathon (an LLM or MLP proposes, a QNX gate allows or denies) | ALLOW / DENY on each command | Nobody grades the model's requests for help | Lockstep keeps that gate and adds the grade |

## 4. Turning failures into tests

| Work | What it does | The problem it leaves | Lockstep |
|---|---|---|---|
| RoboGate (2603.22126) | Adaptive failure discovery for a pre-deployment gate; notes that a hard pass/fail release check "has no established equivalent in robotics" | Failures come from search, not from deployment | Cards come from **real deployed asks**, plus a falsifier split, with a gate that blocks regressions |
| Metriplane (open source, 2026) | Turns recorded workcell incidents into replay tests | Replays the incident; does not ask whether the human intervention was needed | The ghost fork answers that question for every ask |
| NVIDIA Isaac Sim guidance on CI for policies | Simulation as the regression layer | Names unstable, non-deterministic simulation as a practical obstacle | Replays are **bit-exact on the recording platform** (checked for every incident and in `make live`); across platforms we measured and documented the drift |
| Foretellix, Applied Intuition (coverage-driven verification) | Measure coverage of a scenario plan, not miles | Commercial | The release gate reports **scenario coverage**: every perturbation kind and pair of kinds, thin pairs and the kinds v2 never fixed (`evidence/eval/coverage.json`) |
| *Robot Learning as an Empirical Science* (2409.09491) | Best practices for policy evaluation | A checklist | Pre-registration with hash locks, Wilson intervals, McNemar tests, a failure taxonomy and published negative results |

## Where Lockstep is weaker

- **Simulation only.** No real servo, adapter or arm has been tested; several rivals show hardware.
- **One task and one robot.** The results are for a pick-and-place task on a simulated SO-101.
- **The detector ties a fixed clock** at the primary budget, and the pre-registered recoverability gate failed its rescue guard.
- **Determinism is per platform.** Bit-exact replay holds where the evidence was recorded; in a Linux container some episodes diverge.
- **No timing claims on QNX,** by licence; we show order and pass/fail instead.

Sources for the industry rows: [ABI Research on teleoperation](https://www.abiresearch.com/market-research/insight/7787186-teleoperation-minimizes-risk-for-physical-?hsLang=en),
[Automate.org on teleoperation for humanoids](https://www.automate.org/robotics/industry-insights/teleoperation-is-a-powerful-tool-for-humanoid-robots-but-transparency-is-key/aph),
[Metriplane announcement](https://discourse.openrobotics.org/t/metriplane-v0-3-0-turn-recorded-workcell-incidents-into-repeatable-regression-tests/57409),
[NVIDIA Isaac Sim FAQ on gated promotion](https://perspectives.nvidia.com/isaac-sim/task/faq/policy-testing-systems-ab-evaluation-gated-promotion-regression-baselines-robotics-cicd-1/).
