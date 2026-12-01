"""FRONT: tests for render/web_assets.py (site data staging, GLB export, empty-evidence state)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import mujoco
import pytest

sys.path.insert(0, str(Path(__file__).parent))
if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parents[2]))
from front_toy_model import TOY_XML, write_toy_incident  # noqa: E402

from render.web_assets import collect_evidence, export_model, stage_verifier  # noqa: E402


def test_empty_evidence_yields_no_evidence_manifest(tmp_path):
    man = collect_evidence(tmp_path / "does-not-exist", tmp_path / "out", tmp_path / "render")
    assert man["evidence_present"] is False and man["incidents"] == []
    assert json.loads((tmp_path / "out" / "manifest.json").read_text())["evidence_present"] is False


def test_collect_evidence_copies_files_and_lists_incidents(tmp_path):
    ev = tmp_path / "evidence"
    write_toy_incident(ev, "toy-0001", frames=10, fork=4)
    (ev / "summary.json").write_text(json.dumps({"headline": []}))
    man = collect_evidence(ev, tmp_path / "out", tmp_path / "render")
    assert man["evidence_present"] and man["summary"] == "summary.json" and man["ci"] is None
    assert [i["id"] for i in man["incidents"]] == ["toy-0001"]
    item = man["incidents"][0]
    assert item["verdict"]["verdict"] == "JUSTIFIED" and "real.f32" in item["files"]
    for rel, meta in man["files"].items():
        assert (tmp_path / "out" / rel).stat().st_size == meta["bytes"]
    assert not man["fixture"]


def test_export_model_lists_bodies_and_flags(tmp_path):
    xml = tmp_path / "toy.xml"
    xml.write_text(TOY_XML)  # primitives only
    scene = export_model(xml, tmp_path / "model")
    assert {"link1", "link2", "gripper", "cube", "world"} <= set(scene["bodies"])
    assert scene["bodies"]["cube"]["free"] and not scene["bodies"]["base"]["dynamic"]


@pytest.mark.skipif(not (Path(__file__).resolve().parents[2] / "third_party/menagerie/robotstudio_so101/so101.xml").exists(),
                    reason="Menagerie SO-101 not fetched")
def test_export_so101_meshes_roundtrip(tmp_path):
    import trimesh
    from render.stage import MENAGERIE_SCENE
    scene = export_model(MENAGERIE_SCENE, tmp_path / "model")
    m = mujoco.MjModel.from_xml_path(str(MENAGERIE_SCENE))
    glbs = sorted((tmp_path / "model" / "meshes").glob("*.glb"))
    assert glbs
    for g in glbs:
        mid = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_MESH, g.stem)
        tm = trimesh.load(g, force="mesh", process=False)
        assert len(tm.faces) == m.mesh_facenum[mid]
    assert "Apache-2.0" in scene["licence"]


def test_stage_verifier_copies_devops_tools(tmp_path):
    got = stage_verifier(tmp_path)
    if not got:
        pytest.skip("tools/verify.py not present")
    assert "verify.py" in got and (tmp_path / "verify" / "tools" / "verify.py").exists()
