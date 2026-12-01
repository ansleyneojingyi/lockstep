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
- *Structure (playground, `#/playground` and every old route).* Three panes, the layout of model playgrounds and
  robotics viewers. The left pane lists experiments, grouped as Replay, Evaluation, QNX target and Verify, with
  the featured incidents and their verdicts. The centre pane is the live experiment. The right pane is an
  inspector with five fields: the question the experiment answers, how to read it, where it ran ([HOST]/[QNX]),
  its evidence files, and the command that reproduces it, with a copy button. Old links (`#/gate`, `#/qnx`,
  `#/incident/<id>`) open the playground with that experiment selected.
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
