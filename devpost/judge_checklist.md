# Judge checklist — every rule and criterion → where Lockstep satisfies it

Status: DONE done · PENDING depends on another owner (named) · TODO not done. Re-check on Dec 13 before submitting.
"JUDGE.md §X" = a section of the generated docs/JUDGE.md (QNX features are rows F01–F15 of its "QNX feature table"). Update this table as items go green. Numbers: none here; they live in evidence/summary.json and the rendered texts in devpost/rendered/.

## A. Eligibility and submission requirements (pass/fail)
| # | Rule (Official Rules §) | Where we satisfy it | Owner | Status |
|---|---|---|---|---|
| A1 | Project runs on / targets QNX 8.0 (§4 What to Create) | rt-core + policy built with SDP 8.0 and run on the QNX 8.0 x86_64 guest in QEMU (TCG); aarch64 cross-build only (no QEMU-virt BSP) | SYS | DONE (x86_64) |
| A2 | Repo "genuinely builds for or runs on QNX 8.0, not merely named in README" (§4 Submission Req.) | `qnx/` buildfile, secpol, `make qnx-lanes`, scrubbed target logs in `evidence/qnx/` (secure lane, fault matrix, trace order, io agreement) | SYS/DEVOPS | DONE |
| A3 | Public GitHub repo with all source, assets, instructions (§4) | lockstep repo | user (publish) | TODO |
| A4 | OSI licence file visible in the About section (§4) | `LICENSE` Apache-2.0 at root; GitHub detects it | DEVOPS | TODO |
| A5 | Build/run instructions naming QNX version, target, toolchain (§4) | README "QNX target lane" + docs/SETUP_QNX.md + docs/QNX_BUILD.md: SDP 8.0, QEMU x86_64 (TCG), qcc; aarch64 cross-build only | DEVOPS | DONE |
| A6 | Text description of features (§4) | devpost/rendered/devpost_main.md (`make devpost`) | BD | DONE |
| A7 | Video < 3 min, public on YouTube, shows project on its device, no 3rd-party trademarks/music (§4) | video_script.md (2:50, QNX shots labelled, no music, no logos) | user + FRONT | TODO |
| A8 | One category selected (§4) | Robotics & Medical | user | TODO |
| A9 | Evidence of QNX use: identify files/functions/output (§4) | devpost_main.md "QNX technology" table → feature IDs in JUDGE.md "QNX feature table" + `evidence/qnx/x86_64-tcg-secure/lane.json` keys | BD/DEVOPS | DONE |
| A10 | New work in Nov 2 – Dec 15 2026 (§4 New & Existing) | git history starts in November 2026 | DEVOPS | DONE |
| A11 | Original work; OSS components used under their licences (§4 IP) | NOTICE for MuJoCo Menagerie SO-101 (Apache-2.0), Python deps | DEVOPS | PENDING |
| A12 | No QNX SDP files in repo; licence §4.6(i): no QNX performance/functional evaluations or comparisons; own-software counts OK (forum answers) | licence-guard CI; no timing fields; [HOST]/[QNX] labels | DEVOPS | PENDING |
| A13 | English (§4) | all materials English | BD | DONE |
| A14 | Free access for judges until judging ends (§4 Testing) | public repo, `make demo-host` runs without QNX | DEVOPS | PENDING |
| A15 | Second entry substantially different (§4 Multiple) | internal track plan (not in the public repo): different category, repo, purpose, video | BD | DONE (plan) |
| A16 | Codelab bonus: URL in the codelab field, authored in period, teaches a QNX 8.0 task (§6) | sts-resmgr entry only: qnx/codelabs PR URL | user (PR) | TODO |
| A17 | Stage One: fits theme and applies the SDK (§6) | QNX 8.0 resmgr/secpol/IFS + robotics theme | all | PENDING |

