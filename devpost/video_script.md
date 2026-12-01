# Lockstep demo video — script, shot list and recording checklist (target 2:50)

Rules this script obeys (Official Rules §4 + QNX Everywhere licence §4.6(i), forum answers 2026-11):
- **< 3:00** (judges need not watch past 3:00). Target 2:50; hard stop 2:55.
- **Shows the project running on the device it was built for:** QNX 8.0 in QEMU, filmed live with `bash qnx/show.sh`
  (the secure x86_64 image; the terminal *is* the QNX console). Every QNX shot carries the top-left label
  **[QNX 8.0 · QEMU x86_64]** and shot 2 shows `uname -a` once. All our QNX evidence is from the x86_64 guest under
  QEMU TCG; aarch64 only cross-builds, so never caption it aarch64.
- **No QNX timing or performance figures**: no `pidin times`, no time columns in `pidin`, no tracelogger or
  traceprinter output, no ms/µs, no latency, no "faster than Linux". Lead times only as "N ticks @ 20 Hz simulated".
  Our own pass/fail counts are fine. The `uname -a` build stamp is a date, not a measurement.
- **Every number on screen is a [HOST] or [QNX] label + a value from evidence/summary.json**, written here as
  `{{summary.<key>}}` tokens. Record from `devpost/rendered/video_script.md` (`make devpost`), never from this template;
  do not round differently from the Devpost text.
- **"SIMULATION" stays on screen** in every shot (bottom-right badge): the robot is simulated, also in the QNX shots.
- **No music. No third-party logos** (no Hugging Face, Feetech, MuJoCo, NVIDIA or YouTube logos). Names may
  be spoken where needed. The SO-101 model comes from MuJoCo Menagerie (Apache-2.0), credited in the end card.
- **Never say:** safe, certified, compliant, tamper-proof, guaranteed, "physically cannot", "beats the clock".
  Say "held", "denied by our policy (EPERM)", "kept outside the safety path", "ties the clock".
- **Pace ≤ 150 words/min** in every shot (the "words" column counts a spoken number as its spoken words). Each VO
  line fits its shot length with room for a pause.
- **Step-by-step filming instructions:** `devpost/RECORDING.md` (window layout, which terminal for which shot, exact
  commands, what appears, retakes). The QNX commands below are the ones on the `bash qnx/show.sh sheet` cue sheet,
  rehearsed end to end on the secure image.

## Shot list

Terminals: **T1** = QNX console (`bash qnx/show.sh`), **T2** = host terminal in the repo folder. Browser = the
site (`make site`, then `cd web && npm run preview`, or the live site {{link.site}}).

