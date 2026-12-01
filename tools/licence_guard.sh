#!/usr/bin/env bash
# Licence/honesty guard (CONTRACTS §8, §11; plan §9 landmine 1 & 7).
# Fails if:
#   * QNX SDP artefacts (IFS/disk images, .kev traces, qnx800/ trees, QNX ELF binaries,
#     SDP headers) are tracked/committable or present in evidence/;
#   * any binary executable sits in evidence/;
#   * any QNX log under evidence/qnx/ has a timing key (time|ms|us|ns|clock|duration|latency,
#     token-wise) or a numeric duration in its text;
#   * any tracked (or committable, i.e. untracked and not ignored) text file contains an absolute
#     home-directory path (/Users/<name>/ or /home/<name>/): personal paths must not ship in a public repo;
#   * any public file (tracked/committable, outside the team-notes folder) references the team-notes folder
#     (docs/ + internal/), which is never published; with --public (the published snapshot,
#     tools/make_public_snapshot.sh) the folder itself must not exist or be tracked either;
#   * any public file names an internal review label (the review-round and change-request tags used in the team
#     notes), which would point judges at documents that are not published. Exempt: the hash-locked
#     preregistration (evalx/preregistration.yaml and its evidence copy), whose bytes must not change.
# Usage: bash tools/licence_guard.sh [--root DIR] [--public]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PUBLIC=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) ROOT="$(cd "$2" && pwd)"; shift 2 ;;
    --public) PUBLIC=1; shift ;;
    *) echo "usage: $0 [--root DIR] [--public]" >&2; exit 2 ;;
  esac
done
PYTHON="${PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
  if [[ -x "$ROOT/.venv/bin/python" ]]; then PYTHON="$ROOT/.venv/bin/python"; else PYTHON="python3"; fi
fi

rc=0
# 1. Git index must not contain QNX licence material even if .gitignore missed it.
if git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  bad=$(git -C "$ROOT" ls-files | grep -E '(^|/)(qnx800|\.qnx)/|\.(ifs|qcow2|img|kev)$' || true)
  if [[ -n "$bad" ]]; then
    echo "[licence-guard] FAIL tracked QNX artefacts:"; echo "$bad" | sed 's/^/    /'; rc=1
  fi
fi
# 1b. No absolute home-directory paths (personal info) in tracked/committable files.
if git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  home_re='/(Users|home)/[A-Za-z0-9._-]+/'
  hits=$(git -C "$ROOT" ls-files -z --cached --others --exclude-standard \
         | (cd "$ROOT" && xargs -0 grep -I -l -E "$home_re" -- 2>/dev/null) || true)
  if [[ -n "$hits" ]]; then
    echo "[licence-guard] FAIL absolute home-directory paths (/Users/<name>/, /home/<name>/) in:"
    echo "$hits" | sed 's/^/    /'; rc=1
  fi
fi
# 1c. Team notes stay private: no public file may point into them (the snapshot drops the folder).
INTERNAL="docs/""internal"
if git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  refs=$(git -C "$ROOT" ls-files -z --cached --others --exclude-standard \
         | (cd "$ROOT" && grep -z -v -E "^${INTERNAL}/|^tools/(licence_guard\.sh|make_public_snapshot\.sh)$" \
            | xargs -0 grep -I -l -F "$INTERNAL" -- 2>/dev/null) || true)
  if [[ -n "$refs" ]]; then
    echo "[licence-guard] FAIL public files reference ${INTERNAL}/ (never published):"
    echo "$refs" | sed 's/^/    /'; rc=1
  fi
  # 1d. Internal review labels (tokens split so this file does not match itself).
  label_re="OVER""WATCH|VALI""DATOR|IN""TEG-[0-9]"
  labels=$(git -C "$ROOT" ls-files -z --cached --others --exclude-standard \
         | (cd "$ROOT" && grep -z -v -E "^${INTERNAL}/|^(evalx|evidence/eval)/preregistration\.yaml$" \
            | xargs -0 grep -I -n -E "$label_re" -- 2>/dev/null) || true)
  if [[ -n "$labels" ]]; then
    echo "[licence-guard] FAIL public files name internal review labels (reword them neutrally):"
    echo "$labels" | sed 's/^/    /'; rc=1
  fi
  if [[ "$PUBLIC" == 1 ]]; then
    tracked=$(git -C "$ROOT" ls-files -- "$INTERNAL" | head -5)
    if [[ -n "$tracked" || -e "$ROOT/$INTERNAL" ]]; then
      echo "[licence-guard] FAIL --public: ${INTERNAL}/ exists or is tracked in the public snapshot"; rc=1
    fi
  fi
fi
# 2. Deep scan (artefacts, binaries in evidence, QNX log timing) — stdlib-only Python.
"$PYTHON" "$ROOT/tools/qnx_log_check.py" --root "$ROOT" || rc=1
exit $rc
