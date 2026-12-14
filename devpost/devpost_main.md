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
Lockstep: Ask. Fork. Test.

# Elevator pitch (≤ 140 characters)
Others gate what the AI does. Lockstep grades what it asks, and turns each robot's call for help into a test, on QNX 8.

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
- Codelab, entered for the Best Codelab/Tutorial bonus (also in the codelab field): https://github.com/qnx/codelabs/pull/143

---

# About the project

![Lockstep: the robot asks, the ghost fork shows what would have happened alone]({{link.hero_gif}})

**Quick note on labels.** Every number here is tagged. [QNX] means it came from QNX 8.0, running as an x86_64 guest in QEMU. [HOST] means it came from the same C code on my Mac, where I can run thousands of episodes for the statistics. The robot is simulated the whole way through.

Most designs that put AI on a real-time OS add a gate between the model and the motors, and the gate says allow or deny. Lockstep keeps that gate, but it also grades the thing nobody grades, which is the robot asking for help. Every time the robot asks, Lockstep forks the simulated world to see what would have happened if nobody came. The ask gets a verdict, and that moment becomes a test the next model has to pass.

**The short version**

- **Asking that actually pays off.** Trained on Lockstep's own fork labels, an "askvalue" head rescues **{{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}}** failing episodes per ask at a 10% ask rate. Random asking gets **{{summary.firstask_lowbudget_net_rescue_per_ask_random}}**, and the 95% CI on the difference is {{summary.firstask_lowbudget_askvalue_minus_random_ci95}}. A fixed clock can't ask that rarely. The 10% rate was our pre-registered secondary budget, though. At the primary budget ({{summary.ask_budget|pct}} of episodes), the rule picked a deadline or risk hybrid, and that one ties the clock, {{summary.firstask_net_rescue_per_ask_deadline_or_risk}} vs {{summary.firstask_net_rescue_per_ask_clock}} [HOST].
- **On QNX 8.0, "help me" is a message the core just doesn't answer.** The model sits REPLY-blocked in the kernel, the arm holds, and only the console with the `lockstep/takeover` permission can resolve it. If the model hangs, dies or misbehaves, the core holds the arm anyway. **{{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}}** fault runs ended in the expected HOLD, and the shipped detector asked for help on its own on card {{summary.qnx_help_seed}}, held by the kernel [QNX].
- **Every ask gets a verdict.** Out of {{summary.verdict_justified+verdict_unnecessary+verdict_too_late+verdict_ambiguous}} deployed asks, the ghost forks judged {{summary.verdict_justified}} JUSTIFIED, {{summary.verdict_unnecessary}} UNNECESSARY, {{summary.verdict_too_late}} TOO LATE and {{summary.verdict_ambiguous}} AMBIGUOUS. All {{summary.replay_fidelity}} replays were bit-exact [HOST]. Every justified or too late ask becomes a test card for the next release.
- **We tried to beat the clock, wrote the rule down first, and missed.** A recoverability gate (only ask while a takeover can still help) beat the fixed clock per ask on fresh episodes, {{recgate.rg_gate_net_rescue_per_ask}} vs {{recgate.rg_clock_net_rescue_per_ask}} net rescues, difference {{recgate.rg_diff_net_point}} with 95% CI {{recgate.rg_diff_net_ci95}}. But it failed our own 15% rescue guard, {{recgate.rg_gate_rescues}} rescues vs {{recgate.rg_clock_rescues}}. So by our rule it's **not a win**, and the shipped detector stays the same [HOST].
- **Same hostile process, two QNX images.** Out of {{qnx.qnx_open_vs_secure_actions}} hostile actions tried as the deployed identity (uid 1100), the open image denied {{qnx.qnx_open_vs_secure_denied_open_uid1100}} and our secure image denied {{qnx.qnx_open_vs_secure_denied_secure_uid1100}} [QNX].

## Inspiration
Learned robot policies are getting good enough to deploy, and the field has mostly agreed on one habit. When the model isn't sure, it should ask a human for help. I kept running into three problems with that.

