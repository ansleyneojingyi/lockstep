# Lockstep demo video — script, shot list and recording checklist (target 2:50, in my own words)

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
- **Everything on screen is live.** Film from `make live` (one URL: http://127.0.0.1:8765) in recording mode
  (`?kiosk=1`, which hides the header, sidebars and the "Built with" name row). The QNX shots can be filmed either in
  the site's Live run → "QNX 8.0 target" tab (the guest console streams beside the arm) or in a terminal with
  `bash qnx/show.sh`; both run the same secure image.
- **Step-by-step filming instructions:** `devpost/RECORDING.md` (window layout, which terminal for which shot, exact
  commands, what appears, retakes). The QNX commands below are the ones on the `bash qnx/show.sh sheet` cue sheet,
  rehearsed end to end on the secure image.

## Shot list

Browser = `make live`, then the URL given per shot (all with `?kiosk=1`). T1 = QNX console (`bash qnx/show.sh`), only
if you film the QNX shots in a terminal instead of the site's QNX tab.

| # | Time | Source | Picture (exactly what to film) | Voice-over | words | Caption / on-screen label |
|---|---|---|---|---|---|---|
| 1 | 0:00–0:12 | Browser | `http://127.0.0.1:8765/?kiosk=1#/?seed=620021`: the landing page runs seed 620021 live; the arm reaches, the terminal prints HELP, the arm is held (amber). | "So this robot just asked for help. Okay, but was it actually right to ask? That's what Lockstep answers." | 19 | Title **Lockstep — Ask. Fork. Test.** · badge SIMULATION · "computed live" |
| 2 | 0:12–0:27 | Browser QNX tab (or T1) | `?kiosk=1#/live` → "QNX 8.0 target" → Boot QNX: the console shows `Startup complete` and the uname line. (T1: `uname -a`, `echo /dev/lockstep/*`, `pidin` with the security types.) | "The AI runs on QNX 8, but it never touches the arm directly. Everything goes through rt-core, a QNX resource manager that owns the servo bus. So the AI only ever sends messages, never motor commands." | 36 | Label **[QNX 8.0 · QEMU x86_64]** · "policy (policy_t) → rt_core (resource manager) → servo bus → simulated SO-101" |
| 3 | 0:27–0:58 | Browser QNX tab (or T1) | Click **A HELP held by the kernel** (card {{summary.qnx_help_seed}}): the arm moves; the event list shows the help request (head trigger); `core_status` → `"mode":"HELP"`; the `pidin` line `proc/boot/policy REPLY <rt_core pid>` (**hold this frame at least 2 s**); takeover, `as_console cmd …`, resolve → `"mode":"POLICY"`. | "Now watch this. The AI's help detector fires on its own, nothing forced. It sends a HELP message, and rt-core just doesn't answer. So the kernel literally holds the AI in place and the arm stops. Only the operator console, with the takeover permission, can step in, steer the arm, and then hand control back." | 55 | Captions "HELP = held reply: the policy is REPLY-blocked on rt_core" · "[QNX] calibrated detector, card {{summary.qnx_help_seed}}, nothing forced" · "console: take → steer → resolve" |
| 4 | 0:58–1:16 | Browser | `?kiosk=1#/incident/heldout-620021-ask0`: drag the playhead from the ask to the end; the ghost arm (ice blue) splits off and the verdict lane shows **Justified**. Then `#/incident/heldout-620028-ask1`: drag to the end, the ghost succeeds, **Unnecessary**. | "Then Lockstep forks that moment. In the ghost branch, nobody comes to help. Here the robot fails on its own, so asking was justified. Here it would've been totally fine, so the ask was unnecessary, and we call that out too." | 41 | Verdict chips JUSTIFIED / UNNECESSARY · label **[HOST]** · "ghost = nobody answered" |
| 5 | 1:16–1:36 | Browser | `?kiosk=1#/detectors`: the low ask-rate chart (askvalue vs random, with whiskers), then `#/detectors/recgate`: hold on the line "… FAILS the 15% rescue guard: not a win". | "Because every ask gets graded, we can train on those grades. Our asker rescues {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} failures per ask at a ten percent ask rate, and random asking gets {{summary.firstask_lowbudget_net_rescue_per_ask_random}}. We also pre-registered a gate to do better than a fixed timer. It failed our own rule, so we report it as not a win." | 56 | Label **[HOST]** · "askvalue {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} vs random {{summary.firstask_lowbudget_net_rescue_per_ask_random}}, CI {{summary.firstask_lowbudget_askvalue_minus_random_ci95}}" · "recoverability gate: rescue guard failed, not a win" |
| 6 | 1:36–1:54 | Browser | `?kiosk=1#/gate`: the card matrix (v1 vs v2), then scroll to **Scenario coverage** (kinds, pairs, the outlined thin pairs). | "And every justified ask becomes a test the next model has to pass. Version two fixed {{summary.heldout_fixed}} held-out incidents and broke {{summary.heldout_regressed}}. But a control model fixed {{summary.control_heldout_fixed}} too, and the coverage view shows exactly what's still not fixed. So the gate doesn't just flatter us." | 49 | Label **[HOST]** · "v2 {{summary.heldout_fixed}}/{{summary.heldout_cards}} fixed, {{summary.heldout_regressed}} regressed · control {{summary.control_heldout_fixed}}/{{summary.heldout_cards}} · known-bad {{summary.known_bad_gate}}" |
| 7 | 1:54–2:24 | Browser QNX tab (or T1) + Browser | QNX montage: (a) **Kill the policy; the core holds** → `"mode":"HOLD"`, `"reason":"POLICY_DEATH"`; (b) **The security policy says no** → `"errno":"EPERM"` three times, root shell allowed; (c) `#/qnx/secure`: pan from open-image columns (allowed) to secure-image columns (denied); (d) `#/qnx/faults`: the fault-matrix grid. | "And this is why it's built on QNX. Kill the AI process, and the arm holds. Try to reach the servo bus, a socket, or the takeover, and our security policy says no. The same attacks on an open image mostly get through. On QNX, {{summary.qnx_fault_matrix_pass}} of {{summary.qnx_fault_matrix_total}} fault runs ended in the expected hold." | 55 | Label **[QNX 8.0 · QEMU x86_64]** on every cut · "death → HOLD" · "EPERM (our security policy)" · "[QNX] {{qnx.qnx_open_vs_secure_actions}} hostile actions: open image denied {{qnx.qnx_open_vs_secure_denied_open_uid1100}}, secure image {{qnx.qnx_open_vs_secure_denied_secure_uid1100}}" · "[QNX] {{summary.qnx_fault_matrix_pass}}/{{summary.qnx_fault_matrix_total}} fault runs" |
| 8 | 2:24–2:42 | Browser | `?kiosk=1#/live` → Host simulation: click seed **620021**, Max speed, **Run live**: the arm moves, the forks fill in, the verdict appears, then the panel "Bit-identical to the committed evidence". | "And none of this is pre-recorded. I hit run, and it computes the whole episode, the forks and the verdict live, then checks it's bit-for-bit identical to the evidence we committed." | 34 | Label **[HOST]** · "computed live · bit-identical to evidence/incidents/heldout-620021-ask0" |
| 9 | 2:42–2:50 | slide | End card: wordmark, repo URL, "Every help request becomes a test." | "So that's Lockstep. Every time the robot asks for help, it becomes a test." | 14 | Repo URL · "SO-101 model: MuJoCo Menagerie (Apache-2.0) · simulated robot" |

Word budget at 150 words/min: shot 1 (12 s) 30, shot 2 (15 s) 37, shot 3 (31 s) 77, shot 4 (18 s) 45, shot 5 (20 s)
50, shot 6 (18 s) 45, shot 7 (30 s) 75, shot 8 (18 s) 45, shot 9 (8 s) 20. Shots 5 and 6 sit near their budget once
the spoken numbers are counted, so read them at a steady pace or trim the last sentence. Total 2:50 (hard stop 2:55).

### Full VO text (for recording in one take per shot)
1. So this robot just asked for help. Okay, but was it actually right to ask? That's what Lockstep answers.
2. The AI runs on QNX 8, but it never touches the arm directly. Everything goes through rt-core, a QNX resource manager that owns the servo bus. So the AI only ever sends messages, never motor commands.
3. Now watch this. The AI's help detector fires on its own, nothing forced. It sends a HELP message, and rt-core just doesn't answer. So the kernel literally holds the AI in place and the arm stops. Only the operator console, with the takeover permission, can step in, steer the arm, and then hand control back. [QNX]
4. Then Lockstep forks that moment. In the ghost branch, nobody comes to help. Here the robot fails on its own, so asking was justified. Here it would've been totally fine, so the ask was unnecessary, and we call that out too.
5. Because every ask gets graded, we can train on those grades. Our asker rescues {{summary.firstask_lowbudget_net_rescue_per_ask_askvalue}} failures per ask at a ten percent ask rate, and random asking gets {{summary.firstask_lowbudget_net_rescue_per_ask_random}}. We also pre-registered a gate to do better than a fixed timer. It failed our own rule, so we report it as not a win. [HOST]
6. And every justified ask becomes a test the next model has to pass. Version two fixed {{summary.heldout_fixed}} held-out incidents and broke {{summary.heldout_regressed}}. But a control model fixed {{summary.control_heldout_fixed}} too, and the coverage view shows exactly what's still not fixed. So the gate doesn't just flatter us. [HOST]
7. And this is why it's built on QNX. Kill the AI process, and the arm holds. Try to reach the servo bus, a socket, or the takeover, and our security policy says no. The same attacks on an open image mostly get through. On QNX, {{summary.qnx_fault_matrix_pass}} of {{summary.qnx_fault_matrix_total}} fault runs ended in the expected hold. [QNX]
8. And none of this is pre-recorded. I hit run, and it computes the whole episode, the forks and the verdict live, then checks it's bit-for-bit identical to the evidence we committed.
9. So that's Lockstep. Every time the robot asks for help, it becomes a test.

The bracketed labels at the end of VO lines are for the caption track, not spoken. If a summary key is missing on recording day, `make devpost` fails: cut that sentence; do not say an estimate.

### Fallbacks
- If QNX will not boot for shots 2, 3 or 7, use the site's QNX pages (`#/qnx`, `#/operator`: the committed kernel trace and the recorded held HELP, labelled [QNX]) and caption them "recorded run". Never film the host build as if it were QNX.
- If the live re-run in shot 8 is slow, use Max speed and cut the wait; the result panel must stay on screen for at least 2 s.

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
