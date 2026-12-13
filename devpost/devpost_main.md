<!--
Devpost submission text for the MAIN entry. Owner: BD.
TEMPLATE: every number is a {{summary.KEY}} / {{recgate.KEY}} / {{qnx.KEY}} token rendered from evidence/ by `make devpost`
(tools/render_devpost.py) into devpost/rendered/devpost_main.md. Paste the RENDERED file, never this one.
Rules checked by `make verify` (check "docs"): no hand-typed result numbers; a QNX number only on a line
labelled [QNX], a HOST number only on a line labelled [HOST]; the rendered file must be up to date.
{{link.KEY}} tokens are URLs filled in at submission time.
Fields map to the Devpost form: Project name, Elevator pitch (tagline), "About the project" (markdown),
Built with, Try it out links, Video link, Category.
-->

# Project name
Lockstep — Ask. Fork. Test.

# Elevator pitch (≤ 140 characters)
Others gate what the AI does; Lockstep grades what it asks, and turns each robot's call for help into a test, on QNX 8.

<!-- 119 characters; recount after any edit -->

# Category
Robotics & Medical

# Built with
c, qnx-8.0, qnx-resource-manager, qnx-secpol, qemu, mujoco, python, pytorch, numpy, scipy, three.js, github-actions

# Try it out
- Repository: {{link.repo}}
- Judge's guide (every claim → file:line, one command each): {{link.judge_md}}
- One command, no QNX, no setup (Docker): `make docker-demo` runs the multi-process demo, the tests, `make verify` and the licence guard in a container
- Reproduce on a laptop, no QNX needed: `make demo-host` (writes to `build/demo/`), then `make verify`
- Live site (a product page, and a playground with the incident scrubber, operator inbox, release gate and QNX lane): {{link.site}}
- Run it live: `make live`, then the site's Live run page. It computes a fresh episode, its ghost forks and the verdict while you watch. On the platform the evidence was recorded on, seeds from the evaluation come back bit-identical to it. With a QNX SDP image built, the same page boots QNX 8.0 in QEMU and runs a held HELP live on the kernel (event order only, never timing).
- Frozen version: tag [`submission-rc8`]({{link.repo}}/tree/submission-rc8)

---

# About the project

![Lockstep: the robot asks, the ghost fork shows what would have happened alone]({{link.hero_gif}})

**Every number on this page carries a label: [QNX] = produced on QNX 8.0 (x86_64 guest in QEMU); [HOST] = produced by the same C code on macOS, for large-N statistics. The robot is simulated.**

**Others gate what the AI does; Lockstep grades what it asks.** Most AI-on-a-real-time-OS designs put a gate between the model and the motors that says ALLOW or DENY. Lockstep keeps that gate, and adds the part nobody grades: every time the robot asks a human for help, a ghost fork of the simulated world shows what would have happened if nobody came, the ask gets a verdict, and the moment becomes a test the next model must pass.

**The short version.**

- **Asking that pays off.** Trained on Lockstep's own fork labels, an "askvalue" head rescues **{{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}}** failing episodes per ask at a 10% ask rate vs **{{summary.firstask_lowbudget_net_rescue_per_ask_random}}** for random asking (difference 95% CI {{summary.firstask_lowbudget_askvalue_minus_random_ci95}}); a clock cannot ask that rarely. The 10% rate is a pre-registered *secondary* budget; at the primary budget ({{summary.ask_budget|pct}} of episodes) the rule shipped a deadline-or-risk hybrid that ties the clock ({{summary.firstask_net_rescue_per_ask_deadline_or_risk}} vs {{summary.firstask_net_rescue_per_ask_clock}}) [HOST].
- **On QNX 8.0, a robot's "help me" is a message the core simply does not answer.** The model is REPLY-blocked in the kernel, the arm holds, and only the console with the `lockstep/takeover` permission can resolve it; if the model hangs, dies or misbehaves, the core holds the arm anyway. **{{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}}** fault-injection runs ended in the expected HOLD, and the shipped detector asked for help unforced on card {{summary.qnx_help_seed}}, held by the kernel [QNX].
- **Every ask gets a verdict.** Of {{summary.verdict_justified+verdict_unnecessary+verdict_too_late+verdict_ambiguous}} deployed asks, ghost forks judged {{summary.verdict_justified}} JUSTIFIED, {{summary.verdict_unnecessary}} UNNECESSARY, {{summary.verdict_too_late}} TOO LATE and {{summary.verdict_ambiguous}} AMBIGUOUS, with {{summary.replay_fidelity}} replays bit-exact [HOST]. Each justified or too-late ask becomes a regression card that gates the next release.
- **We tried to beat the clock, pre-registered, and report the miss.** A conformal recoverability gate (ask only while a takeover can still help) beat a fixed clock per ask on fresh episodes, {{recgate.rg_gate_net_rescue_per_ask}} vs {{recgate.rg_clock_net_rescue_per_ask}} net rescues (difference {{recgate.rg_diff_net_point}}, 95% CI {{recgate.rg_diff_net_ci95}}), but it fails our pre-registered 15% rescue guard ({{recgate.rg_gate_rescues}} rescues vs {{recgate.rg_clock_rescues}}), so it is **not a win** and the shipped detector is unchanged [HOST].
- **Same hostile process, two QNX images.** Of {{qnx.qnx_open_vs_secure_actions}} hostile actions tried as the deployed identity (uid 1100), the open image denied {{qnx.qnx_open_vs_secure_denied_open_uid1100}} and our secpol image denied {{qnx.qnx_open_vs_secure_denied_secure_uid1100}} [QNX]. Table below, with what secpol cannot deny.

