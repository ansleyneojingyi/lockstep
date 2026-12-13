# Lockstep — Ask. Fork. Test.
**When a robot's AI asks for help, we check whether it needed to, and turn that moment into a test the next model must pass, on the QNX image you ship.**

| | |
|---|---|
| **Problem** | Learned robot policies ask humans for help when unsure. Nobody grades those asks in deployment, and the incidents behind them don't become tests. The model usually runs right next to the motors. |
| **Solution** | A QNX 8 real-time core that *holds* the model (kernel held reply) when it asks, lets only an authorised console take over, and HOLDs the arm if the model dies or misbehaves; a ghost fork that replays each ask without help and labels it JUSTIFIED / UNNECESSARY / TOO LATE; and a regression gate that turns those asks into held-out tests for the next release. |
| **What the forks found [HOST]** | Textbook ensemble-disagreement asking: {{summary.firstask_net_rescue_per_ask_ensemble}} rescues per ask vs {{summary.firstask_net_rescue_per_ask_clock}} for a fixed clock [HOST]. Fork-trained askvalue head at a 10% ask rate: {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} vs random {{summary.firstask_lowbudget_net_rescue_per_ask_random}} (CI {{summary.firstask_lowbudget_askvalue_minus_random_ci95}}) [HOST]. Shipped (pre-registered deadline OR risk head): {{summary.firstask_net_rescue_per_ask_deadline_or_risk}}, ties the clock, beats random [HOST]. |
| **Honest gate [HOST]** | v2 fixed {{summary.heldout_fixed}}/{{summary.heldout_cards}} held-out incidents, regressed {{summary.heldout_regressed}}; a data-matched control also fixed {{summary.control_heldout_fixed}} but broke card {{summary.control_regressed_heldout_seed}} (gate {{summary.control_gate}}); known-bad model {{summary.known_bad_gate}}; 200 fresh cards: McNemar p = {{summary.mcnemar_p\|2}}, no detectable change [HOST]. |
| **On QNX 8.0 [QNX]** | {{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}} fault-injection runs → expected HOLD reason; {{summary.qnx_features_shown}}/{{summary.qnx_features_total}} QNX mechanisms shown in target logs; calibrated, unforced HELP held by the kernel; outputs identical to the host build on every recorded tick ({{summary.qnx_host_io_agreement}} in the committed run) [QNX]. |
| **Why QNX** | Held replies, resource managers, custom secpol permission, process-death notification, boot-to-HOLD: the "ask for help" contract enforced by the OS, not by the model. A hung or dead model cannot hold the arm hostage. |
| **Who pays** | First: lab-automation teams retraining a learned arm weekly. Then logistics and light-industrial manipulation; Tier-1s building physical-AI platforms on QNX. |
| **Model** | Open-core library · hosted regression gate on QNX virtual targets (~$1.5k/mo + scenario-hours, estimate) · per-robot runtime · evidence packs. |
| **Why now** | Evaluation is the bottleneck of robot learning; EU Machinery Regulation 2023/1230 applies from 20 Jan 2027 and lists ML safety components in Annex I Part A (designed with that in mind; we provide evidence, not conformity). |
| **For QNX** | A reason for ML teams to put QNX in CI on day one, and a reference pattern for physical AI that keeps the model outside the safety path. |
| **Status** | Working prototype, simulated SO-101 arm, QNX 8.0 (x86_64 guest in QEMU); reproducible with `make demo-host` / `make verify`. Not certified; no QNX timing published. |
| **Also from us** | sts-resmgr: an open-source Feetech STS servo-bus driver for QNX 8 + codelab "Drive a robot arm's servo bus from QNX 8.0, no robot needed". |

Repo: {{link.repo}} · Video: {{link.video}} · Judge's guide: {{link.judge_md}}
