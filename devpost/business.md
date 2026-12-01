# Lockstep — business case (Devpost "Potential Impact")

Legend: **[S]** = sourced (link in §8), **[E]** = our estimate (method stated), **[A]** = assumption to validate.
No market-size figure here is ours unless marked [E]. We do not cite market-research TAM numbers we could not check.

## 0. One concrete user
A lab-automation team runs a learned arm that loads plates and reagents. Every week they retrain it on new grasps
and new labware and ship a new model on Monday. Today they cannot answer two questions before the release:
*are last week's incidents fixed, and did anything old break?* and *if the new model hangs or dies mid-move, what
holds the arm?* Lockstep answers the first with incident cards that gate the release (a deliberately broken model
fails the gate) and the second with a QNX core that holds the arm whatever the model process does. They are our
first design-partner profile [A]; logistics picking and light assembly have the same weekly-release shape.

## 0b. Why a real-time OS, concretely
The point is not speed (the control loop is a simulated 20 Hz). It is what breaks without the microkernel:
- **Held replies.** The ask is a kernel blocking state (the policy is REPLY-blocked on rt-core), so "waiting for a
  human" cannot be skipped by a buggy model and is visible to tools (`pidin`, kernel trace).
- **Death detection.** A killed, crashed or stopped model is reported by the kernel (disconnect, `procmgr` death
  event) to rt-core, a separate higher-priority process, which holds the arm: no heartbeat thread to trust.
- **secpol confinement.** The model process runs as `policy_t` and is denied the arm path, `socket()` and the takeover
  node (EPERM) by our policy, enforced by the OS, not by the model's own code.
- **Boot-to-HOLD.** rt-core writes the HOLD frame before networking or a shell exists.
On a general-purpose OS each of these becomes a watchdog, a convention or a container setting the model process
shares a failure domain with.

## 1. Problem
- Learned robot policies (imitation learning, vision-language-action models) are moving from labs into products.
  Their standard safety habit is "ask a human when unsure". Nobody grades those asks, and the incidents
  behind them rarely become regression tests. [S: RESCUE arXiv 2610.13516 on evaluating failure monitors; NVIDIA's
  2026 guidance on evaluating generalist robot policies]
- Evaluation is now a funded category of its own: independent robot-evaluation and simulation-testing startups
  raised seed rounds in 2026 (Robocurve, Antioch, Runtime.si). [S]
- Regulation is arriving: the EU Machinery Regulation 2023/1230 applies from 20 Jan 2027 and lists machinery with
  machine-learning-based safety functions with evolving behaviour in Annex I Part A (third-party conformity
  assessment). [S] Builders will need evidence of how ML behaviour is bounded and logged. Lockstep was designed with
  that kind of assessment in mind; it does not make anything compliant. It produces evidence and keeps the ML outside
  the safety function.
- QNX itself says it cannot safety-certify fast-moving AI software and keeps it separate from its safety
  products [S: QNX "Hands-on with physical AI" blog]. That separation is the architecture Lockstep implements.

## 2. Customer and buyer
| Segment | Who buys | Pain | Why now |
|---|---|---|---|
| Learned-manipulation teams (lab automation first; logistics picking, light assembly) | Head of ML / robotics platform lead | Each model release can regress on rare incidents nobody re-tests | Weekly model releases; fleets of tens to hundreds of arms [A] |
| Medical / surgical-assist robotics | Systems/safety engineering | Need traceable evidence that the AI is supervised and its asks are justified | Regulators ask how ML behaviour is bounded |
| Tier-1s and OEMs building physical-AI platforms on QNX | Platform product managers | Need a reference pattern for "ML proposes, RT core disposes" plus CI | QNX Physical AI push; Momenta chose QNX OS for Safety for its physical-AI platform (Aug 2026) [S] |

## 3. Product
1. **Open-core library (Apache-2.0):** help-score calibration, ghost-fork verdicts, scenario-card schema, regression gate statistics, hash-chained decision log + verifier. Purpose: adoption and standardisation of the scenario card.
2. **Lockstep Cloud (paid):** hosted regression gate that runs every model release against the customer's incident suite on QNX virtual targets and simulation; PR status checks; incident triage UI.
3. **Runtime (paid, per robot):** the rt-core pattern (held-reply HELP, takeover permission, lease, HOLD) packaged for QNX targets, with support.
4. **Evidence packs (enterprise):** exportable, re-verifiable decision logs and regression reports mapped to what assessors ask for.

## 4. Pricing (all [E], to be validated in customer interviews)
| Item | Price | Method |
|---|---|---|
| Lockstep Cloud team plan | ~$1,500 / month + scenario-hours | Anchored below one robotics engineer-week per month; comparable to CI/observability tools for robotics teams [A] |
| Scenario-hours | ~$0.50–2 / simulated scenario-hour | Cloud compute cost of a CPU sim + QNX VM ×3 margin [E] |
| Runtime licence | ~$100–300 / robot / year | Small fraction of a cobot bill of materials [A] |
| Evidence pack | ~$20–50k / product / year | Compared with external assessment consulting days [A] |
Illustrative only: 20 customers × $25k/yr cloud + runtime on 2,000 robots ≈ $0.7–1.1M ARR [E]. This is a sanity check of scale, not a forecast.