## Inspiration
Learned robot policies are getting good enough to deploy, and the field has settled on one safety habit: when the model is unsure, it should **ask a human for help**. We found three problems with that habit.

1. **Nobody grades the asks in deployment.** A robot that asks too often wastes the operator; one that asks too late breaks something. RESCUE (arXiv 2610.13516) showed offline that an alarm has to be judged counterfactually: would the run have failed without it?
2. **The moment is lost.** When a human takes over, the incident becomes an anecdote in a log, not a test. The next model ships and nobody checks whether it fails the same way again.
3. **The AI usually runs next to the motors.** If the model process hangs, floods or dies, what holds the arm?

## What it does
Lockstep is a small real-time core on QNX 8.0 plus an evaluation loop around it:

1. **Run.** A learned policy (an ensemble of 5 small neural networks in plain C) drives a simulated SO-101 arm through pick-and-place. The policy never touches the arm: it sends action chunks to **rt-core**, a QNX resource manager that owns the servo bus and checks every command against joint, speed and workspace limits under a short lease.
2. **Ask.** The shipped help detector is a small learned **risk head** (a 27-32-32-1 MLP on the policy input and a task clock, trained on episode outcomes, threshold set on a disjoint calibration split) **OR a deadline** at a fixed task tick, whichever fires first. When it fires, the policy sends a HELP message and rt-core **does not reply**: the policy stays REPLY-blocked in the kernel, the arm holds, and only a console with the `lockstep/takeover` permission can take over and resolve the request.
3. **Fork.** At the moment of the ask, Lockstep forks the simulated world. In the *ghost* branch nobody comes; in the real branch a human (scripted oracle) helps. Each ask gets a verdict: **JUSTIFIED** (it would have failed alone), **UNNECESSARY** (it would have been fine), **TOO LATE** (already failing) or **AMBIGUOUS**. Of {{summary.verdict_justified+verdict_unnecessary+verdict_too_late+verdict_ambiguous}} deployed asks, {{summary.verdict_justified}} were justified, {{summary.verdict_unnecessary}} unnecessary and {{summary.verdict_too_late}} too late [HOST]. The too-late share is mostly the head: {{summary.verdict_too_late_by_head}} of the {{summary.verdict_too_late}} too-late asks came from the risk head and {{summary.verdict_too_late_by_deadline}} from the deadline ({{summary.asks_by_head}} head asks, {{summary.asks_by_deadline}} deadline asks) [HOST]. The head is trained to predict that an episode fails, so it often fires once the failure is already locked in; that is exactly what the forks are there to show. Too-late asks are still compiled into cards, because they mark where an earlier ask was needed.
4. **Test.** Every justified or too-late ask is compiled into a **scenario card** (seed, initial state, perturbations, faults, expected outcome) in a held-out regression suite. A retrained model must pass it before release, and a deliberately broken model must fail it.

The whole loop is visible on the site. The start page shows the arm replaying a recorded incident beside a terminal that prints the same incident's safety-core modes as they happen; the playground puts every experiment in one place, each with the question it answers, its evidence files and the command that reproduces it. In it, an incident scrubber replays each ask with the ghost arm next to the real one and stamps the verdict where the branches split; an operator inbox shows a held HELP the way the operator sees it (policy REPLY-blocked, TAKE, command stream, RESOLVE, RELEASE); the release gate shows which incidents the new model fixed, broke or left for review; and the QNX page shows the on-target fault matrix, the kernel's event order during a held HELP and the open-vs-secure table.

