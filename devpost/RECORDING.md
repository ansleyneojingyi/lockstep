# Recording the Lockstep demo video, step by step

This is the filming guide for `devpost/rendered/video_script.md` (read the numbers and voice-over from that rendered
file, never from the template). It assumes macOS. Total time: about 30 min preparation, 20 min QNX filming, 15 min
browser filming, 20 min voice-over, 30 min assembly.

Every QNX command below was rehearsed end to end on the secure x86_64 image with `qnx/show.sh` and `qnx/cue.py`.
What you will see on screen is quoted from those rehearsals.

## 0. The two rules that matter most

1. **No timing on screen.** Never type `pidin times`, `pidin -f …` with time fields, `tracelogger` or `traceprinter`.
   Only the commands in this guide. Hide the macOS menu-bar clock (step 1.3).
2. **Labels on every frame.** QNX shots: **[QNX 8.0 · QEMU x86_64]** top-left. Host terminal and site shots:
   **[HOST]**. Every shot: the **SIMULATION** badge bottom-right (the robot is simulated, also in the QNX shots).

## 1. Preparation (once)

### 1.1 Freeze the evidence and render the texts

In a Mac terminal, in the repo folder:

```bash
make evidence && make verify        # ends with "... PASS / 0 FAIL"; note the git commit
make devpost                        # writes devpost/rendered/video_script.md
make render                         # clips for shots 1 and 4 -> build/render/<incident>/split.mp4
make site                           # the site for shots 4-7 -> web/dist
```

Open `devpost/rendered/video_script.md` in a viewer: it is your script.

### 1.2 Check the QNX image

The secure x86_64 image must exist (`build/qnx-image-x86_64/output/ifs.bin`). `bash qnx/show.sh` refuses to start
if it is missing or not the secure build, and prints the command to build it
(`QNX_ARCH=x86_64 LS_SECPOL=secure bash qnx/mkimage.sh`, about 10 min with Docker Desktop running).

### 1.3 macOS

- Do Not Disturb on (Control Centre → Focus). Quit Mail, Messages, Slack and anything that pops up.
- Hide the menu-bar clock: System Settings → Control Centre → Clock Options → set "Show date" to Never and pick the
  analogue clock, or simply crop the menu bar out of every recording (the OBS crop below does that).
- Hide desktop icons: `defaults write com.apple.finder CreateDesktop false; killall Finder`
  (undo afterwards with `true` instead of `false`).

### 1.4 Terminal windows

Use Terminal.app (or iTerm2). Make **two windows** side by side, or one window filmed at a time:

| Window | Name it | Used for | Font |
|---|---|---|---|
| **T1** | "QNX" | the QNX console (`bash qnx/show.sh`) | SF Mono or Menlo, 22 pt, dark theme |
| **T2** | "HOST" | cues and host commands (`.venv/bin/python -m qnx.cue …`, `make verify`) | same |

Size T1 to about 1600×900 px so the long JSON lines wrap readably. In T2 shorten the prompt: `PS1='host$ '` (bash) or
`PROMPT='host$ '` (zsh). In both: `cd` to the repo folder. Your username and home path must not appear in a frame;
with the short prompt they do not.

### 1.5 Screen recorder

**OBS Studio (recommended, repeatable framing).**
- Settings → Video: Base and Output resolution 1920×1080, FPS 30.
- Settings → Output → Recording: format MKV (File → Remux Recordings to MP4 afterwards), encoder "Apple VT H264
  Hardware", rate control CRF ≈ 20–23, audio 48 kHz. Record no microphone here (VO is separate).
- One scene per source: "T1 QNX" (macOS Screen Capture → Window → T1, crop the title bar), "T2 HOST" (same for T2),
  "Browser" (window capture of the browser, crop the tab and bookmarks bars).
- Add two text sources and keep them on top in every scene: a top-left label (switch the text between
  **[QNX 8.0 · QEMU x86_64]** and **[HOST]** per scene) and a bottom-right **SIMULATION** badge.

**QuickTime Player (simpler).** `Cmd-Shift-5` → "Record Selected Portion" → frame the window → Options: Microphone
None, "Show Mouse Clicks" on. Add the labels and the SIMULATION badge in the editor afterwards.

## 2. Take A: QNX (T1 + T2), about 20 min

All QNX terminal shots (2, 3, 7a, 7b) come from **one QNX session**. Film them in this order. (Filming the boot is optional: the cut no longer uses it; shot 7c is now the open-vs-secure table in the browser.)

### A.1 Start QNX (filming the boot is optional)

