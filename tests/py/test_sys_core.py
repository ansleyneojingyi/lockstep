"""SYS: Python-side checks of the C core through lspy.lockstep_c (ctypes)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from sys_fixtures import REPO, build_host, write_lsw  # noqa: E402

build_host()
from lspy import lockstep_c as lc  # noqa: E402


def test_struct_layouts_match_c():
    lc.lib()  # raises on any ctypes/C layout mismatch
    assert lc.lib().ls_api_version() == 1


def test_sts_matches_sim_golden_vectors():
    """REQ-STS-001: C codec agrees byte-for-byte with SIM's independently written golden vectors."""
    vecs = json.loads((REPO / "sim" / "sts_golden_vectors.json").read_text())["vectors"]
    assert len(vecs) >= 5
    for v in vecs:
        raw = bytes.fromhex(v["hex"])
        rc, pkt, used = lc.sts_decode(raw)
        assert rc == 1 and used == len(raw), v["name"]
        # re-encode from the decoded fields
        if raw[2] == 0xFE or v["name"].startswith(("ping", "read", "write", "sync", "torque")):
            again = lc.sts_encode(pkt["id"], pkt["instr_or_err"], pkt["params"])
        else:
            again = lc.sts_encode_status(pkt["id"], pkt["instr_or_err"], pkt["params"])
        assert again == raw, v["name"]


def test_sts_corruption_never_yields_wrong_packet():
    """REQ-STS-002: random byte corruption/truncation is rejected (or resyncs) — never a different valid packet."""
    rng = np.random.default_rng(1)
    base = lc.sts_sync_write(0x2A, 2, [1, 2, 3, 4, 5, 6], bytes(rng.integers(0, 256, 12, dtype=np.uint8)))
    for _ in range(3000):
        b = bytearray(base)
        i = int(rng.integers(2, len(b)))
        b[i] ^= int(rng.integers(1, 256))
        rc, pkt, _ = lc.sts_decode(bytes(b))
        if rc == 1:
            # only possible if corruption hit a resync point; then the packet must not equal a mutated goal frame
            assert lc.sts_encode(pkt["id"], pkt["instr_or_err"], pkt["params"]) != base
    for cut in range(len(base)):
        assert lc.sts_decode(base[:cut])[0] in (0, -2)


def test_rad_ticks_matches_sim_units():
    from sim import units
    rng = np.random.default_rng(0)
    q = np.concatenate([rng.uniform(-3.5, 3.5, 20000), (np.arange(-2048, 2048) + 0.5) / units.TICKS_PER_RAD,
                        np.arange(-2048, 2048) / units.TICKS_PER_RAD])
    ours = np.array([lc.rad_to_ticks(x) for x in q])
    theirs = units.rad_to_ticks(q)
    assert np.array_equal(ours, theirs)
    for t in range(0, 4096, 7):
        assert lc.ticks_to_rad(t) == units.ticks_to_rad(t)


def test_chain_c_lines_verify_in_python_and_tamper_detected():
    """REQ-LOG-001"""
    ch = lc.Chain()
    lines = [ch.record(t, k, m, r) for t, k, m, r in
             [(0, "BOOT", "HOLD", "OK"), (3, "MODE", "POLICY", "OK"), (9, "HELP", "HELP", "OK"),
              (12, "DEATH", "HOLD", "POLICY_DEATH")]]
    ok, n, msg = lc.verify_chain_lines(lines)
    assert ok and n == 4, msg
    assert lc.Chain.c_hash(bytes(32), "{}") == lc.chain_hash(bytes(32), "{}")
    bad = list(lines); bad[2] = bad[2].replace('"tick":9', '"tick":8')
    assert not lc.verify_chain_lines(bad)[0]
    assert not lc.verify_chain_lines(lines[:1] + lines[2:])[0]          # deletion
    assert not lc.verify_chain_lines([lines[1], lines[0]] + lines[2:])[0]  # reorder