## The gate is honest (and that is a result)
v2 fixed **{{summary.heldout_fixed}} of {{summary.heldout_cards}}** held-out incident cards and regressed **{{summary.heldout_regressed}}**; the release gate says {{summary.release_gate}} [HOST]. A data-matched control (same extra data, no incident targeting) also fixed {{summary.control_heldout_fixed}} of {{summary.heldout_cards}}, so we do not credit the verdicts for the fixes [HOST]. The control also broke held-out card {{summary.control_regressed_heldout_seed}} ({{summary.control_regressed_card_v1_k}}/{{summary.control_regressed_card_n}} → {{summary.control_regressed_card_control_k}}/{{summary.control_regressed_card_n}}) and fails the gate ({{summary.control_gate}}) [HOST]. v2 also lost ground on that card, {{summary.control_regressed_card_v1_k}}/{{summary.control_regressed_card_n}} → {{summary.control_regressed_card_v2_k}}/{{summary.control_regressed_card_n}}, short of the pre-registered regression threshold [HOST]. The rule, written down before the run: a card is *fixed* if v1 passes ≤ 3/10 seeds and v2 ≥ 7/10, *regressed* if v1 ≥ 7/10 and v2 ≤ 3/10; anything else is unchanged or still failing. One card is too few to credit the verdicts, and we don't, but it shows the gate doing its job. A deliberately broken model: gate **{{summary.known_bad_gate}}** [HOST]. On 200 fresh perturbed cards, success went from {{summary.v1_perturbed_success}} to {{summary.v2_perturbed_success}}, exact McNemar p = {{summary.mcnemar_p|2}}: no detectable change [HOST]. The gate passes v2 because nothing regressed, not because v2 is better, and it says so.

## A pre-registered gate that did not win
The shipped detector ties a fixed clock, so we tried to beat the clock properly. The idea: when an ask comes too late, the takeover cannot rescue the episode, so a detector should ask only while the episode is still recoverable. We wrote the rule down first (`evalx/preregistration_v2.yaml`, hash-locked in `evidence/eval/prereg_v2.lock.json`; every pipeline step refuses to run without the lock, and `make verify` checks the file against it. We locked it before generating the fresh episode pools; git history alone cannot prove that order, so we state it as our process): never ask before the clock's own deadline, then ask at the first tick in a short window where a split-conformal recoverability score clears its threshold (alpha 0.10 primary, alpha 0.05 secondary); otherwise raise a **NEEDS_RESET** incident instead of asking. A win needed two things: a higher net rescue rate per ask than the clock (bootstrap CI above zero) **and** losing no more than 15% of the clock's rescues (the rescue guard, decided on the lower end of its bootstrap CI).

- **Per ask, it wins:** {{recgate.rg_gate_net_rescue_per_ask}} vs {{recgate.rg_clock_net_rescue_per_ask}} net rescues per ask, difference {{recgate.rg_diff_net_point}} (95% CI {{recgate.rg_diff_net_ci95}}), with {{recgate.rg_gate_asks}} asks instead of {{recgate.rg_clock_asks}} [HOST].
- **On rescues, it fails the guard:** {{recgate.rg_gate_rescues}} rescues vs the clock's {{recgate.rg_clock_rescues}}, ratio CI {{recgate.rg_guard_ratio_ci95}}, lower bound under the pre-registered threshold [HOST]. By our own rule that is **not a win**.
- **The secondary setting** (alpha 0.05) passes both tests: difference CI {{recgate.rg_a05_diff_net_ci95}}, {{recgate.rg_a05_rescues_lost}} rescues lost [HOST]. It was registered as secondary, so we report it and do not promote it after the fact.
- **NEEDS_RESET:** the primary gate vetoed {{recgate.rg_needs_reset}} asks as unrecoverable; the clock's executed ask would have rescued {{recgate.rg_needs_reset_wrong}} of them [HOST].
- **What ships:** unchanged. Both gates are exported as `LSHELP03` detector files next to the shipped one; switching would mean re-running the deployed incidents, fault matrix, demo and QNX lanes.

