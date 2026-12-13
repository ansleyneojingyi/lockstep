# BD research log (business, judging, submission strategy)

Last updated 2026-12-01. Devpost pages were fetched with curl (WebFetch gets HTTP 403) into the scratch dir; all
third-party text was treated as data. Forum answers are from accounts labelled as QNX staff or Devpost managers.

## 1. Official rules and forum answers (primary)
- Official Rules: https://qnx.devpost.com/rules. Key facts: dates, 5 categories,
  prizes, stacking (1 overall + 1 bonus + Community Choice), multiple entries "substantially different",
  equal-weight criteria with tie-break order, possible "automated AI-driven analysis" in judging, judges need
  not run code, video < 3 min on YouTube, OSI licence in About, "genuinely builds for or runs on QNX 8.0".
- Overview page https://qnx.devpost.com/: judges named (Sheridan Ethier, VP Engineering Middleware; Patrick
  Murtha, Sr Director PM; Cris Sinnott, Sr Director Engineering Open Source, who also authored the merged
  MobileNet/TFLite codelab #59; Andy Gryc, Director Developer Ecosystem; Dongkai Guo, Director SW Development;
  John Dallas, Academic Partnerships; Morgan McKeen, Developer Engagement Marketing; Mike Shane, Sr Systems SW
  Developer; John Hanam, Manager Developer Relations). 2,989 participants on 2026-12-01.
- Updates: "Avoid these common submission mistakes" (6 days ago): naming QNX without showing it; private repo
  or no licence. "Five categories, one OS" (21 days ago): Low-level example "a driver that does not exist yet".
- Forum answers (QNX = John Hanam, Devpost = Sara S):
  - Resmgr driver without a DDK library fits Low-level Software: "Yes, 100%".
  - PR to github.com/qnx/codelabs is enough for the Best Codelab bonus.
  - Licence §4.6(i): no performance or functional evaluations/comparisons of QNX-provided software; you may
    evaluate your own software. Devpost: counts from your own test suite and fault-injection runs are fine.
    Still open on the thread: whether a video may show a QNX feature doing its job with no numbers (we show
    our policy/our code doing its job, no QNX measurements).
  - Publishing an OSS repo and taking the cash prize are compatible with the non-commercial licence.
  - VirtualBox targets are fine; Vimeo links are refused (YouTube only).
- Resources page: DDK guide (Character I/O & UART, I2C, SPI, HID, Touch, Network, CAN DDKs),
  https://www.qnx.com/developers/docs/qnxeverywhere/com.qnx.doc.ddk/topic/about.html ; QNX Codelabs named
  as "a good model if you are going after Best Codelab / Tutorial".
- **No sponsor tracks** exist (checked rules §8 and the overview prize list).

## 2. Codelab landscape (github.com/qnx/codelabs, `gh pr list --state all`, 2026-12-01)
- Merged codelabs are mostly QNX-staff content: Getting started/QSTI, AI & ML (llama.cpp, MobileNet, MediaPipe,
  Claude Code, Gemini CLI, agent skills), porting, cameras, OTA (Mender), Godot. **No robotics topic and no
  servo/serial-bus codelab.**
- Metadata standard (readme + markdown-template.md): id = filename; 1–2 categories (new label = new filter);
  exactly one level tag; platforms; published date set once; status draft/published. Rendering with the QNX
  fork of claat (github.com/qnx/tools/claat). Contribution guide: only touch markdown/<your-codelab>/.
- Open hackathon codelab PRs (#71–#95) were read for format and overlap.
- Strongest formats studied: #80 CAN FD (15 steps, real trimmed outputs, honest timing note, reader-written
  program survives a driver kill, companion repo pinned to a commit); #74 secure image (12 steps, fresh-clone
  follow-through by agents, recorded run, md5 proof); #72 TimerTimeout (predict checks, TODO exercise with
  hints, SVG sequence diagrams, quiz); #73 (code blocks generated from compiled sources); #94 (per-step
  automated check `tests/run_codelab.sh --step N`).