1. **Nobody grades the asks.** A robot that asks too often wastes the operator's time. One that asks too late breaks something. RESCUE (arXiv 2610.13516) showed offline that you have to judge an alarm counterfactually, as in, would the run have failed without it?
2. **The moment gets lost.** When a human takes over, the incident ends up as a line in a log, not a test. The next model ships and nobody checks if it fails the same way again.
3. **The AI usually runs right next to the motors.** So if the model process hangs, floods or dies, what's actually holding the arm?

## What it does
Lockstep is a small real-time core on QNX 8.0, with an evaluation loop wrapped around it.

1. **Run.** A learned policy, an ensemble of 5 small neural networks written in plain C, drives a simulated SO-101 arm through pick and place. The policy never touches the arm. It sends action chunks to **rt-core**, a QNX resource manager that owns the servo bus and checks every command against joint, speed and workspace limits under a short lease.
2. **Ask.** The shipped help detector is a small learned **risk head** (a 27, 32, 32, 1 MLP on the policy input and a task clock, trained on episode outcomes, with its threshold set on a separate calibration split), **or a deadline** at a fixed task tick, whichever fires first. When it fires, the policy sends a HELP message and rt-core **doesn't reply**. The policy stays REPLY-blocked in the kernel, the arm holds, and only a console with the `lockstep/takeover` permission can step in and resolve it.
3. **Fork.** At the moment of the ask, Lockstep forks the simulated world. In the ghost branch nobody comes. In the real branch a human (a scripted oracle) helps. Each ask gets a verdict, **JUSTIFIED** (it would have failed alone), **UNNECESSARY** (it would have been fine), **TOO LATE** (it was already failing) or **AMBIGUOUS**. Most of the too late asks come from the risk head, {{summary.verdict_too_late_by_head}} of {{summary.verdict_too_late}}, and only {{summary.verdict_too_late_by_deadline}} from the deadline ({{summary.asks_by_head}} head asks, {{summary.asks_by_deadline}} deadline asks) [HOST]. That makes sense, since the head is trained to predict failure, so it often fires once the failure is already locked in. That's exactly what the forks are there to catch. Too late asks still become cards, because they mark where an earlier ask was needed.
4. **Test.** Every justified or too late ask turns into a **scenario card** (seed, starting state, perturbations, faults, expected outcome) in a held-out regression suite. A retrained model has to pass it before release, and a deliberately broken model has to fail it.

You can see the whole loop on the site. The start page shows the arm replaying a recorded incident next to a terminal that prints rt-core's modes as they happen. The playground has every experiment in one place, each with the question it answers, its evidence files and the command that reproduces it. There's an incident scrubber that replays each ask with the ghost arm next to the real one, an operator inbox that shows a held HELP the way an operator sees it, the release gate, and a QNX page with the fault matrix, the kernel's event order during a held HELP, and the open vs secure table.

## The gate is honest, and that's a result too
v2 fixed **{{summary.heldout_fixed}} of {{summary.heldout_cards}}** held-out incident cards and broke **{{summary.heldout_regressed}}**, so the release gate says {{summary.release_gate}} [HOST]. But a data-matched control (same extra data, no incident targeting) also fixed {{summary.control_heldout_fixed}} of {{summary.heldout_cards}}, so I don't give the verdicts credit for the fixes [HOST]. The control also broke held-out card {{summary.control_regressed_heldout_seed}}, from {{summary.control_regressed_card_v1_k}}/{{summary.control_regressed_card_n}} down to {{summary.control_regressed_card_control_k}}/{{summary.control_regressed_card_n}}, and it fails the gate [HOST]. v2 lost some ground on that card too, {{summary.control_regressed_card_v1_k}}/{{summary.control_regressed_card_n}} to {{summary.control_regressed_card_v2_k}}/{{summary.control_regressed_card_n}}, but not enough to cross the regression line we set beforehand [HOST]. The rule was written down before the run. A card counts as fixed if v1 passes 3/10 seeds or fewer and v2 passes 7/10 or more, and regressed if it's the other way round. A deliberately broken model gets a **{{summary.known_bad_gate}}** [HOST]. On 200 fresh perturbed cards, success went from {{summary.v1_perturbed_success}} to {{summary.v2_perturbed_success}}, exact McNemar p = {{summary.mcnemar_p|2}}, so no real change [HOST]. The gate passes v2 because nothing regressed, not because v2 is better, and it says that.

