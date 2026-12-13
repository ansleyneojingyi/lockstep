"""BD tests: the codelab's host code really runs, and the devpost texts follow the honesty rules."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CODELAB = ROOT / "devpost" / "codelab" / "qnx-servo-bus-driver"
SRC = CODELAB / "src"
DEVPOST = ROOT / "devpost"


def _have_cc():
    return shutil.which("cc") is not None and shutil.which("make") is not None


@pytest.mark.skipif(not _have_cc(), reason="needs cc and make")
def test_codelab_host_checker_passes(tmp_path):
    # Run from a fresh copy so a stale build/ cannot hide a failure.
    work = tmp_path / "src"
    shutil.copytree(SRC, work, ignore=shutil.ignore_patterns("build"))
    r = subprocess.run(["sh", "./check.sh", "all"], cwd=work, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ALL CHECKS PASSED" in r.stdout
    assert r.stdout.count("PASS ") == 14


@pytest.mark.skipif(not _have_cc(), reason="needs cc and make")
def test_codelab_exercise_stub_fails_and_answer_passes(tmp_path):
    work = tmp_path / "src"
    shutil.copytree(SRC, work, ignore=shutil.ignore_patterns("build"))
    r = subprocess.run(["sh", "./check.sh", "exercise"], cwd=work, capture_output=True, text=True, timeout=300)
    assert r.returncode != 0, "the unsolved exercise must fail"
    ex = work / "checksum_exercise.c"
    s = ex.read_text().replace(
        "    (void)p;\n    (void)n;\n    return 0;",
        "    unsigned sum = 0;\n    for (size_t i = 0; i < n; i++)\n        sum += p[i];\n    return (uint8_t)~sum;",
    )
    ex.write_text(s)
    r = subprocess.run(["sh", "./check.sh", "exercise"], cwd=work, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr


def test_codelab_metadata_block():
    md = (CODELAB / "qnx-servo-bus-driver.md").read_text()
    head = md.split("\n\n", 1)[0].splitlines()
    meta = dict(line.split(": ", 1) for line in head)
    assert meta["id"] == "qnx-servo-bus-driver"
    assert meta["tags"] in {"beginner", "intermediate", "advanced"}
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["published"])
    for k in ("title", "summary", "categories", "status", "authors", "feedback_link"):
        assert meta.get(k), k
    steps = re.findall(r"^## (.+)\nDuration: (\d+):(\d\d)$", md, flags=re.M)
    assert len(steps) >= 10
    assert len(steps) == len(re.findall(r"^## ", md, flags=re.M)), "every step needs a Duration line"


def test_codelab_has_no_review_notes_and_only_marked_placeholders():
    """The published markdown carries no team review notes; the only unfilled tokens are the two
    placeholders the repo owner fills at publication ({{STS_REPO_URL}}, {{CODELAB_PR_URL}})."""
    md = (CODELAB / "qnx-servo-bus-driver.md").read_text()
    assert "REVIEW NOTES" not in md
    assert "<!--" not in md
    assert set(re.findall(r"\{\{[^}]*\}\}", md)) <= {"{{STS_REPO_URL}}", "{{CODELAB_PR_URL}}"}


def test_codelab_not_published_with_uncaptured_qnx_output():
    md = (CODELAB / "qnx-servo-bus-driver.md").read_text()
    status = re.search(r"^status: (\w+)$", md, flags=re.M).group(1)
    if "QNX-CAPTURE" in md:
        assert status == "draft", "QNX outputs not captured yet: status must stay draft"


def test_codelab_host_outputs_match_real_run(tmp_path):
    """Every host output quoted in steps 4-7 must appear in a real run of check.sh."""
    if not _have_cc():
        pytest.skip("needs cc and make")
    work = tmp_path / "src"
    shutil.copytree(SRC, work, ignore=shutil.ignore_patterns("build"))
    subprocess.run(["sh", "./check.sh", "all"], cwd=work, capture_output=True, text=True, timeout=300)
    real = "\n".join(p.read_text() for p in (work / "build" / "check").glob("*.txt"))
    md = (CODELAB / "qnx-servo-bus-driver.md").read_text()
    quoted = [
        "sent: FF FF 01 02 01 FB",
        "got:  FF FF 01 02 00 FC",
        "6 servo(s) answered",
        "id=1 pos=2048 speed=0 load=0 err=0x00",
        "id=1 reached pos=2600 (goal 2600) after 14 reads",
        "id=1 reached pos=2600 (goal 2600) after 10 reads",
        "stats: tx=16 rx=11 timeouts=0 retries=5 chk_errors=5 resync_bytes=0 stray=0",
        "id=1 reached pos=1500 (goal 1500) after 14 reads",
        "stats: tx=15 rx=15 timeouts=0 retries=0 chk_errors=0 resync_bytes=21 stray=0",
        "stats: tx=3 rx=0 timeouts=3 retries=2 chk_errors=0 resync_bytes=0 stray=0",
        "5 servo(s) answered",
    ]
    for q in quoted:
        assert q in md, f"codelab no longer quotes: {q}"
        assert q in real, f"codelab quotes output not produced by a real run: {q}"


FORBIDDEN = re.compile(r"\b(certified|tamper-proof|compliant)\b", re.I)


@pytest.mark.parametrize("name", [
    "devpost_main.md", "video_script.md", "pitch_onepager.md", "business.md", "community_choice.md",
    "sts_resmgr_devpost.md", "sts_resmgr_video.md",
])
def test_devpost_texts_follow_honesty_rules(name):
    p = DEVPOST / name
    if not p.exists():
        pytest.skip(f"{name} not written")
    text = p.read_text()
    # Forbidden claims may appear only inside a sentence that says we do NOT claim them.
    for m in FORBIDDEN.finditer(text):
        line = text[text.rfind("\n", 0, m.start()) + 1: text.find("\n", m.end())]
        assert re.search(r"\b(not|never|no|don't|without)\b", line, re.I), f"{name}: '{line.strip()}'"
    # No hard-coded headline numbers in the Devpost text: figures come from {{summary.*}} tokens.
    if name == "devpost_main.md":
        assert "{{summary." in text
        assert not re.search(r"\b\d+(\.\d+)?\s?(ms|µs|us|microseconds|milliseconds)\b", text)


# --- second entry (sts-resmgr): every QNX output it quotes must come from the committed target transcript ---------
STS_QNX_QUOTES = [
    "id=1 pos=2048 speed=0 load=0 err=0x00",
    "id=1 pos=2088 speed=800 load=552 err=0x00",
    "6 servo(s) answered",
    "sts-rm: 6 servo(s) on /dev/ser2",
    "goal 2448 -> pos 2448 after 4 reads",
    "tx=11 rx=10 timeouts=0 retries=1 chk_errors=1 resync_bytes=0 stray=0",
    "cat: /dev/sts/servo3: Connection timed out",
    "servo_wave: GET_STATE: No such process",
    "target still answering",
]


def test_sts_entry_quotes_real_qnx_outputs():
    import json
    tr = json.loads((ROOT / "evidence/qnx/codelab-x86_64/transcript.json").read_text())
    assert tr["env"] == "QNX" and tr["arch"] == "x86_64"
    outs = "\n".join(st["out"] for st in tr["steps"])
    text = (DEVPOST / "sts_resmgr_devpost.md").read_text()
    video = (DEVPOST / "sts_resmgr_video.md").read_text()
    for q in STS_QNX_QUOTES:
        assert q in outs, f"not in the QNX transcript: {q}"
        assert q in text or q in video, f"sts texts no longer quote: {q}"
    # the qcc claim: both architectures, warnings as errors, in the captured build output
    for arch in ("gcc_ntox86_64", "gcc_ntoaarch64le"):
        assert f"qcc -V{arch} -O2 -Wall -Wextra -Werror" in tr["qcc_build_output"]
    # the host claim "14 PASS" is checked against a real run by test_codelab_host_checker_passes
    assert "14 PASS lines" in text and "ALL CHECKS PASSED" in text
    # honesty labels and placeholders
    assert "aarch64 build is cross-compiled only, not booted" in text
    # published 2026-12-13: the placeholders are filled with the public repo and the codelabs PR
    assert "https://github.com/ansleyneojingyi/sts-resmgr" in text and "https://github.com/qnx/codelabs/pull/" in text
    assert "{{STS_REPO_URL}}" not in text and "{{CODELAB_PR_URL}}" not in text
    assert not re.search(r"\b\d+(\.\d+)?\s?(ms|µs|us|microseconds|milliseconds)\b", text + video)