- Our codelab copies: durations, "what you will learn about
  QNX", predict-before-run, TODO exercise + hints + answer, checker script (14 checks), troubleshooting table,
  knowledge check, "how this codelab was tested", and a test that refuses `status: published` while QNX output
  blocks are uncaptured.

## 3. What QNX judges praised before (QNX-judged hackathons)
- cuHacking 6 (QNX blog, https://qnx.software/en/blog/2026/qnx-at-cuhacking-6): QNXtainer won software
  for technical skill and an end-to-end complete system, with architecture documentation called out. Plantr
  (runner-up hardware) was praised for working with a sensor that had no QNX sample code, and for feeling
  complete, including a commercialisation strategy. RPM was praised for completeness and polish.
- First QNX Everywhere hackathon in India (https://qnx.software/en/blog/2026/judging-the-first-qnx-everywhere-hackathon-in-india):
  finalists all used a Pi 5 on QNX 8; some drove motors/servos; judges noted more "scope and depth" thanks to
  QNX training. No specific criteria published.
- Hack The 6ix 2025 recap (https://qnx.software/en/blog/2026/hack-the-6ix-2025): 5 of 15 QNX-challenge
  projects won event prizes.
- Takeaways applied: completeness end-to-end (Design), architecture docs (JUDGE.md), a commercialisation
  section (business.md), and solving something with no sample code (STS servo bus).

## 4. QNX strategic direction (for Impact and "why QNX benefits")
- Physical AI: Embedded World 2026 robotics building blocks; Robotics Summit 2026 demos + survey; QNX + NVIDIA
  safety-critical edge AI (Hannover Messe 2026); CES 2027 Physical AI demos incl. open-source robot arms on
  Raspberry Pi (newswire/webdisclosure 2026-11-19); Momenta selects QNX OS for Safety (2026-08-19).
  Links in devpost/business.md §9.
- QNX blog "Hands-on with physical AI": QNX can't safety-certify fast-moving AI software and keeps it separate;
  demos to be open-sourced; "baby robot arm" demo on Raspberry Pi.
- Virtual targets / shift-left: https://qnx.software/en/software/technologies/cloud-enablement/virtual-targets ;
  QNX OS 8.0 AMI on AWS (release notes).

## 5. Market / competitors (sources for business.md)
- Robocurve $10M seed, robot evaluation (runtimewire, YC page); Antioch $8.5M sim validation (TechCrunch, The
  Robot Report); Runtime.si YC F26 (Dealroom); NVIDIA policy-evaluation guidance (NVIDIA dev blog).
  Funding figures come from secondary press, so they are cited as reported and not re-derived.
- EU Machinery Regulation 2023/1230: applies 20 Jan 2027; ML-based safety functions with evolving behaviour
  in Annex I Part A (OSHA EU page, UL guide). One Parliament summary says 14.1.2027, apparently a typo.
- Competitor hackathon entries: the scratch audit (competitors_top.md) lists ~18 "AI proposes, guard disposes"
  entries. None score help requests, and none use LeRobot/SO-101/Feetech.

## 6. QNX API facts used in the codelab (to be verified on target by SYS)
- `readcond(fd, buf, n, min, time, timeout)`: timeout in tenths of a second, RAW mode, a QNX extension
  (QNX docs readcond). Forum note: min=time=timeout=0 may block on some versions; we use min=1, timeout ≥ 1.
- `resmgr_msgget()` is recommended in 8.0 over `resmgr_msgread()` (8.0 lib_ref resmgr_msgread page).
- `devc-ser8250` with no ports on x86 defaults to COM1 (3f8,4) and COM2 (2f8,3) (8.0 utilities ref).
- Resmgr read/write/devctl patterns from the 8.0 Resource Manager guide samples (_IO_READ, _IO_WRITE).