## A pre-registered gate that didn't win
The shipped detector only ties a fixed clock, so I tried to beat the clock properly. The idea is simple. If an ask comes too late, a takeover can't save the episode, so a detector should only ask while the episode can still be recovered. I wrote the rule down first and hash-locked it (`evalx/preregistration_v2.yaml`, lock in `evidence/eval/prereg_v2.lock.json`). Every pipeline step refuses to run without the lock, and `make verify` checks the file against it. I locked it before generating the fresh episode pools. Git history alone can't prove that order, so I'm stating it as my process. The rule is to never ask before the clock's own deadline, then ask at the first tick where a split-conformal recoverability score clears its threshold (alpha 0.10 primary, alpha 0.05 secondary), and otherwise raise a **NEEDS_RESET** incident instead of asking. To count as a win it needed two things, a higher net rescue rate per ask than the clock, and losing no more than 15% of the clock's rescues.

- **Per ask, it wins.** {{recgate.rg_gate_net_rescue_per_ask}} vs {{recgate.rg_clock_net_rescue_per_ask}} net rescues per ask, difference {{recgate.rg_diff_net_point}} (95% CI {{recgate.rg_diff_net_ci95}}), with {{recgate.rg_gate_asks}} asks instead of {{recgate.rg_clock_asks}} [HOST].
- **On rescues, it fails the guard.** {{recgate.rg_gate_rescues}} rescues vs the clock's {{recgate.rg_clock_rescues}}, ratio CI {{recgate.rg_guard_ratio_ci95}}, and the lower end is under the threshold [HOST]. By our own rule that's **not a win**.
- **The secondary setting** (alpha 0.05) passes both tests, difference CI {{recgate.rg_a05_diff_net_ci95}}, {{recgate.rg_a05_rescues_lost}} rescues lost [HOST]. It was registered as secondary, so I report it and don't promote it after the fact.
- **NEEDS_RESET.** The primary gate vetoed {{recgate.rg_needs_reset}} asks as unrecoverable. The clock's ask would have rescued {{recgate.rg_needs_reset_wrong}} of them [HOST].
- **What ships.** Nothing changes. Both gates are exported as `LSHELP03` detector files next to the shipped one. Switching would mean re-running the deployed incidents, the fault matrix, the demo and the QNX lanes.

## Open image vs secure image
The same hostile process, running as `policy_t`, tries the same {{qnx.qnx_open_vs_secure_actions}} actions on two QNX 8.0 images built from the same code. One is the open image with no Lockstep security policy, the other is the secure image with ours. uid 1100 is the identity rt-core gives the policy it spawns. I only report outcomes and errno, no timing [QNX].

- **Denied on the secure image, allowed on the open one.** Opening the servo bus, writing a byte to it, gaining I/O privilege, opening a network socket, spawning a process, and raising its priority into the control band. All EPERM on the secure image.
- **Denied on both.** Opening the takeover node and sending a takeover request (EACCES as uid 1100), and mapping the sealed weights writable (EACCES).
- **Signalling rt-core.** Allowed on the open image. On the secure image it's denied for the deployed uid 1100 (EPERM), but a uid 0 process can still do it.
- **Still allowed everywhere.** Forking, and opening the command node, which is the policy's normal channel anyway.