## B. Stage Two criteria (equal weight; tie-break order = this order)
| Criterion (verbatim key phrase) | What judges look for | Where Lockstep shows it | Status |
|---|---|---|---|
| **Technological Implementation** — "how effectively does it use QNX 8.0? … non-trivial implementation that genuinely builds for or runs on QNX" | Real QNX code, not a Linux app | Held-reply HELP (`_RESMGR_NOREPLY`), takeover node, death→HOLD, spawn SETTYPEID, secpol custom class; fault matrix on target (`qnx_fault_matrix_*`); host↔QNX identical outputs (`qnx_host_io_agreement`); C/Python parity; ASan/UBSan CI. Video shots 2, 3, 7. JUDGE.md QNX feature table F01–F15 | DONE |
| **Design** — "complete, coherent product experience not just a technical proof of concept" | One story from end to end | Ask → Fork → Test loop; site with ghost replays, CI board and QNX page (fault matrix + event-order lane); `make demo-host` one-command run; one number source, checked by `make verify`. Video shots 4–6. | DONE |
| **Potential Impact** — "credible, specific case … market QNX serves … why a real-time foundation like QNX is the right choice" | Named buyer, real problem, why RTOS | Concrete user: a lab-automation team retraining a learned arm weekly; devpost_main "Why real-time, why QNX" (held replies, death detection, secpol confinement, boot-to-HOLD); EU 2023/1230 Annex I Part A context (designed with it in mind, no conformity claim); business.md | DONE |
| **Innovation & AI Creativity** — "creative, non-obvious use of QNX … genuine understanding of the problem space" | Something new; not "LLM + guard" | Narrow claim: RESCUE (arXiv 2610.13516) did counterfactual alarm evaluation offline; ours = robot-initiated, kernel-held help requests on QNX + live fork verdicts wired into an incident→regression release gate. Discovery story: ensemble asking lost to a clock; fork-trained asking beats random at a 10% ask rate; shipped hybrid ties the clock | DONE |

## C. Bonus: Best use of QNX-specific Technologies (§6)
| Named capability | Lockstep feature | Evidence anchor | Status |
|---|---|---|---|
| native message passing | HELP held reply; MsgSend semantics for cmd/takeover | JUDGE.md F02, F12 · `evidence/qnx/trace_order_*.json` | DONE |
| resource managers | rt-core `/dev/lockstep/*` | JUDGE.md F13, F03 | DONE |
| microkernel architecture | policy death is just a process exit; core keeps HOLD; epoch bump | JUDGE.md F04, F05 · lane.json `death_paths` | DONE |
| startup and boot customization | INSTANT-ON buildfile, HOLD before networking | JUDGE.md F01 · lane.json `boot_order` | DONE |
| real-time services | private channel, pulse pool, priority band, sporadic scheduling of policy | JUDGE.md F10 | DONE |
| security policies | custom class `lockstep{takeover}`, custom ability, policy_t EPERM ×3 | JUDGE.md F06, F07, F11 · lane.json `secpol_negative` | DONE |

## D. What past QNX judges rewarded (docs/research/BD.md) → our response
| Praised in past QNX-judged hackathons | Our response |
|---|---|
| "Felt complete end-to-end" (QNXtainer, cuHacking 6) | One loop, one command, one site |
| Architecture documentation | docs/CONTRACTS.md (interfaces, modes, ownership) + docs/QNX_BUILD.md §0 + JUDGE.md |
| Commercialisation strategy (Plantr) | business.md, pitch_onepager.md |
| Solving problems with no sample code | byte-level STS emulator + driver, no hardware |
| Technical resilience / pivoting | "Challenges" section is honest about what we changed |

## E. Final pre-submit gate (Dec 14)
- [ ] `make verify` green on a fresh clone; replace `{{link.commit}}` in the Devpost text ("Try it out", twice) with the hash of the public repo's single commit (`git rev-parse --short HEAD` in a fresh clone; the tag `submission-rc6` names the working-repo commit it was taken from). After pushing `public:main`, also create the tag `submission-rc6` on that public commit (GitHub → Releases → new tag), so the tag named in the text exists in the public repo.
- [ ] `make devpost` run on that commit; paste from `devpost/rendered/`; `make verify` (check "docs") confirms the rendered texts match evidence/summary.json.
- [ ] Every figure carries [HOST] or [QNX]; no ms/µs/latency/jitter anywhere (`grep -nE "ms|µs|latency|jitter"`).
- [ ] No "safe / certified / compliant / tamper-proof" claims (tests/py/test_bd_codelab.py checks the devpost texts).
- [ ] Video public, < 3:00, plays logged out.
- [ ] LICENSE visible in GitHub About; repo public.
- [ ] Category = Robotics & Medical; codelab field empty for Lockstep.
- [ ] sts-resmgr entry: Low-level Software; paste `devpost/rendered/sts_resmgr_devpost.md`; fill `https://github.com/ansleyneojingyi/sts-resmgr` and `https://github.com/qnx/codelabs/pull/143`; push `build/sts-resmgr-repo` (from `bash tools/make_sts_repo.sh`) to a new public repo; film `devpost/rendered/sts_resmgr_video.md` (90 s).