## Open image vs secure image
The same hostile process, running as `policy_t`, tries the same actions on two QNX 8.0 images built from the same code: the open image (no Lockstep secpol policy) and the secure image (our policy). uid 1100 is the identity rt-core gives the policy it spawns. Outcomes and errno names only; no timing.

{{table.open_vs_secure}}

## Honest limits
- **What secpol cannot deny on QNX 8.0.** A process that rt-core did not spawn can still fork, and a uid-0 process can still signal rt-core (both visible in the table). The policy rt-core spawns at boot runs as uid 1100 with fork denied, which `make verify` checks from the secure lane [QNX].
- **Linux confinement.** The Linux host shim confines the policy with Landlock plus seccomp; the Landlock layer has not been tested on a kernel with Landlock enabled.
- **The recoverability gate is not a win** (above), and the shipped detector only ties the clock.
- **The QNX help card.** Card {{summary.qnx_help_seed}} was chosen by a fixed seed order set before the QNX lane ran (docs/QNX_BUILD.md) [QNX].
- **Emulation only.** Every QNX result is from the x86_64 guest under QEMU TCG; no hardware, no aarch64 lane, no QNX timing.

## How we built it
- **Real-time core (C11, QNX 8.0; evidence from the x86_64 guest in QEMU TCG; aarch64 cross-builds with `-Werror`, image pending the QEMU-virt BSP).** `rt-core` is a resource manager serving `/dev/lockstep/{cmd,takeover,status,ghost,log}`. The decision logic (`core/gate.c`) is pure, deterministic C with no OS calls, so the same file is unit-tested on the host and runs on QNX. Modes: BOOT → HOLD → POLICY ⇄ HELP → HUMAN. Every decision is appended to a hash-chained JSONL log with no wall-clock fields.
- **The robot only sees bytes.** The simulated arm sits behind a byte-level emulator of the Feetech STS servo protocol; QEMU connects the guest's COM2 (`devc-ser8250`) to it, so rt-core reads and writes the packets a real SO-101 bus would carry, including injected faults.
- **Policy (PyTorch → plain C).** Demonstrations from a scripted IK expert with injected noise (DART) train a 5-member MLP ensemble, run by `core/mlp.c` (no libm, ReLU only, `-ffp-contract=off`). C and the Python reference agree: {{summary.parity_check}} [HOST]. The same policy binary gives byte-identical outputs on QNX and on the host build on every recorded tick ({{summary.qnx_host_io_agreement}} in the committed run; how many ticks a run covers varies with the emulator) [QNX].
- **Help detector.** Ensemble variance was our first detector and lost to a clock. The shipped `help_head.lsh` (format `LSHELP02`) is the risk head plus a deadline, chosen by a selection rule we pre-registered and hash-locked (`evalx/preregistration.yaml`, lock in `evidence/eval/prereg.lock.json`, checked by `make verify`).
- **Ghost fork.** Snapshot ring in MuJoCo; "continue alone" vs "held + oracle", K replays each, Beta-quantile verdicts, plus a replay-fidelity check: {{summary.replay_fidelity}} replays bit-exact [HOST].
- **Regression gate.** HG-DAgger retraining with a data-matched control; nominal / seen-incident / held-out splits; exact McNemar on shared seeds, Wilson intervals; verdict PASS / FAIL / INVALID.
- **Evidence.** `make evidence` regenerates every number into `evidence/summary.json`; `make devpost` renders this page from it; `make verify` re-checks the committed evidence and that this text, the README and the site agree with it.

## Why real-time, why QNX
Lockstep only works if the "ask" and the "hold" do not depend on the model behaving. On QNX they don't. The ask is a **held reply**: a kernel blocking state, visible in `pidin`, not a flag the model polls. If the policy hangs, its lease expires and rt-core, a separate higher-priority process with its own channel, holds the arm; if it dies, the kernel's death notification puts rt-core in HOLD(POLICY_DEATH) even while a HELP is held; if it misbehaves, our **secpol** policy (custom class `lockstep{takeover}`, custom ability with no default domain) denies it the arm path, `socket()` and the takeover node with EPERM; and at boot rt-core writes the **HOLD frame before networking starts**. On a general-purpose OS each of these becomes a heartbeat, a watchdog thread or a convention the model process could break. The 20 Hz loop is simulated; what QNX gives us is that isolation, ordering and death detection are properties of the OS, not of our code.

