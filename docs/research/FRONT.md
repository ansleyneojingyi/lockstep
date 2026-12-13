# FRONT research notes (render/ + web/)

Owner: FRONT. Updated 2026-12-01 (product-page and playground redesign). What I read, what I took from it, and where it shows up in the code.

## 1. Design rationale
The site has two jobs: a **product page** that says in one screen what Lockstep is, and a **playground** where
every experiment can be opened, read and reproduced. Every number on either one still comes from a file in
`evidence/` and carries a `data-src` attribute naming that file.

- *Structure (landing, `#/`).* It follows the structure of hardware and infrastructure product pages: a hero with
  a live product figure, a two-tone statement, the four-step loop with small live figures, the problem (two blind
  spots), the answer (four cards), "FIG. 2" the playground, a numbers band and one closing call to action.
  - The hero has three parts. The left panel is a terminal with three tabs (HOST, QNX, GATE), each showing a real
    command and its real output. "FIG. 1" on the right is the SO-101 arm replaying a recorded held-out incident.
    A "Built with" row sits along the bottom.
  - The HOST tab prints the incident's own safety-core modes in step with the arm (HOLD, POLICY, HELP, FORK,
    HUMAN, then the verdict and the card). The terminal and the figure are one artefact.
- *Structure (playground).* `#/playground` is an overview. It shows the featured incidents as rendered stills
  (one large, two small), then every experiment as a ruled row with a small figure drawn from its own evidence.
  Each experiment is a three-pane view: the experiment list on the left, the experiment in the centre, and an
  inspector on the right that can be closed. The inspector holds the command that reproduces the experiment,
  where it ran, and its evidence files. Long pages are split into focused views (the QNX page is now Held reply,
  Open vs secure, Fault matrix and Feature table). Old links (`#/gate`, `#/qnx`, `#/incident/<id>`) still open the
  same content.
- *Typography.* **Geist** (OFL) for text and headings, at a light 420 to 450 weight with tight tracking for
  large type. **Geist Mono** for uppercase labels (FIG. n, tab names, nav), commands and data. Only the Latin
  subsets are loaded.
- *Colour.* Neutral graphite surfaces and one mint accent for interface state (links, the selected item,
  primary buttons). The semantic colours keep their single jobs (table below). Mint is never used for a status
  that could be confused with HELP.
- *Signature interaction.* The **Incident Scrubber** (in the playground) is unchanged. One playhead, in
  simulated ticks, drives the three.js replay, six evidence lanes and a live caption. In the playground the 3D
  stage and the lanes stack vertically.
- *Motion.* The hero arm plays the incident once at the simulation rate, holds the last frame for three seconds,
  then loops, and it runs only while on screen. `prefers-reduced-motion` shows the final frame with no playback.
  The arm can be rotated with a mouse; zoom and pan are off so page scrolling stays free; touch input is off.

### The playground, and what we avoided
Before the second pass we read catalogues of the defaults that make generated interfaces look generated: the
pixelslop "AI slop pattern catalog" and the Refero "anti-AI-slop" guide (both linked below), plus several critiques
on DEV and Built In. The tells that applied to us, and what we did about each:

| Tell | What the first playground did | Now |
|---|---|---|
| Walls of copy; the same thing said twice (heading, then a sentence restating it) | Every page opened with an intro paragraph; QNX ran to 1,400 words | The page's own intro is replaced by one title and one question. Source lines, rule texts and any paragraph over 30 words sit behind one **Notes** toggle, still in the page |
| Monospace "for tech vibes" | Mono uppercase labels everywhere in the playground | Sans-serif, sentence case; mono only for commands, paths, ids and numbers |
| Identical card grids, cards inside cards | Experiments as same-size boxes | The overview is asymmetric: one large real render, two small ones, then a ruled list of experiments (no boxes) |
| Badges on everything | `[HOST]` on every row | Where it ran is said once per view, in the header; per-row tags stay only where a view mixes HOST and QNX (and on the scrubber lanes) |
| One-sided accent stripes, glass blur, hover-zoom on images | The detectors callout had a 4 px left stripe | Plain panel; no blur; image cards only brighten their hairline on hover |
| Fake graphics, text-only collapse | No images in the playground | Real images: stills of each incident's last tick, drawn from the recorded poses by the site's own viewer (`npm run thumbs`). A still is shown only while the sha256 of the pose files it was drawn from matches the staged evidence. Each experiment row carries a small figure drawn from that experiment's own evidence file |
| Bounce or decorative motion | none, but nothing oriented the reader either | Motion only where it orients: the selection marker slides from the last item to the new one, the experiment fades up 6 px, data-figure bars rise once on first paint, buttons scale 0.97 on press. No loops, no bounce; `prefers-reduced-motion` removes all of it |