T1:
```bash
bash qnx/show.sh
```
It starts the bus emulator on fixed ports, prints the cue sheet and then waits:
`[show] To film the boot (optional spare cut), start recording now. Press Enter to clear the screen and boot QNX...`

1. Start recording T1 in OBS.
2. Press Enter. The screen clears and QNX boots live in T1 (QEMU TCG: a few minutes). You will see, in this order:
   ```
   ---> Loading security policy
   lockstep: starting STS bus UART (16550 COM2, 0x2f8, IRQ 3) as /dev/ser2
   lockstep: rt_core (first bus write = HOLD frame, then /dev/lockstep/* appear)
   lockstep: HOLD asserted; continuing normal start-up
   rt_core: [qnx] HOLD asserted at tick 0 (first frame: hold); services in /dev/lockstep
   ...
   ---> Starting Networking
   ---> Starting sshd
   ...
   Startup complete
   QNX lockstep 8.0.0 … x86pc x86_64
   ```
   If you film it, keep the stretch from "HOLD asserted" to "Starting Networking" as a spare cut. Ignore the line
   "To exit QEMU, type <ctrl>a x" (it comes from the image; here **Ctrl-]** detaches, see §5).
3. Stop recording.

### A.2 Prep (off camera)

T2:
```bash
bash qnx/show.sh sheet        # the cue sheet, keep it visible in T2
bash qnx/show.sh prep         # types the four prep lines into QNX for you
```
`prep` sets a short prompt `qnx# ` and three helpers, visible in T1:
- `as_console` = `on -T console_t /proc/boot/console_cli --run-dir /dev/lockstep` (the takeover console's security type)
- `as_policy` = `on -T policy_t` (run something as the policy's security type)
- `core_status` = `cat /dev/lockstep/status` with only `attached`, `help_pending`, `mode`, `reason` kept

Then click into T1 and press `Cmd-K` (Terminal: clear screen) so each shot starts clean.

### A.3 Shot 2 (T1): what runs where

Record T1. Type, pausing a second after each:
```
uname -a
echo /dev/lockstep/*
pidin -F '%a %_ %n' | grep -e rt_core -e policy
```
You will see:
```
QNX lockstep 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64
/dev/lockstep/cmd /dev/lockstep/ghost /dev/lockstep/log /dev/lockstep/status /dev/lockstep/takeover
   24579 rtcore_t         proc/boot/rt_core
   28677 policy_t         proc/boot/policy
```
(Use `echo /dev/lockstep/*`, not `ls /dev/lockstep`: `ls` opens each entry, and opening `cmd` attaches a client.)

### A.4 Shot 3 (T1 + T2): the calibrated HELP, held by the kernel

Off camera, T1: `slay -s KILL policy` (stops the boot-time policy so the shot starts from a held core), then `Cmd-K`.

Record T1 (and T2 if you want the cue on screen; it can be a small inset). Type in T1:
```
as_console take
as_policy /proc/boot/policy --weights /proc/boot/policy.lsw --run-dir /dev/lockstep --calib /proc/boot/calib.json &
```
The policy prints `READY` and `{"event":"ready",…,"detector":"help_head",…}`. Press Enter for a fresh prompt.

T2:
```bash
.venv/bin/python -m qnx.cue card 400119
```
→ `[HOST] emulator reset to perturbed card 400119 (perturbed-400119): ok=True …`

T1:
```
as_console release
```
Wait. After a short while (it was 48–65 task ticks in the rehearsals) the policy itself prints
`{"event":"help",…,"trigger":"head"}`. Nothing is forced: this is the shipped, calibrated help head. Press Enter.
```
core_status
pidin -F '%a %b %24n %J %B' | grep -e STATE -e /policy -e /rt_core
```
You will see `"help_pending":true`, `"mode":"HELP"`, and
```
     pid tid name                     STATE          Blocked
   24579   1 proc/boot/rt_core        …
  737284   1 proc/boot/policy         REPLY          24579
```
The policy is REPLY-blocked on 24579, which is rt_core's pid: rt_core received the HELP and has not replied.
This is the key frame of the video: hold on it for **at least two seconds** (do not type for 3 s after the `pidin`
output appears, so the edit has a clean still). Shot 3 is 27 s in the final cut (0:25–0:52, the last 4 s are the operator inbox from Take B), the longest single
shot: keep the take, the `release` → HELP line → `pidin` REPLY frame → `resolve` sequence, and cut only the waits.
```
as_console take
as_console cmd 0.03 -0.55 0.57 1.50 -0.03 0.29
as_console resolve corrected; sleep 1; core_status
```
→ `{"ok":true,"op":"take",…}`, `{"ok":true,"op":"cmd",…}`, then the policy's `{"event":"resolved",…}`,
`{"ok":true,"op":"resolve",…}`, `"help_pending":false`, `"mode":"POLICY"`: the policy got its reply and drives again.
Stop recording (or go straight on to 7a).

Notes for shot 3:
- On card 400119 the resumed policy soon asks again by itself (a new `{"event":"help",…}` line). That is the
  detector, not a failure. Cut the shot after `"mode":"POLICY"`.
- `cmd` takes six joint targets in radians. `.venv/bin/python -m qnx.cue pose` (T2) prints a `cmd` line that holds
  the arm where it is, if you prefer that.
- Optional extra frame: run the `pidin` line right after the resolve: the policy shows `RUNNING`. If it says `REPLY`
  there, run it again; the policy also waits on rt_core for each new observation, briefly. `help_pending` is the
  authority.

### A.5 Shot 7a (T1): kill the policy, the core holds

```
slay -s KILL policy; sleep 1; core_status
```
→ `"attached":false`, `"help_pending":false`, `"mode":"HOLD"`, `"reason":"POLICY_DEATH"`, then ksh's `[1] + Killed …`.
Works whether the policy was driving or had asked again.

### A.6 Shot 7b (T1): our security policy denies the policy type

```
as_policy /proc/boot/ls_probe open /dev/ser2
as_policy /proc/boot/ls_probe open /dev/lockstep/takeover
as_policy /proc/boot/ls_probe socket
/proc/boot/ls_probe socket
/proc/boot/console_cli --run-dir /dev/lockstep take
```
→ three lines ending `"ok":false,"errno":"EPERM"` (the servo bus, the takeover path, a network socket), then the
root shell's `"ok":true` for the socket (contrast: the denial is the policy type's), then
`{"ok":false,"op":"take","error":"Operation not permitted"}` (only the console type may take over).

### A.7 Optional (T1 + T2): servo bus fault → HOLD

```
as_console take; as_policy /proc/boot/policy --weights /proc/boot/policy.lsw --run-dir /dev/lockstep --calib /proc/boot/calib.json --no-help > /dev/null 2>&1 &
as_console release; sleep 3; core_status          (-> "mode":"POLICY")
```
T2: `.venv/bin/python -m qnx.cue fault servo_no_reply` → T1: `core_status` → `"mode":"HOLD"`, `"reason":"BUS_FAULT"`.
Then `slay -s KILL policy`.

### A.8 Finish

Leave QNX running until you have checked the footage. Then T1: `Ctrl-]` (detach), and anywhere:
`bash qnx/show.sh stop`.

## 3. Take B: the site (browser), about 15 min

T2: `cd web && npm run preview` → open `http://localhost:4173/` in a browser window, zoom 125 %, bookmarks bar
hidden, OBS scene "Browser", label **[HOST]**.

| Shot | URL | What to film |
|---|---|---|
| 3 (end) | `#/operator` | the HELP inbox card "Help requested · Held" (card 400119, the same request as the QNX take); click **Next step** twice: TAKE, then RESOLVE (CORRECTED). Label it **[QNX] recorded run**: it replays the committed decision log |
| 4a | `#/incident/heldout-620021-ask0` | Incident Scrubber, overlay view: drag the playhead from the ask to the end; the ghost arm (ice blue) splits from the real arm, the cube misses, the verdict lane reveals **Justified** |
| 4b | `#/incident/heldout-620028-ask1` | same, the **Unnecessary** chip: the ghost also succeeds |
| 5 | `#/detectors` | the low ask-rate chart (askvalue vs random with CI whiskers), then scroll to **Recoverability gate (pre-registered, second evaluation)** and hold on "… FAILS the 15% rescue guard: not a win" |
| 6 | `#/gate` | header with the gate legend, v1/v2 columns, control column and sentence, known-bad FAIL row |
| 7c | `#/qnx` | **Same hostile actions, open image vs secure image**: pan from the open-image columns (allowed) to the secure-image columns (denied), end on the `fork_process` row (label **[QNX 8.0 · QEMU x86_64]**) |
| 7d | `#/qnx` | the QNX fault-matrix grid (label it **[QNX 8.0 · QEMU x86_64]**: these are QNX results) |

The live site ({{link.site}}) shows the same pages; film the local preview so nothing depends on the network.

Shot 1 can use the rendered clip `build/render/heldout-620021-ask0/split.mp4` directly (do not screen-record a playing video).

## 4. Take C: host terminal (shot 8)

T2, label **[HOST]**:
```bash
make docker-demo          # Docker Desktop running; run it once off camera first, then film only the last lines
                          # (the container's summary: demo-host, test, verify, licence guard)
```
Then the citation slide (Keynote: black background, white text, one line each).

## 5. If something goes wrong (retakes)

| Problem | Fix |
|---|---|
| Typo in a QNX command | `Ctrl-U` clears the line; or finish, `Cmd-K`, and type it again; cut in the edit |
| The HELP line does not appear after `release` | Wait longer (TCG is slow). If `core_status` shows `"mode":"POLICY"` for a long time: `slay -s KILL policy` and redo shot 3 from `as_console take` |
| Retake shot 3 | `slay -s KILL policy`, `Cmd-K`, then shot 3 from the top (the `cue card` resets the scene) |
| An `{"event":…}` line lands in the middle of your typing | It is the policy printing in the background; press Enter and retype |
| T1 is closed or detached | `bash qnx/show.sh attach` (QNX keeps running) |
| Ports in use / a stale run | `bash qnx/show.sh stop`, then `bash qnx/show.sh` |
| Film the boot again | `Ctrl-]`, `bash qnx/show.sh stop`, `bash qnx/show.sh` |
| Want to avoid typing the long lines | T2: `.venv/bin/python -m qnx.cue type '<the exact line>'` types it into the QNX console for you (it still runs on QNX and shows in T1) |

Check every take before moving on: no times or durations, no `pidin times`, no username or home path, label and
SIMULATION badge present.

## 6. Voice-over

- Quiet room, microphone about 15 cm away. Record one file per shot from the "Full VO text" in the rendered
  script, 0.5 s of silence at both ends. QuickTime: File → New Audio Recording; or
  `ffmpeg -f avfoundation -i ":0" -ar 48000 -ac 1 vo3.wav` (list devices: `ffmpeg -f avfoundation -list_devices true -i ""`).
- Pace: at most 150 words per minute. Every shot's word count is in the script; if you overrun a shot, slow the
  picture (trim waits), do not speed up the voice.
- Normalise: `ffmpeg -i vo3.wav -af loudnorm=I=-16:TP=-1.5:LRA=11 vo3n.wav`.

## 7. Assembly

iMovie, DaVinci Resolve or ffmpeg:
```bash
ffmpeg -i shot3.mov -ss 00:00:02 -t 23 -vf "scale=1920:1080,fps=30" -an s3.mp4     # trim to the shot length
ffmpeg -i s3.mp4 -i vo3n.wav -c:v copy -c:a aac -b:a 160k -shortest s3v.mp4          # VO under it
ffmpeg -f concat -safe 0 -i list.txt -c copy lockstep_raw.mp4                          # list.txt: file 's1v.mp4' ...
ffmpeg -i lockstep_raw.mp4 -vf "subtitles=captions.srt:force_style='FontSize=22'" -c:a copy lockstep.mp4
ffprobe -v error -show_entries format=duration -of csv=p=0 lockstep.mp4               # must be < 175 (2:55)
```
`devpost/captions.srt` (written by `make devpost` from the rendered script: one cue per VO sentence, spread over each
shot's slot in the shot table, with the shot's [HOST]/[QNX] label on every cue that carries a number) is a **draft timed to the script, not to your
video**. Before burning it in or uploading it, re-time it to the final cut: shift each shot's cues to where that shot
really starts and ends (any subtitle editor, e.g. Aegisub or YouTube Studio's timing view). The words must stay as
they are; they are the VO lines with numbers from evidence/. Copy the re-timed file next to your clips as `captions.srt`. Cut the terminal waits (the QNX boot and the wait
for the HELP line) hard; never speed-ramp them with an on-screen timer.

## 8. Upload (you, not us)

- YouTube → Create → Upload; Visibility **Public**; "Not made for kids".
- Title: "Lockstep — Ask. Fork. Test. (QNX Global Hackathon 2026)". Description: one-paragraph pitch, repo URL,
  "Robot is simulated. [HOST]/[QNX] labels mark where each number was produced.", chapters
  (0:00 Ask · 0:10 QNX core · 0:25 Held reply · 0:52 Ghost fork · 1:12 Fork-trained asking · 1:35 Regression gate ·
  1:52 QNX holds · 2:30 Reproduce; these are the shot starts in the script's shot table: if your cut moves a shot,
  move its chapter with it). Upload the re-timed `captions.srt` as English subtitles.
- Open the link in a private window, logged out: it plays, it is under 3:00, the captions show. Paste it in the
  Devpost "Video demo link" field.