## Honest limits
- **What secpol can't deny on QNX 8.0.** A process rt-core didn't spawn can still fork, and a uid 0 process can still signal rt-core. You can see both in the table. The policy that rt-core spawns at boot runs as uid 1100 with fork denied, and `make verify` checks that from the secure lane [QNX].
- **Linux confinement.** The Linux host shim confines the policy with Landlock plus seccomp, but I haven't tested the Landlock part on a kernel that has Landlock turned on.
- **The recoverability gate isn't a win**, and the shipped detector only ties the clock.
- **The QNX help card.** Card {{summary.qnx_help_seed}} was picked by a fixed seed order that was set before the QNX lane ran (docs/QNX_BUILD.md) [QNX].
- **Emulation only.** Every QNX result comes from the x86_64 guest under QEMU TCG. No hardware, no aarch64 lane, and no QNX timing.
- **Not a safety product.** Lockstep is a research prototype on a simulated arm. It isn't certified and it isn't a safety function. The whole point of the design is that the learned model stays outside the safety path.

## How we built it
- **Real-time core.** C11 on QNX 8.0, with evidence from the x86_64 guest in QEMU TCG. It also cross-builds for aarch64 with `-Werror`, but that image is waiting on the QEMU virt BSP. `rt-core` is a resource manager serving `/dev/lockstep/{cmd,takeover,status,ghost,log}`. The decision logic in `core/gate.c` is pure, deterministic C with no OS calls, so the exact same file is unit-tested on the host and runs on QNX. The modes go BOOT, HOLD, POLICY, HELP, HUMAN. Every decision goes into a hash-chained JSONL log with no wall-clock fields.
- **The robot only sees bytes.** The simulated arm sits behind a byte-level emulator of the Feetech STS servo protocol. QEMU connects the guest's COM2 (`devc-ser8250`) to it, so rt-core reads and writes the same packets a real SO-101 bus would carry, faults included.
- **Policy, PyTorch to plain C.** Demonstrations from a scripted IK expert with injected noise (DART) train a 5 member MLP ensemble, which runs in `core/mlp.c` with no libm, ReLU only and `-ffp-contract=off`. The C and the Python reference agree, {{summary.parity_check}} [HOST]. The same policy binary gives byte-identical outputs on QNX and on the host build on every recorded tick, {{summary.qnx_host_io_agreement}} in the committed run [QNX].
- **Help detector.** Ensemble variance was my first detector, and it lost to a clock. The shipped `help_head.lsh` is the risk head plus a deadline, picked by a selection rule I pre-registered and hash-locked (`evalx/preregistration.yaml`, checked by `make verify`).
- **Ghost fork.** A snapshot ring in MuJoCo. Each ask is replayed K times as "continue alone" and as "held, then oracle", with Beta-quantile verdicts and a replay-fidelity check, {{summary.replay_fidelity}} replays bit-exact [HOST].
- **Regression gate.** HG-DAgger retraining with a data-matched control, nominal, seen incident and held-out splits, exact McNemar on shared seeds, Wilson intervals, and a PASS, FAIL or INVALID verdict.
- **Evidence.** `make evidence` regenerates every number into `evidence/summary.json`. `make devpost` renders this page from it. `make verify` re-checks the committed evidence and that this text, the README and the site all agree with it.

## Why real-time, and why QNX
Lockstep only works if the ask and the hold don't depend on the model behaving. On QNX they don't. The ask is a **held reply**, which is a kernel blocking state you can see in `pidin`, not some flag the model has to poll. If the policy hangs, its lease runs out and rt-core, a separate higher-priority process with its own channel, holds the arm. If it dies, the kernel's death notification puts rt-core in HOLD(POLICY_DEATH), even while a HELP is being held. If it misbehaves, our **secpol** policy denies it the arm path, `socket()` and the takeover node with EPERM. And at boot, rt-core writes the **HOLD frame before networking even starts**. On a general-purpose OS, each of those turns into a heartbeat, a watchdog thread or a convention that the model process could break. The 20 Hz loop is simulated. What QNX gives me is that isolation, ordering and death detection are properties of the OS, not of my code.

## How Lockstep uses QNX 8.0
**Where to look.** The code is in `runtime/plat_qnx.c` (`ls_io_msg` returns `_RESMGR_NOREPLY` for a HELP, plus `ls_unblock`, `ls_plat_spawn` with `secpol_posix_spawnattr_settypeid` and `procmgr_ability`, and `ls_plat_weights_prepare` with `shm_ctl(SHMCTL_SEAL)`), `qnx/secpol/lockstep.pol` and `qnx/mkimage.sh` for the secure boot image. The target logs are under `evidence/qnx/`. To see it live, run `make live`, open the Live run page, go to the QNX 8.0 target tab, and it boots the secure image in QEMU and runs a held HELP on the kernel. Building it needs QNX SDP 8.0 and `qcc`, with an x86_64 target in QEMU (`docs/SETUP_QNX.md`).