What we took from human-made tools:
- **Rerun's viewer welcome page.** A left panel of sources, a few short columns, and a gallery of example
  recordings shown as real renders with short labels.
- **Linear's changelog.** Lots of dark space, one image per item, a date and a title, and almost no body copy.
- **Model playgrounds.** A list, a canvas and an inspector. Our inspector holds only what someone acting on the
  view needs: the command to reproduce it (with a copy button), where it ran, and the evidence files. It can be
  closed, and the choice is remembered.
- **Emil Kowalski's "You don't need animations" and NN/g's "The role of animation and motion in UX".** Every
  animation must have a purpose: orientation, feedback or continuity. If none applies, leave it out.

Sources: https://cdn.jsdelivr.net/npm/pixelslop@0.3.8/dist/skill/resources/ai-slop-patterns.md ·
https://github.com/referodesign/refero_skill (references/anti-ai-slop.md) · https://builtin.com/articles/ai-design-slop-era ·
https://dev.to/alanwest/how-to-fix-the-ai-generated-look-in-your-frontend-1ahh · https://app.rerun.io ·
https://linear.app/changelog · https://emilkowal.ski/ui/you-dont-need-animations · https://www.nngroup.com/articles/animation-purpose-ux/

### The mark
The earlier mark was a line that forks into a dashed ghost branch, set next to a green monospace wordmark. It
read as a generic "branch" icon, and its dashes broke up at 16 px. We studied how strong technology marks are
built: Vercel's triangle, Linear's disc, Stripe's and Oxide's wordmarks, and Apple's and Notion's glyphs. What
they share is one idea, a strict grid, one colour, legibility at favicon size, and a wordmark set in the
brand's own typeface with tight, even spacing.

The new mark is two bars on a 24-unit grid. The top bar is **what happened**. The bottom bar runs with it in
lockstep up to the ask, then continues as the **ghost**: the same ice blue and translucency the 3D replay uses
for "if nobody answered". The corners are slightly squared, to match the site's hairline, engineered surfaces.

The wordmark is "lockstep" in Geist 600 at -4.5% tracking, in ink rather than accent green. The favicon is the
same mark on a dark tile. Six concepts (a step, a fork, two bars, an L monogram, a tile, a stepped fork) and six
refinements of the two-bar idea were rendered at 96, 32 and 16 px, on dark and light backgrounds, before choosing.

### Live mode
`make live` (tools/live_server.py) runs the evaluated system on request: the MuJoCo scene, the C policy ensemble
and the C safety gate, through the same `evalx` code the evidence came from. It streams every control tick to
the playground's Live run page as server-sent events. When the episode ends it runs the pre-registered ghost
forks and streams each one as it finishes, then the verdict.

For a held-out seed the evaluation also ran, the server compares what it just computed with the committed files at
two levels: the outcome (episode end, ask ticks, verdict) and the bytes (poses, fork counts).

- **On the recording platform (macOS/arm64), everything is bit-identical.** `tests/py/test_live_server.py` asserts
  this when run there.
- **In the Linux/aarch64 container, the bytes always differ, and 5 of the 9 seeds keep the same outcome.** The other
  four diverge, for example one ask arriving 20 ticks later. This is last-bit float drift between MuJoCo, NumPy and
  libm builds, amplified by contact dynamics.

