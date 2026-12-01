# FRONT research notes (render/ + web/)

Owner: FRONT. Updated 2026-12-01. What I read, what I took from it, and where it shows up in the code.

## 1. Design rationale
The site is an evidence viewer, so its design choices are judged by one question: does this help a reader see the
mechanism and trust the numbers?

- *Typography.* **Bricolage Grotesque** (variable, OFL, with an optical-size axis) for display only: the headline,
  section titles and beat names. **IBM Plex Sans** for body text: denser and more technical than the display face,
  which suits caveat-heavy copy. **JetBrains Mono** only where the content *is* code or data: file paths, hashes,
  k/n, seeds, ticks and commands. Only the Latin subsets are loaded. Type follows a 1.25 scale from a 17 px body;
  nothing that carries meaning is set below 14 px.
- *Colour.* One theme defined as CSS variables (`web/src/styles/base.css`, mirrored in `render/style.py`). Each
  accent has exactly one meaning (table below), so colour encodes semantics rather than decoration.
- *Signature interaction.* The **Incident Scrubber**: one playhead, in simulated ticks, drives the three.js replay,
  six evidence lanes (Policy, Safety core, Operator, Ghost fork, Verdict, Gate card) and a live caption. Every lane
  is bound to one evidence file and tagged [HOST] or [QNX]. Everything around it is kept quiet.
- *Motion.* Motion only explains causality: the ghost fades in over 300 ms at the fork, the core's mode chip
  pulses once when the arm becomes held, the verdict chip slides into its lane, and the gate cell for the featured
  card pulses once. The headline's ghost copy drifts away from "Fork." on load. `prefers-reduced-motion` removes
  autoplay and makes every transition instant.
- *Restraint.* No all-caps labels, no numbered markers except where the content is a real sequence (the five
  beats), no card kit for prose, and caveats in body-size text rather than fine print.

### Design plan (tokens) and the review against generic defaults
| Token | Hex | Role |
|---|---|---|
| fathom | `#0F1E27` | page background: deep blue slate, deliberately not near-black `#0B0B0B` |
| panel | `#16303C` | raised surfaces |
| bone | `#CDD3CF` | **what happened**: the solid arm |
| ice | `#A6E3F7` (38% alpha in 3D) | **the ghost**: the future where nobody answered |
| amber | `#FFB224` | **help asked** / HELP mode / held reply, and nothing else (HOLD = amber hatch) |
| violet | `#C9B6FF` | the **operator** (TAKEOVER, HUMAN mode) |
| coral | `#FF7096` | the cube, so the object never reads as a status |

- *Review.* A first draft used near-black with one bright accent, a common default for dark technical sites.
  I revised it to a blue slate with **two semantic accents** (ice and amber). Each colour is tied to one meaning
  from the product's visual grammar.
- *Review.* I recoloured the Menagerie SO-101's yellow plastic to bone in both the renders and three.js, because yellow
  next to amber would blur "help asked" into "robot body".
- *Signature element.* The **fork line** has one bone line splitting into a solid branch and a dashed ice branch. It is
  used in four places: the wordmark, the favicon, the scrubber's Ghost fork lane (a dashed ice branch from the fork
  tick to the ghost's last tick), and the headline, whose ghost copy diverges from the second word onward. That matches the renderer's rule that
  coincident ghost geometry is hidden.
- *Layout.* Text is left-aligned throughout. The hero is the headline and a short pitch above the Incident Scrubber
  (3D stage 60%, lanes 40%; stacked on phones). There is no autoplaying video: the 3D replay is live data, and the
  three.js chunk loads only when the scrubber nears the viewport (poster image first). Headline numbers are a ruled
  ledger: value, sentence, [HOST]/[QNX] tag and source file, so each number carries its provenance.
- *Amber discipline.* Amber marks an ask, the HELP mode or a held reply and nothing else; the shipped detector is
  outlined in ink and tagged "shipped" instead. The operator (TAKEOVER, HUMAN mode) is violet.

## 2. Reference sites (technical, robotics and devtool)
- **Rerun** (rerun.io) and **Foxglove** (foxglove.dev): multimodal robotics viewers. The common pattern is one
  synchronised timeline that drives every view, with overlay and side-by-side as two views of the same instant.
  I adopted this: one playhead drives the 3D overlay and split views and six evidence lanes; beat buttons and keys 1 to 5 seek.
  The Foxglove comparison page (https://foxglove.dev/robotics/rviz-vs-foxglove-vs-rerun) shows the same mental model.
- **Linear and Vercel** (Awwwards SOTD/Honors-style devtool sites): restrained dark surfaces, one strong
  typographic hero, and product truth shown as the hero (here, a live replay of recorded poses) instead of illustration.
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
- **Measured contrast** (WCAG relative luminance, computed in-session) on fathom `#0F1E27`:

  | Colour | Ratio |
  |---|---|
  | ink | 14.6 |
  | ink-2 | 8.7 |
  | ice | 12.1 |
  | amber | 9.4 |
  | ok | 10.7 |
  | bad | 7.4 |
  | review | 9.4 |

  On panel `#16303C` the lowest is bad at 6.0. All text pairs meet AA, and most meet AAA.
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
- Bricolage Grotesque, IBM Plex Sans and JetBrains Mono are OFL-1.1 (npm @fontsource). three.js is MIT. Pyodide is MPL-2.0 and is
  loaded at runtime, not bundled.