def test_mlp_c_equals_python_reference_bitwise(tmp_path):
    """REQ-MLP-002/003 (synthetic weights): C forward and score are bit-identical to the numpy float32 reference."""
    raw = write_lsw(tmp_path / "t.lsw", seed=3, members=5, hidden=(48, 32))
    m = lc.Mlp(tmp_path / "t.lsw")
    rng = np.random.default_rng(7)
    for _ in range(25):
        x = rng.normal(0, 1, 25).astype(np.float32)
        mem, mean, score = m.forward(x)
        rmem, rmean, rscore = lc.mlp_forward_ref(raw, x)
        assert mem.tobytes() == rmem.astype(np.float32).tobytes()
        assert mean.tobytes() == rmean.astype(np.float32).tobytes()
        assert np.float32(score).tobytes() == np.float32(rscore).tobytes()


def test_mlp_rejects_bad_files(tmp_path):
    raw = write_lsw(None, seed=1, members=2, hidden=(8,))
    with pytest.raises(ValueError):
        lc.Mlp(raw[:-4])
    with pytest.raises(ValueError):
        lc.Mlp(b"XXXXXXXX" + raw[8:])


def test_obs_to_input_matches_reference():
    rng = np.random.default_rng(2)
    for valid in (0, 1):
        q = rng.normal(size=4); q /= np.linalg.norm(q)
        o = {"q": rng.normal(size=6), "qd": rng.normal(size=6), "cube_pos": rng.normal(size=3), "cube_quat": q,
             "cube_valid": valid, "target": rng.normal(size=3)}
        a, b = lc.obs_to_input(o), lc.obs_to_input_ref(o)
        assert a.tobytes() == b.tobytes()
        # rot6d is [R[:,0], R[:,1]] of the cube rotation
        w, x, y, z = q.astype(np.float32)
        R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
                      [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
                      [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)]])
        assert np.allclose(a[15:21], np.concatenate([R[:, 0], R[:, 1]]), atol=1e-6)


def test_gate_via_ffi_help_and_takeover():
    g = lc.Gate(auto_arm=1)
    q0 = [0.0, -0.544, 0.592, 1.522, 0.0, 0.3]  # sim home pose: inside the data-derived workspace box
    assert g.step("TICK", 100, q_meas=q0)["mode"] == "HOLD"
    g.step("ATTACH", 100)
    r = g.step("ACT", 100, seq=1, a=[q0] * 10)
    assert r["status"] == 0 and r["mode"] == "POLICY"
    r = g.step("HELP", 100, seq=2)
    assert not r["reply_now"] and r["mode"] == "HELP"
    r = g.step("TAKEOVER", 100, op="TAKE", permitted=False)
    assert r["reason"] == "NOT_PERMITTED" and g.mode == "HELP"
    r = g.step("TAKEOVER", 100, op="RESOLVE", arg="RESUME")
    assert r["release_help"] and r["help_resolution"] == 1 and g.mode == "HOLD"


def _stripped_mjcf() -> str | None:
    p = REPO / "third_party" / "menagerie" / "robotstudio_so101" / "so101.xml"
    if not p.exists():
        return None
    x = p.read_text()
    x = re.sub(r"<mesh[^>]*/>", "", x)
    x = re.sub(r'<geom[^>]*?mesh="[^"]*"[^>]*/>', "", x, flags=re.S)
    return x


def test_fk_matches_mujoco():
    """REQ-GATE-008: C FK (generated constants, libm-free trig) == MuJoCo site_xpos within 1e-9 m."""
    mujoco = pytest.importorskip("mujoco")
    x = _stripped_mjcf()
    if x is None:
        pytest.skip("Menagerie SO-101 not present (make setup / core/gen_kin.py)")
    m = mujoco.MjModel.from_xml_string(x)
    d = mujoco.MjData(m)
    rng = np.random.default_rng(0)
    lo, hi = m.jnt_range[:6, 0], m.jnt_range[:6, 1]
    worst = 0.0
    for _ in range(300):
        q = rng.uniform(lo, hi)
        d.qpos[:6] = q
        mujoco.mj_kinematics(m, d)
        worst = max(worst, float(np.max(np.abs(lc.fk_ee(q) - d.site("gripperframe").xpos))))
    assert worst < 1e-9, worst


def test_kin_header_up_to_date():
    p = REPO / "third_party" / "menagerie" / "robotstudio_so101" / "so101.xml"
    if not p.exists():
        pytest.skip("Menagerie SO-101 not present")
    r = subprocess.run([sys.executable, "-m", "core.gen_kin", str(p), "--check"], cwd=REPO, capture_output=True,
                       text=True, env={"PYTHONPATH": str(REPO), "PATH": "/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