Determinism here is a per-platform property, and the page says which platform computed the run. When the live
server is not on the recording platform, the landing hero runs a new seed from outside every pre-registered pool
and makes no comparison. The page plots the value the ask rule actually
compares with its threshold (the help-head logit), recomputed from the recorded input of each tick, so the
simulator's random state is never touched.

**QNX target.** With the secure image built from your own SDP, the Live run page's "QNX 8.0 target" tab drives it
through `tools/live_qnx.py`. That module boots the image in QEMU (`qnx/show.sh up`), types a fixed allowlist of
cue-sheet scenes into the console hub, and streams four things:
- the guest console, with every line that `tools/qnx_log_check.py` would flag as timing dropped and timing keys
  stripped;
- the policy's JSON events;
- the rt_core mode, parsed from `core_status`;
- the arm's poses, read from the STS bus emulator that QNX drives over the emulated serial line.

The endpoints that start processes answer only local pages (or origins listed in `LIVE_ORIGINS`).

### Tokens
| Token | Hex | Role |
|---|---|---|
| fathom | `#121417` | page background (graphite) |
| panel | `#191C20` | raised surfaces |
| rule | `#2A2E34` | hairlines |
| accent | `#44D6A0` | interface state only: links, selection, primary buttons, "fixed" cells |
| bone | `#D9DCD6` | **what happened**: the solid arm |
| ice | `#A6E3F7` (38% alpha in 3D) | **the ghost**: the future where nobody answered |
| amber | `#FFB224` | **help asked** / HELP mode / held reply, and nothing else (HOLD = amber hatch) |
| violet | `#C9B6FF` | the **operator** (TAKEOVER, HUMAN mode) |
| coral | `#FF7096` | the cube, so the object never reads as a status |

- The Menagerie SO-101's yellow plastic is recoloured bone, so yellow next to amber never blurs "help asked" into
  "robot body".
- *Amber discipline.* Amber marks an ask, the HELP mode or a held reply and nothing else. In the hero's ASK figure
  the shipped detector is the accent bar, and the clock and random baselines are grey. The shipped detector
  **ties** the clock (the bars are drawn to the same scale), as the evidence says.

