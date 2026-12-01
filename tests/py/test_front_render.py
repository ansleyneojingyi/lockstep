"""FRONT: tests for render/ (pose-replay offscreen renderer, incident IO, MP4/GIF output)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import imageio.v2 as imageio
import mujoco
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent))
# repo root appended (not prepended): the repo's py/ package would otherwise shadow pytest's `py`.
if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parents[2]))
from front_toy_model import BODIES, TOY_XML, simulate, write_toy_incident  # noqa: E402

from render.incident import render_incident  # noqa: E402
from render.incident_io import load_incident, load_poses  # noqa: E402
from render.replay import PoseBinder, ReplayRenderer, auto_camera, quat_to_mat  # noqa: E402
from render.stage import MENAGERIE_SCENE, load_stage_model_from_string  # noqa: E402


def test_quat_to_mat_matches_mujoco():
    rng = np.random.default_rng(0)
    q = rng.normal(size=(50, 4))
    q /= np.linalg.norm(q, axis=1, keepdims=True)
    for qi, R in zip(q, quat_to_mat(q)):
        ref = np.zeros(9)
        mujoco.mju_quat2Mat(ref, qi)
        np.testing.assert_allclose(R.ravel(), ref, atol=1e-12)


def _binder_matches_forward(m: mujoco.MjModel, seed: int):
    rng = np.random.default_rng(seed)
    d = mujoco.MjData(m)
    lo, hi = m.jnt_range[:, 0], m.jnt_range[:, 1]
    for j in range(m.njnt):
        if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE:
            a, b = (lo[j], hi[j]) if m.jnt_limited[j] else (-np.pi, np.pi)
            d.qpos[m.jnt_qposadr[j]] = rng.uniform(a, b)
    mujoco.mj_forward(m, d)
    names = [m.body(i).name for i in range(1, m.nbody)]
    poses = np.concatenate([d.xpos[1:], d.xquat[1:]], axis=1)
    b = PoseBinder(m, names)
    d2 = b.new_data()
    b.apply(d2, poses)
    np.testing.assert_allclose(d2.geom_xpos, d.geom_xpos, atol=1e-9)
    np.testing.assert_allclose(d2.geom_xmat, d.geom_xmat, atol=1e-9)
    np.testing.assert_allclose(d2.site_xpos, d.site_xpos, atol=1e-9)


def test_binder_reproduces_forward_kinematics_toy():
    _binder_matches_forward(mujoco.MjModel.from_xml_string(TOY_XML), 1)


@pytest.mark.skipif(not MENAGERIE_SCENE.exists(), reason="Menagerie SO-101 not fetched (make setup)")
def test_binder_reproduces_forward_kinematics_so101():
    for s in range(3):
        _binder_matches_forward(mujoco.MjModel.from_xml_path(str(MENAGERIE_SCENE)), s)


def test_pose_replay_pixels_equal_simulated_render():
    """Rendering from recorded poses must equal rendering the simulated state itself."""
    m = load_stage_model_from_string(TOY_XML, 160, 120)
    d = mujoco.MjData(m)
    d.qpos[:3] = [0.4, -0.5, 0.3]
    mujoco.mj_forward(m, d)
    poses = np.concatenate([d.xpos, d.xquat], axis=1)[1:]
    names = [m.body(i).name for i in range(1, m.nbody)]
    cam = auto_camera(poses[None])
    rr = ReplayRenderer(m, names, 160, 120, cam, recolor=False)
    a = rr.render(poses)
    ref = mujoco.Renderer(m, 120, 160)
    ref.update_scene(d, camera=cam.to_mjv(), scene_option=rr.opt)
    b = ref.render()
    rr.close()
    ref.close()
    assert np.array_equal(a, b)


def test_ghost_overlay_changes_pixels_only_where_diverged():
    m = load_stage_model_from_string(TOY_XML, 160, 120)
    real = simulate(lambda f: [0.5, -0.5, 0.2], 5)
    ghost = simulate(lambda f: [-0.8, 0.4, -0.6], 5)
    cam = auto_camera(real, ghost)
    rr = ReplayRenderer(m, BODIES, 160, 120, cam)
    rr.render(real[-1])                           # warm-up: first frame initialises shadow maps
    plain = rr.render(real[-1])
    same = rr.render(real[-1], real[-1])          # coincident ghost is hidden -> identical image
    diverged = rr.render(real[-1], ghost[-1])
    rr.close()
    assert np.array_equal(plain, same)
    assert np.abs(plain.astype(int) - diverged.astype(int)).sum() > 1000


def test_load_poses_validation(tmp_path):
    p = tmp_path / "x.f32"
    np.zeros(13, "<f4").tofile(p)
    with pytest.raises(ValueError):
        load_poses(p, 2)
    np.zeros(14, "<f4").tofile(p)  # right size but zero quaternions
    with pytest.raises(ValueError, match="unit"):
        load_poses(p, 2)


def test_load_incident_aligns_ghost_that_starts_at_fork(tmp_path):
    inc = load_incident(write_toy_incident(tmp_path, frames=40, fork=20))
    assert inc.real.shape == inc.ghost.shape == (40, len(BODIES), 7)
    np.testing.assert_array_equal(inc.ghost[:20], inc.real[:20])
    assert inc.fork_frame == 20 and inc.verdict_label == "JUSTIFIED"
    assert [t for _, t, _ in inc.event_frames()] == ["HELP", "TAKEOVER", "FORK", "RESUME"]


def test_render_incident_writes_mp4_gif_poster(tmp_path):
    inc_dir = write_toy_incident(tmp_path, frames=30, fork=12)
    xml = tmp_path / "toy.xml"
    xml.write_text(TOY_XML)
    inc = load_incident(inc_dir)
    out = tmp_path / "out"
    paths = render_incident(inc, out, model_path=xml, width=320, height=184)
    for k in ("overlay", "split", "gif", "poster"):
        assert Path(paths[k]).stat().st_size > 1000, k
    from render.incident import TAIL_FRAMES
    n = sum(1 for _ in imageio.get_reader(paths["overlay"]))
    assert n == 30 + TAIL_FRAMES
    meta = json.loads((out / "render.json").read_text())
    assert meta["frames"] == 30 and meta["fork_frame"] == 12 and meta["bodies_missing_in_model"] == []
    assert not any(k in json.dumps(meta) for k in ("seconds", "_ms", "latency"))
