# Codelab for the 2nd entry (Best Codelab bonus)

`qnx-servo-bus-driver/` is laid out exactly as a folder under `markdown/` in github.com/qnx/codelabs:

```
qnx-servo-bus-driver/
  qnx-servo-bus-driver.md   the codelab (claat markdown, metadata block at the top)
  src/                      all code the reader uses (Apache-2.0)
```

## Status
| Part | State |
|---|---|
| Host steps 2–7 (protocol, emulator, exercise, faults) | Done. `src/check.sh` passes 14/14 checks; outputs in the text come from real runs; `tests/py/test_bd_codelab.py` re-runs them and checks every quoted output against a real run. |
| `sts_rm.c`, `stsctl`, `servo_wave.c` (QNX resmgr + clients) | Compiled with qcc for **x86_64 and aarch64le** (`make -C src qnx`, `-Wall -Wextra -Werror`). |
| QNX steps 8–12 | **Run and captured on QNX 8.0 x86_64** under QEMU TCG by `qnx/codelab_lane.py` (image: `qnx/mkimage_codelab.sh`); every output block is copied from `evidence/qnx/codelab-x86_64/transcript.json`, no `QNX-CAPTURE` markers remain. Step 8 quotes the exact QEMU command line used. The aarch64 build was **not** booted. |
| Publication | **Published.** Public sts-resmgr repo: https://github.com/ansleyneojingyi/sts-resmgr (Apache-2.0). Codelabs PR: https://github.com/qnx/codelabs/pull/143 (opened 2026-12-13). |
| Review notes | Removed from the codelab markdown (they stay with the team's notes, outside the public repo). |

## Placeholders YOU must fill before publishing

| Placeholder | Where | Replace with |
|---|---|---|
| `https://github.com/ansleyneojingyi/sts-resmgr` | `qnx-servo-bus-driver.md` step 2 (`git clone …`), the sts-resmgr Devpost text | the URL of the public sts-resmgr repo you push from `build/sts-resmgr-repo` (`bash tools/make_sts_repo.sh`) |
| `https://github.com/qnx/codelabs/pull/143` | this README, the sts-resmgr Devpost text (codelab field) | the URL of your qnx/codelabs pull request |

`grep -rn 'https://github.com/ansleyneojingyi/sts-resmgr\|https://github.com/qnx/codelabs/pull/143' devpost/` lists every place. Nothing in this repo fills them
automatically except `STS_REPO_URL=<url> bash tools/make_sts_repo.sh`, which substitutes the URL in the copy of the
codelab it writes under `build/sts-resmgr-repo/codelab/`.

## Run the host part
```bash
cd devpost/codelab/qnx-servo-bus-driver/src
./check.sh            # unit + bus + faults (14 checks)
./check.sh exercise   # fails until checksum_exercise.c is solved (by design)
```

## Before opening the PR (the repo owner pushes; no script here publishes)
1. `bash tools/make_sts_repo.sh` assembles the standalone sts-resmgr repo under `build/sts-resmgr-repo/` (Apache-2.0,
   README, src, emulator, codelab, its own git history of one commit). Push it to a new public repo yourself and
   replace `https://github.com/ansleyneojingyi/sts-resmgr` in the codelab.
2. Set `published:` to the PR date and `authors:`.
3. Render locally: `claat export -f html -o docs ./markdown/qnx-servo-bus-driver/qnx-servo-bus-driver.md`
   (QNX fork of claat, github.com/qnx/tools) and look at every step; `node --test 'test/*.test.js'` in the codelabs repo.
4. Follow the whole codelab from a fresh clone, including step 8's QEMU command line, and fix what trips you.
5. Fork qnx/codelabs, copy the folder into `markdown/`, commit only that folder, open the PR, and put its URL in
   place of `https://github.com/qnx/codelabs/pull/143` above and in the sts-resmgr Devpost entry's codelab field.