| # | Time | Source | Picture (exactly what to film) | Voice-over | words | Caption / on-screen label |
|---|---|---|---|---|---|---|
| 1 | 0:00–0:10 | clip | `build/render/heldout-620021-ask0/split.mp4` (from `make render`): the arm reaches, then pauses at the ask; amber "HELP?" title added in the editor over the gripper. | "This robot just asked for help. Was it right to ask?" | 11 | Title: **Lockstep — Ask. Fork. Test.** · badge SIMULATION |
| 2 | 0:10–0:25 | T1 | QNX console: `uname -a`, `echo /dev/lockstep/*` (the five rt_core paths), `pidin -F '%a %_ %n' \| grep -e rt_core -e policy` (security types rtcore_t and policy_t). The architecture runs as a caption line, no diagram needed. | "The robot's model runs on QNX 8, but it never touches the arm. It talks to rt-core, a QNX resource manager that owns the servo bus. The arm only ever sees serial bytes." | 33 | Label **[QNX 8.0 · QEMU x86_64]** · caption "policy (ML, policy_t) → rt_core (resource manager) → /dev/ser2 serial bytes → simulated SO-101" |
| 3 | 0:25–0:52 | T1 + T2, then Browser | One continuous QNX take (cut the waits): `as_console take`, start the policy as `policy_t` (ready line shows `"detector":"help_head"`); T2 `.venv/bin/python -m qnx.cue card {{summary.qnx_help_seed}}`; `as_console release`; the policy prints `{"event":"help",…,"trigger":"head"}` by itself; `core_status` → `"mode":"HELP"`; the `pidin` line → `proc/boot/policy REPLY <rt_core pid>` (**hold this frame at least 2 s**, it is the key frame); `as_console take`, `as_console cmd …`, `as_console resolve corrected` → `{"event":"resolved",…}`, `"mode":"POLICY"`. Last 4 s: browser `#/operator`, the HELP inbox card "Help requested · Held" for the same card; click **Next step** twice (TAKE, RESOLVE). | "When its help detector fires, the model sends a HELP message, and rt-core simply doesn't reply. The model is held by the kernel, the arm holds still, and only the console with the takeover permission can step in. The operator sees it as a held request in an inbox." | 50 | Captions: "HELP = held reply: the policy is REPLY-blocked on rt_core" · "[QNX] calibrated detector, card {{summary.qnx_help_seed}}, nothing forced" · "console: take → cmd → resolve" · "operator inbox: replay of the recorded request" |
| 4 | 0:52–1:12 | Browser | Incident Scrubber, `#/incident/heldout-620021-ask0`: drag the playhead from the ask to the end; the ghost arm (ice blue, nobody answered) splits from the real arm, the cube misses, the verdict lane reveals **Justified**. Then the **Unnecessary** incident in the playground's left list (`#/incident/heldout-620028-ask1`): drag to the end, the ghost also succeeds. | "Then Lockstep forks the moment. In the ghost branch, nobody comes. Here the robot fails alone, so the ask was justified. Here it would have been fine, so the ask was unnecessary, and we say so." | 37 | Verdict chips JUSTIFIED / UNNECESSARY · label **[HOST]** · "ghost = nobody answered" |
| 5 | 1:12–1:35 | Browser | `#/detectors`: the low ask-rate chart (askvalue vs random with CI whiskers), then scroll to **Recoverability gate (pre-registered, second evaluation)**: hold on the verdict line "… FAILS the 15% rescue guard: not a win". | "Trained on those fork labels, our asker rescues {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} failures per ask at a ten percent ask rate, our secondary budget; random asking, {{summary.firstask_lowbudget_net_rescue_per_ask_random}}. A gate we pre-registered to beat a fixed clock wins per ask, but loses too many rescues. By our own rule, not a win." | 53 | Label **[HOST]** · "secondary budget (≤ 10% of episodes asked): askvalue {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} vs random {{summary.firstask_lowbudget_net_rescue_per_ask_random}}, CI {{summary.firstask_lowbudget_askvalue_minus_random_ci95}}" · "recoverability gate: per-ask difference CI {{recgate.rg_diff_net_ci95}}, rescue guard failed: not a win" |
| 6 | 1:35–1:52 | Browser | `#/gate`: the board header with the gate legend, v1 vs v2 columns (green fixed, red regressed), the control column and sentence, the "known-bad model: FAIL" row. | "Every justified ask becomes a test. Version 2 fixed {{summary.heldout_fixed}} held-out incidents and regressed {{summary.heldout_regressed}} by our pre-registered rule, but a control model fixed {{summary.control_heldout_fixed}} too. The gate doesn't flatter us." | 35 | Label **[HOST]** · "v2 {{summary.heldout_fixed}}/{{summary.heldout_cards}} fixed, {{summary.heldout_regressed}} regressed · control {{summary.control_heldout_fixed}}/{{summary.heldout_cards}} · known-bad {{summary.known_bad_gate}}" |
| 7 | 1:52–2:30 | T1 + Browser | QNX montage, 4 cuts: (a) `slay -s KILL policy; sleep 1; core_status` → `"mode":"HOLD"`, `"reason":"POLICY_DEATH"`; (b) `as_policy /proc/boot/ls_probe open /dev/ser2`, `… open /dev/lockstep/takeover`, `… socket` → `"errno":"EPERM"` three times; (c) browser `#/qnx`, the table **Same hostile actions, open image vs secure image**: pan from the open-image columns (allowed) to the secure-image columns (denied), ending on the `fork_process` row; (d) `#/qnx`, the fault-matrix grid. | "And because it's QNX, the core holds when the model misbehaves. Kill the policy: the arm holds. Reach for the arm, a socket or the takeover: our security policy denies it. Without our policy, the same process gets through. One gap we show: a process rt-core didn't spawn can still fork. On QNX, {{summary.qnx_fault_matrix_pass}} of {{summary.qnx_fault_matrix_total}} fault runs ended in the expected hold." | 70 | Label **[QNX 8.0 · QEMU x86_64]** on every cut · captions "death → HOLD", "EPERM (our secpol policy)", "[QNX] deployed uid, {{qnx.qnx_open_vs_secure_actions}} hostile actions: open image denied {{qnx.qnx_open_vs_secure_denied_open_uid1100}}, secure image {{qnx.qnx_open_vs_secure_denied_secure_uid1100}}", "[QNX] {{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}} fault runs" |
| 8 | 2:30–2:45 | T2 + slide | Mac terminal: the last lines of `make docker-demo` (the container's summary: demo, tests, verify, licence guard), then one slide: "Counterfactual alarm evaluation: RESCUE (2026) · EU Machinery Regulation 2023/1230 applies from 20 Jan 2027". | "Everything you've seen reruns with one Docker command and re-verifies against the evidence. For a lab that retrains its robot every week, that's the release gate." | 27 | Label **[HOST]** · small citation text |
| 9 | 2:45–2:50 | slide | End card: logo-free wordmark, repo URL, "Every help request becomes a test." | "Every help request becomes a test." | 6 | Repo URL · "SO-101 model: MuJoCo Menagerie (Apache-2.0) · simulated robot" |

Word budget at 150 words/min: shot 2 (15 s) 37, shot 3 (27 s) 67, shot 4 (20 s) 50, shot 5 (23 s) 57, shot 6
(17 s) 42, shot 7 (38 s) 95, shot 8 (15 s) 37. Each VO above is under its budget, counting every spoken number
digit by digit ("zero point six nine" = four words). Shot 3, the live held reply on QNX, is the longest single
take on purpose: it is the centrepiece. Total 2:50 (hard stop 2:55).

### Full VO text (for recording in one take per shot)
1. This robot just asked for help. Was it right to ask?
2. The robot's model runs on QNX 8, but it never touches the arm. It talks to rt-core, a QNX resource manager that owns the servo bus. The arm only ever sees serial bytes.
3. When its help detector fires, the model sends a HELP message, and rt-core simply doesn't reply. The model is held by the kernel, the arm holds still, and only the console with the takeover permission can step in. The operator sees it as a held request in an inbox.
4. Then Lockstep forks the moment. In the ghost branch, nobody comes. Here the robot fails alone, so the ask was justified. Here it would have been fine, so the ask was unnecessary, and we say so.
5. Trained on those fork labels, our asker rescues {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} failures per ask at a ten percent ask rate, our secondary budget; random asking, {{summary.firstask_lowbudget_net_rescue_per_ask_random}}. A gate we pre-registered to beat a fixed clock wins per ask, but loses too many rescues. By our own rule, not a win. [HOST]
6. Every justified ask becomes a test. Version 2 fixed {{summary.heldout_fixed}} held-out incidents and regressed {{summary.heldout_regressed}} by our pre-registered rule, but a control model fixed {{summary.control_heldout_fixed}} too. The gate doesn't flatter us. [HOST]
7. And because it's QNX, the core holds when the model misbehaves. Kill the policy: the arm holds. Reach for the arm, a socket or the takeover: our security policy denies it. Without our policy, the same process gets through. One gap we show: a process rt-core didn't spawn can still fork. On QNX, {{summary.qnx_fault_matrix_pass}} of {{summary.qnx_fault_matrix_total}} fault runs ended in the expected hold. [QNX]
8. Everything you've seen reruns with one Docker command and re-verifies against the evidence. For a lab that retrains its robot every week, that's the release gate.
9. Every help request becomes a test.

The bracketed labels at the end of VO lines are for the caption track, not spoken. If a summary key is missing on recording day, `make devpost` fails: cut that sentence; do not say an estimate.

### Fallbacks
- If the live HELP in shot 3 cannot be filmed (QEMU will not boot, or no ask on the card), use the site's QNX page event-order lane (`#/qnx`, from the committed QNX kernel trace, labelled [QNX]) and say so in the caption ("recorded run"). Never film the host-shim as if it were QNX.
- If a cut of shot 7 cannot be filmed live, show the committed transcript in a text viewer, labelled **[QNX] recorded run**: `evidence/qnx/x86_64-tcg-secure/lane.json` (cuts a, b).

## Recording checklist (for the user)

The full step-by-step guide (OBS/QuickTime settings, window layout, terminal per shot, retakes, assembly, upload)
is `devpost/RECORDING.md`. The short version:

- [ ] `make evidence && make verify && make devpost`; read numbers only from `devpost/rendered/video_script.md`.
- [ ] `make render` (shot 1 clip), `make site` and `cd web && npm run preview` (shots 3 end, 4–7).
- [ ] Run `make docker-demo` once before recording so shot 8 only needs the final lines (Docker Desktop running).
- [ ] T1: `bash qnx/show.sh` (start recording before pressing Enter if you film the boot). T2: `bash qnx/show.sh sheet`, then `bash qnx/show.sh prep` once QNX shows `Startup complete`.
- [ ] Film shots 2 → 3 → 7a → 7b in T1 in that order (one QNX session); 7c and 7d are browser cuts.
- [ ] Frame check: no `pidin times`, no time columns, no wall-clock in shot, no personal paths or usernames, the [QNX]/[HOST] label and the SIMULATION badge present.
- [ ] Record the VO per shot, normalise to −16 LUFS, assemble, check the length is under 2:55, upload as Public, test logged out.
- [ ] Afterwards: `bash qnx/show.sh stop`.