## 2. Reference sites (technical, robotics and devtool)
- **Rerun** (rerun.io) and **Foxglove** (foxglove.dev): multimodal robotics viewers. The common pattern is one
  synchronised timeline that drives every view, with overlay and side-by-side as two views of the same instant.
  I adopted this: one playhead drives the 3D overlay and split views and six evidence lanes; beat buttons and keys 1 to 5 seek.
  The Foxglove comparison page (https://foxglove.dev/robotics/rviz-vs-foxglove-vs-rerun) shows the same mental model.
- **Oxide Computer** (oxide.computer): the reference for the landing page's structure and tone. A dark,
  hairline-ruled page; mono uppercase labels; product figures captioned "FIG. n"; a small terminal or API panel
  beside the hero product; two-tone headlines (a statement in ink, then a grey clause); a four-column feature row
  with live mini-figures; a "two options, both compromise" section with ASCII art; then the answer as cards. Our
  "FIG. 1" is the robot arm where they show a rack. We took the structure and the typographic conventions. We did
  not copy text, assets, code, logos or their typeface (theirs is commercial; ours is Geist).
- **saaslandingpage.com** (a gallery of about 850 SaaS landing pages; looked at Telli, Symmetry, Relato, Restless,
  incident.io and others). Common moves we adopted: one headline and one primary call to action above the fold, a
  logo or stack strip under the hero (ours says "Built with", not customers), real product UI as the graphic, a
  "without / with" comparison, and one closing call to action with a command.
- **Model playgrounds and robotics viewers** (OpenAI and Hugging Face playgrounds, Rerun, Foxglove): a left list,
  a central canvas and a right inspector with parameters and the code or command to reproduce. Our inspector
  holds evidence files and a make target instead of parameters.
- **Linear and Vercel**: restrained dark surfaces, and product truth shown as the hero (here, a live replay of
  recorded poses) instead of illustration.
- **Physical Intelligence and Figure**: robotics sites lead with real footage. Our equivalent is the real offscreen
  MuJoCo render. It is labelled SIMULATION because the plan forbids implying hardware.
- I did not copy any assets, code or layouts from these sites.

## 3. Data-dense status UI and accessible colour
- **GitHub Checks and Buildkite-style lists**: one row per check, status first, then name, then detail. Failing rows
  sort first and filters show counts. The CI board follows this, with regressed and still-failing cards sorted to the top.
- **W3C, Understanding SC 1.4.1 Use of Color** (https://www.w3.org/WAI/WCAG21/Understanding/use-of-color),
  **Dynatrace "Status and health"** (https://developer.dynatrace.com/design/patterns/status-and-health/), and
  **NHS Scotland status palette** (https://www.turasdesignsystem.nhs.scot/design/data-visualisation/status-palette/,
  which warns against red/green-only dashboards). Applied:
  - every status chip has a **text label plus a shape icon**: check for fixed, cross for regressed, diamond for
    review, dash for unchanged, triangle for help, dashed circle for ghost;
  - seed waffles use **filled** squares for pass and **outlined** squares for fail, so the meaning survives
    greyscale and colour-blindness;
  - detector baselines are drawn hollow.
- **Measured contrast** (WCAG relative luminance, computed in-session) on fathom `#121417`:

  | Colour | Ratio |
  |---|---|
  | ink | 14.9 |
  | ink-2 | 5.9 |
  | ink-3 | 5.3 |
  | accent / ok | 10.0 |
  | ice | 13.1 |
  | amber | 10.2 |
  | bad | 8.1 |
  | violet / review | 10.2 |

  On panel `#191C20` the lowest is ink-3 at 4.9. All text pairs meet AA.
- **Dumbbell plots with 95% Wilson intervals** show v1→v2 per card. The plot shows direction and uncertainty in one
  glyph, which is the right form for paired before/after rates.

## 4. Rendering technique
- **MuJoCo `mujoco.Renderer`** offscreen (CGL on macOS, EGL/OSMesa on Linux). Recorded body poses are written
  straight into `MjData.xpos/xquat/xmat` and every `geom_xpos/geom_xmat`. That is exactly what `mjv_updateScene`
  reads, so the replay needs **no re-simulation**. A test checks pixel equality against a render of the simulated state.
- **Ghost overlay**: a second `MjData` is posed with ghost poses and appended with `mjv_addGeoms(...,
  mjCAT_DYNAMIC, scn)`, recoloured ice at alpha 0.38. Geoms of bodies whose ghost pose equals the real pose are
  removed by compacting the scene array, because tinting the solid arm would misstate what diverged.
  Trails use `mjv_initGeom` + `mjv_connector`.
  MuJoCo docs: https://mujoco.readthedocs.io/en/stable/programming/visualization.html
- **Video**: imageio-ffmpeg, libx264, `yuv420p` for browser and QuickTime compatibility, macro block 8.
  The GIF is 640x360 at 10 fps.
- **Browser replay**: three.js with GLB meshes exported by trimesh from MuJoCo's *compiled* mesh buffers
  (`mesh_vert/mesh_face`). This avoids re-deriving the mesh-frame re-centring MuJoCo applies to STL files.
  The scene is z-up (`camera.up = (0,0,1)`) to match MuJoCo.
- **Pyodide** (https://pyodide.org, v0.27.2 via jsDelivr) runs DEVOPS's stdlib-only `tools/verify.py` unmodified.
  It loads only on demand. The browser output was checked to be identical to `python3 tools/verify.py evidence`
  on the same files.

## 5. Licences
- MuJoCo Menagerie robotstudio_so101 is Apache-2.0. The meshes are converted at build time and not committed.
  See `web/NOTICE`.
- Geist and Geist Mono are OFL-1.1 (npm @fontsource-variable). three.js is MIT. Pyodide is MPL-2.0 and is
  loaded at runtime, not bundled.