## QNX technology (how Lockstep uses QNX 8.0, with evidence)
**Where to find the QNX connection.** Code: `runtime/plat_qnx.c` (`ls_io_msg` returns `_RESMGR_NOREPLY` for a HELP; `ls_unblock`; `ls_plat_spawn` with `secpol_posix_spawnattr_settypeid` and `procmgr_ability`; `ls_plat_weights_prepare` with `shm_ctl(SHMCTL_SEAL)`), `qnx/secpol/lockstep.pol`, `qnx/mkimage.sh` (the secure boot image). Output: the target logs under `evidence/qnx/`. Live: `make live`, then the site's Live run page, QNX 8.0 target tab, boots the secure image in QEMU and runs a held HELP on the kernel. Build: QNX SDP 8.0, `qcc`, x86_64 target in QEMU (`docs/SETUP_QNX.md`).

Feature IDs refer to the QNX feature table in {{link.judge_md}} (section "QNX feature table": code `file:line` + on-target log per feature). Lane files are in `evidence/qnx/x86_64-tcg-secure/`.

| QNX capability | How Lockstep uses it | Evidence |
|---|---|---|
| Native message passing, held reply | A HELP request is a message rt-core does not reply to (`_RESMGR_NOREPLY`) until a human resolves it; the kernel trace shows the policy REPLY-blocked from `ls:help_send` until `ls:takeover_resolve`. | F02, F12 · `evidence/qnx/trace_order_qnx-help-*.json` · lane.json `help_held` |
| Resource managers | rt-core serves `/dev/lockstep/*`; the takeover node has its own permission check; `io_unblock` handled for a held client. | F13, F03 · lane.json `io_unblock` |
| Security policies (secpol) | Custom class + ability; the policy runs as `policy_t` and gets EPERM on the arm path, on `socket()` and on takeover (our own policy, secure image built with `secpolgenerate` → merge). | F06, F07, F11 · lane.json `secpol_negative` |
| Process lifecycle | Policy death (kill, SIGSTOP, death while held) → HOLD with the expected reason; the weights live in sealed shared memory and QUARANTINE revokes the mapping. | F04, F05, F09, F15 · lane.json `death_paths`, `weights_revoke` · `evidence/qnx/fault_matrix_qnx.json` |
| Spawn control | Policy spawned with a type id and locked abilities (`posix_spawn` SETTYPEID). | F08 · JUDGE.md QNX feature table |
| Startup / boot customisation | rt-core writes the HOLD frame before networking and sshd start. | F01 · lane.json `boot_order`, `boot_console.txt` |
| Microkernel architecture | The safety core, the policy, the console, the ghost simulator and the bus link are separate processes with separate address spaces; killing or stalling the policy cannot take rt-core down (QNX fault matrix rows `policy_kill` and `policy_sigstop`). | F04, F05 · `evidence/qnx/fault_matrix_qnx.json` |
| Real-time services | Private channel, fixed-priority pulses for the control tick and death events, a priority band above the policy, lease watchdog (a liveness guard; we publish no timing). | F10, F05 · JUDGE.md QNX feature table |

Fault matrix on QNX 8.0 ({{summary.qnx_fault_matrix_arch}} guest): {{summary.qnx_fault_matrix_pass}} of {{summary.qnx_fault_matrix_total}} injected runs over {{summary.qnx_fault_rows}} scenarios ended in the expected mode and reason code [QNX]. On the host build, {{summary.fault_matrix_pass}} of {{summary.fault_matrix_total}} runs passed with {{summary.unsafe_bus_writes}} unsafe bus writes across every hostile control tick ({{summary.hostile_ticks}} in the committed run; the count varies with scheduling) [HOST].

**What we do not claim.** Lockstep is a research prototype on a simulated arm. It is not certified and is not a safety function; the architecture keeps the learned model *outside* the safety path. Every QNX number comes from the x86_64 guest under QEMU TCG; we have no aarch64 or hardware lane. We publish no QNX timing or performance figures (QNX Everywhere licence §4.6(i)); lead times are "N control ticks at 20 Hz simulated".

## Try it out
The judged version is frozen at git tag **`submission-rc8`** ({{link.repo}}/tree/submission-rc8). One command each, from a fresh clone:

- `make docker-demo`: no QNX and no setup, only Docker. Builds the host-only image and runs the demo, the tests, `make verify` and the licence guard inside it.
- Or natively: `make setup` once (Python venv with pinned dependencies and the SO-101 model), then:
- `make test`: the C unit tests and the Python test suite.
- `make demo-host`: the multi-process Lockstep run over real sockets on your laptop, no QNX needed (writes `build/demo/`).
- `make verify`: re-checks every committed number (hash chains, SHA256SUMS, recomputed statistics, the QNX log scrub) and that this page, the README and the site agree with `evidence/summary.json`.
- `make evidence`: regenerates all the [HOST] statistics from scratch (slow).
- `make qnx-lanes`: reproduces the committed QNX lanes on the x86_64 guest (needs your own QNX SDP 8.0 licence; see docs/SETUP_QNX.md).

The judge's guide ({{link.judge_md}}) maps every claim on this page to a file, a line and one command.

## Challenges we ran into
- **Our first detector lost to a clock.** Ensemble disagreement, the textbook signal, was worse than asking at a fixed tick. We found a flaw in our own metric (it multi-counted asks), pre-registered a corrected first-ask protocol before scoring anything new, and kept the old metric visible.
- **Bit-exact C vs Python.** Help scores must match to the last bit or verdicts change: no fused multiply-add, no libm, ReLU only, parity tested on every build.
- **Making the ghost fork honest.** A fork means something only if the replay reproduces the real run up to the ask; we added a replay-fidelity check and an AMBIGUOUS verdict instead of forcing a call.
- **Publishing without timing.** Logs and evidence record logical ticks and event order only; a CI check rejects time-like fields in QNX logs.

## Accomplishments that we're proud of
- **Asks the robot initiates, held by the kernel, graded by a fork, gated in a release.** RESCUE showed offline that alarms must be judged counterfactually. Lockstep does it for every ask a deployed policy makes, with the ask itself a kernel-held reply on QNX, and compiles each ask into a regression card that gates the next release.
- **A tool that told us the truth.** The loop caught our own detector losing to a clock, our own retraining not beating a data-matched control, and our own pre-registered recoverability gate failing its rescue guard, and printed all three.
- {{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}} fault runs and {{summary.qnx_features_shown}}/{{summary.qnx_features_total}} mechanisms shown on QNX 8.0 [QNX]; everything reproducible: `make demo-host`, `make evidence`, `make verify`.

## What we learned
- Measuring a request for help needs a counterfactual; model accuracy is the wrong metric. The useful question is "what would have happened if nobody came?", and the answer can embarrass a popular signal.
- QNX message passing makes "wait for a human" a state you can see (`pidin`, kernel trace) and test, instead of a flag in a loop.
- Separating [HOST] statistics from [QNX] target behaviour made both easier to trust.

## Who it is for
A lab-automation team that retrains a learned arm every week (new plates, new reagents, new grasps) needs to know, before Monday's release, that last week's incidents are fixed and nothing old broke, and an architecture where a hung or dead model cannot hold the arm hostage. Lockstep gives them both, on the QNX image they ship. In the EU, the Machinery Regulation 2023/1230 applies from 20 January 2027 and lists machinery with machine-learning safety components in Annex I Part A; Lockstep was designed with that kind of assessment in mind (traceable asks, re-verifiable logs, the model outside the safety function). It does not make anything compliant.

## What's next
- **Real SO-101 hardware** on a Raspberry Pi 5 running QNX 8.0, using our STS servo-bus driver (our second entry) in place of the emulator; an aarch64 lane once the QEMU-virt BSP is installed.
- **Vision-language-action policies** as the learned layer, with the same HELP/HOLD contract.
- **A low-budget profile.** At a 10% ask rate the fork-trained askvalue head scores higher than the shipped hybrid; we shipped the hybrid because the rule pre-registered the {{summary.ask_budget|pct}} budget [HOST]. A low-budget profile that ships askvalue will be pre-registered for v3 before it is scored.
- **Hosted virtual-target CI:** run the regression gate against the exact QNX image you ship, on every model release.

## Business and impact
**Problem.** Teams deploying learned robot policies have no regression discipline for the moments their models ask for help, and need an architecture that keeps the model outside the safety path.

**Who pays.** Robotics teams shipping learned manipulation (lab automation first, then logistics and light industrial), and Tier-1s building physical-AI platforms on QNX.

**Product.** An open-core scoring library (verdicts, scenario cards, gate) plus a paid hosted service that runs the regression gate against QNX virtual targets on every model release, and enterprise evidence packs. Details and estimates: {{link.business_md}}.

**Why QNX benefits.** It gives ML teams a reason to put QNX in their CI from day one, before hardware, which fits QNX's virtual-targets and Physical AI direction.