The feature IDs below point to the QNX feature table in the judge's guide, {{link.judge_md}}, which has the code file and line plus an on-target log for each one. Lane files are in `evidence/qnx/x86_64-tcg-secure/`.

- **Message passing, held reply.** A HELP is a message rt-core doesn't reply to (`_RESMGR_NOREPLY`) until a human resolves it. The kernel trace shows the policy REPLY-blocked from `ls:help_send` until `ls:takeover_resolve`. Evidence F02, F12, `evidence/qnx/trace_order_qnx-help-*.json`.
- **Resource managers.** rt-core serves `/dev/lockstep/*`, the takeover node has its own permission check, and `io_unblock` is handled for a held client. Evidence F13, F03.
- **Security policies (secpol).** A custom class and ability. The policy runs as `policy_t` and gets EPERM on the arm path, on `socket()` and on takeover. The secure image is built with `secpolgenerate` and then merged with our policy. Evidence F06, F07, F11.
- **Process lifecycle.** Policy death (kill, SIGSTOP, or death while held) goes to HOLD with the expected reason. The weights live in sealed shared memory, and QUARANTINE revokes the mapping. Evidence F04, F05, F09, F15, `evidence/qnx/fault_matrix_qnx.json`.
- **Spawn control.** The policy is spawned with a type id and locked abilities (`posix_spawn` SETTYPEID). Evidence F08.
- **Boot customisation.** rt-core writes the HOLD frame before networking and sshd start. Evidence F01.
- **Microkernel architecture.** The safety core, the policy, the console, the ghost simulator and the bus link are all separate processes with separate address spaces. Killing or stalling the policy can't take rt-core down. Evidence F04, F05.
- **Real-time services.** A private channel, fixed-priority pulses for the control tick and death events, a priority band above the policy, and a lease watchdog. It's a liveness guard, and I publish no timing. Evidence F10, F05.

The fault matrix on QNX 8.0: {{summary.qnx_fault_matrix_pass}} of {{summary.qnx_fault_matrix_total}} injected runs over {{summary.qnx_fault_rows}} scenarios ended in the expected mode and reason code [QNX]. On the host build, {{summary.fault_matrix_pass}} of {{summary.fault_matrix_total}} runs passed with {{summary.unsafe_bus_writes}} unsafe bus writes across every hostile control tick [HOST]. I don't publish any QNX timing or performance figures (QNX Everywhere licence §4.6(i)), so lead times are written as control ticks at a simulated 20 Hz.

## Try it out
The judged version is frozen at git tag **`submission-rc8`**, {{link.repo}}/tree/submission-rc8. Each of these is one command from a fresh clone.

- `make docker-demo` needs no QNX and no setup, just Docker. It builds the host-only image and runs the demo, the tests, `make verify` and the licence guard inside it.
- Or natively, run `make setup` once, then:
- `make test` for the C unit tests and the Python tests.
- `make demo-host` for the multi-process Lockstep run over real sockets on your laptop, no QNX needed.
- `make verify` to re-check every committed number and that this page, the README and the site agree with `evidence/summary.json`.
- `make evidence` to regenerate all the [HOST] statistics from scratch. It's slow.
- `make qnx-lanes` to reproduce the QNX lanes on the x86_64 guest. You'll need your own QNX SDP 8.0 licence, see docs/SETUP_QNX.md.

The judge's guide, {{link.judge_md}}, maps every claim on this page to a file, a line and one command.

I also wrote a codelab, "Drive a robot arm's servo bus from QNX 8.0, no robot needed", which is my entry for the Best Codelab/Tutorial bonus: https://github.com/qnx/codelabs/pull/143. It teaches the Feetech STS servo bus that Lockstep's arm sits on, using a byte-level emulator, so you don't need a robot to follow it.