## 5. Competition and white space
| Player | What they do | Overlap | Gap Lockstep fills | Source |
|---|---|---|---|---|
| NVIDIA Isaac Lab-Arena / Isaac Lab | Open simulation framework for large-scale policy evaluation | Simulation-based policy evaluation | No target-OS runtime, no per-ask counterfactual verdict, no incident→test pipeline | [S] |
| Robocurve | Independent benchmarking of frontier AI on real robots ($10M seed, 2026) | Evaluation | Benchmarks models; does not gate a customer's releases on their own incidents | [S] |
| Antioch | Digital twins to validate AI robots before deployment ($8.5M, 2026) | Pre-deployment sim testing | No help-request scoring, no RTOS-side runtime | [S] |
| Runtime.si (YC F26) | Evaluation infrastructure for robotics | Eval infra | Early; no QNX target | [S] |
| dSPACE / Vector / Siemens HIL and SIL tools | Production test benches for ECUs and controllers | Target-in-the-loop CI | No ML-policy semantics (asks, verdicts, scenario cards) | general industry knowledge [A] |
| Foxglove, Rerun (observability) | Robot data visualisation and logs | Incident review | Visualise; do not turn incidents into gating tests | general industry knowledge [A] |
| In-house scripts at robot companies | Ad-hoc re-sim of failures | Everything | Not counterfactual, not statistically gated, not on the shipped OS image | [A] |
**White space:** nobody we found combines (a) a production RTOS target, (b) counterfactual scoring of each help request and (c) incident→held-out regression gating. In the ~200 audited hackathon repos, ~18 entries build "AI proposes, guard disposes", but none score the AI's requests for help. [S: our competitor audit, scratch notes]

## 6. Go-to-market
1. **Open source first (now → Q2 2027):** publish the library, the scenario-card schema and the STS servo-bus driver for QNX. Target the LeRobot / SO-101 community (a large open-source arm community) with the codelab. Success metric: external scenario cards contributed.
2. **Design partners (Q2–Q3 2027):** 3–5 manipulation teams; free cloud gate for their incident suites in exchange for case studies.
3. **QNX ecosystem channel:** list as a QNX partner solution for Physical AI; joint reference design "ML outside the safety path" on QNX OS 8; demos at QNX events (QNX shows open-source robot-arm demos at robotics shows [S]).
4. **Regulatory pull (2027+):** evidence packs for teams preparing machinery assessments under 2023/1230.

## 7. Why QNX benefits
- **Day-one QNX in ML pipelines.** ML teams adopt tools that sit in CI. A gate that runs on the QNX image they will ship brings QNX into the workflow before hardware is chosen. This fits QNX's virtual-targets "shift-left" message (cloud targets with binary parity) [S].
- **A reference pattern for Physical AI on QNX.** Held reply as "ask for help", secpol takeover permission, HOLD on model death: QNX-native answers to "how do I run a learned model next to actuators?"
- **Fits QNX's own position** that fast-moving AI stays outside its safety products [S].
- **Developer ecosystem:** the servo-bus driver and codelab give hobbyist arms (the same class QNX demos on Raspberry Pi) a path onto QNX 8.

## 8. Risks
| Risk | Mitigation |
|---|---|
| QNX runtime licensing on hosted runners | Commercial agreement with QNX for virtual targets; on-prem runner option |
| Sim-to-real gap makes ghost verdicts wrong on real robots | Replay-fidelity check, AMBIGUOUS verdict, calibrate on real logs (LeRobot datasets) before claiming |
| Big platforms (NVIDIA) add help-request scoring | Be the target-OS and evidence layer; integrate with their simulators rather than compete |
| Buyers want certification, not evidence | Partner with assessment bodies; never market as certification |

## 9. Sources
- RESCUE (counterfactual monitor evaluation): https://arxiv.org/abs/2610.13516
- NVIDIA, evaluating general-purpose robot policies: https://developer.nvidia.com/blog/how-to-evaluate-general-purpose-robot-policies-for-real-world-deployment/
- Robocurve $10M seed: https://runtimewire.com/article/robocurve-raises-10m-frontier-ai-robot-evaluations , https://www.ycombinator.com/companies/robocurve
- Antioch pre-seed / $8.5M: https://techcrunch.com/2026/04/16/this-simulation-startup-wants-to-be-the-cursor-for-physical-ai/ , https://www.therobotreport.com/antioch-raises-pre-seed-funding-accelerate-ai-robotics-testing/
- Runtime.si: https://app.dealroom.co/companies/runtime_si
- EU Machinery Regulation 2023/1230: https://osha.europa.eu/en/legislation/directive/regulation-20231230eu-machinery , https://www.ul.com/resources/navigating-new-eu-machinery-regulation-eu-20231230
- QNX on physical AI and AI certification boundary: https://qnx.software/en/blog/2026/hands-on-with-physical-ai-why-developers-need-qnx-everywhere
- QNX Physical AI at Robotics Summit 2026: https://www.therobotreport.com/qnx-brings-hands-on-demonstrations-new-research-2026-robotics-summit/
- QNX at CES 2027 (Physical AI, robot arms on Raspberry Pi): https://www.webdisclosure.com/press-release/qnx-brings-physical-ai-and-next-generation-software-defined-vehicle-innovation-to-ces-2027-6hnwU99nx2H
- Momenta selects QNX OS for Safety (newswire.com, Aug 19 2026; we do not repeat its safety claims): https://www.newswire.com/news/momenta-xheart-and-qnx-build-an-autonomous-driving-platform-certified-to-global
- QNX virtual targets: https://qnx.software/en/software/technologies/cloud-enablement/virtual-targets
- QNX + NVIDIA safety-critical edge AI (Hannover Messe 2026): https://www.newswire.com/news/qnx-and-nvidia-deepen-collaboration-to-advance-safety-critical-edge-ai-across