## Challenges we ran into
- **My first detector lost to a clock.** Ensemble disagreement, the textbook signal, did worse than just asking at a fixed tick. I then found a flaw in my own metric (it counted some asks more than once), pre-registered a corrected first-ask protocol before scoring anything new, and kept the old metric visible.
- **Bit-exact C vs Python.** The help scores have to match to the last bit, or the verdicts change. So no fused multiply-add, no libm, ReLU only, and a parity test on every build.
- **Keeping the ghost fork honest.** A fork only means something if the replay reproduces the real run up to the ask. I added a replay-fidelity check and an AMBIGUOUS verdict instead of forcing a call.
- **Publishing without timing.** The logs and evidence only record logical ticks and event order, and a CI check rejects anything that looks like a time field in the QNX logs.

## Accomplishments that we're proud of
- **Asks the robot starts itself, held by the kernel, graded by a fork, and gated in a release.** RESCUE showed offline that alarms have to be judged counterfactually. Lockstep does that for every ask a deployed policy makes, the ask itself is a kernel-held reply on QNX, and each one turns into a regression card for the next release.
- **A tool that told me the truth.** The loop caught my own detector losing to a clock, my own retraining not beating a data-matched control, and my own pre-registered gate failing its rescue guard. It printed all three.
- {{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}} fault runs and {{summary.qnx_features_shown}}/{{summary.qnx_features_total}} mechanisms shown on QNX 8.0 [QNX], and all of it reproducible with `make demo-host`, `make evidence` and `make verify`.

## What we learned
- Measuring a request for help needs a counterfactual. Model accuracy is the wrong metric. The useful question is "what would have happened if nobody came?", and the answer can be pretty embarrassing for a popular signal.
- QNX message passing turns "wait for a human" into a state you can actually see (`pidin`, the kernel trace) and test, instead of a flag in a loop.
- Keeping [HOST] statistics separate from [QNX] target behaviour made both of them easier to trust.

## Who it's for
Picture a lab automation team that retrains a learned arm every week, with new plates, new reagents and new grasps. Before Monday's release they need to know that last week's incidents are fixed and nothing old broke. They also need an architecture where a hung or dead model can't hold the arm hostage. Lockstep gives them both, on the QNX image they actually ship. In the EU, the Machinery Regulation 2023/1230 applies from 20 January 2027 and lists machinery with machine-learning safety components in Annex I Part A. I designed Lockstep with that kind of assessment in mind, with traceable asks, re-verifiable logs and the model kept outside the safety function. It doesn't make anything compliant on its own.

## What's next
- **Real SO-101 hardware** on a Raspberry Pi 5 running QNX 8.0, using my STS servo-bus driver, sts-resmgr, instead of the emulator, plus an aarch64 lane once the QEMU virt BSP is installed.
- **Vision-language-action policies** as the learned layer, with the same HELP and HOLD contract.
- **A low-budget profile.** At a 10% ask rate, the fork-trained askvalue head scores higher than the shipped hybrid. I shipped the hybrid because the rule pre-registered the {{summary.ask_budget|pct}} budget [HOST]. A low-budget profile that ships askvalue will be pre-registered for v3 before it's scored.
- **Hosted virtual-target CI**, so you can run the regression gate against the exact QNX image you ship, on every model release.

## Business and impact
**The problem.** Teams deploying learned robot policies have no regression discipline for the moments their models ask for help, and they need an architecture that keeps the model outside the safety path.

**Who pays.** Robotics teams shipping learned manipulation, starting with lab automation, then logistics and light industrial. Also Tier-1s building physical AI platforms on QNX.

**The product.** An open-core scoring library (verdicts, scenario cards, the gate), plus a paid hosted service that runs the regression gate against QNX virtual targets on every model release, and enterprise evidence packs. Details and estimates are in {{link.business_md}}.

**Why it's good for QNX.** It gives ML teams a reason to put QNX in their CI from day one, before they even have hardware, which fits QNX's virtual targets and Physical AI direction.
