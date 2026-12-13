"""Prepare static data for the web site (web/public/generated/), run by `npm run prepare-data`.

1. model/   the plant's visual geometry for the three.js replay viewer:
            scene.json (bodies -> geoms with local pose, colour, primitive size or GLB mesh) and
            meshes/*.glb converted with trimesh from MuJoCo's compiled mesh buffers (which are the
            Menagerie SO-101 STL meshes, Apache-2.0; see web/NOTICE).
2. data/    a copy of evidence/ JSON + pose files, rendered media from build/render/<id>/, and a
            manifest.json the site loads first (directory listings do not exist on static hosts).
            Nothing is invented: absent evidence => manifest.evidence_present = false and the site
            shows its "no evidence yet" state.
3. data/qnx.json  QNX feature -> file:line table, from docs/requirements.yaml + QNX-EVIDENCE tags
            (same scanner as tools/judge_md.py, which produces docs/JUDGE.md), with each feature's on-target
            record from evidence/qnx/feature_evidence.json (the site's #/qnx page also reads that file directly).

Usage:  PYTHONPATH=. .venv/bin/python -m render.web_assets [--evidence DIR] [--out web/public/generated]
                                                            [--fixture]   (tests only: banner on every page)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import mujoco
import numpy as np

from render.stage import REPO, load_spec, resolve_model_path

GEOM_TYPES = {
    mujoco.mjtGeom.mjGEOM_PLANE: "plane", mujoco.mjtGeom.mjGEOM_SPHERE: "sphere",
    mujoco.mjtGeom.mjGEOM_CAPSULE: "capsule", mujoco.mjtGeom.mjGEOM_ELLIPSOID: "ellipsoid",
    mujoco.mjtGeom.mjGEOM_CYLINDER: "cylinder", mujoco.mjtGeom.mjGEOM_BOX: "box",
    mujoco.mjtGeom.mjGEOM_MESH: "mesh",
}
JSON_EXTS = {".json", ".jsonl"}
MAX_FILE = 50 * 1024 * 1024
VERIFY_TOOLS = ("__init__.py", "common.py", "verify.py", "sha256sums.py", "qnx_log_check.py")
MEDIA = ("overlay.mp4", "split.mp4", "hero.gif", "poster.png", "render.json")


def export_model(model_path, out: Path, body_names: list[str] | None = None) -> dict:
    """Write scene.json + meshes/*.glb for every visible geom (groups 0-2)."""
    import trimesh

    m = load_spec(model_path).compile()
    out.mkdir(parents=True, exist_ok=True)
    (out / "meshes").mkdir(exist_ok=True)
    mesh_files: dict[int, str] = {}
    bodies: dict[str, dict] = {}
    for g in range(m.ngeom):
        if m.geom_group[g] > 2 or m.geom_rgba[g, 3] == 0:
            continue
        t = GEOM_TYPES.get(int(m.geom_type[g]))
        if t is None:
            continue
        b = int(m.geom_bodyid[g])
        bname = m.body(b).name or "world"
        rgba = m.mat_rgba[m.geom_matid[g]] if m.geom_matid[g] >= 0 else m.geom_rgba[g]
        entry = {"type": t, "pos": m.geom_pos[g].round(7).tolist(), "quat": m.geom_quat[g].round(7).tolist(),
                 "size": m.geom_size[g].round(7).tolist(), "rgba": np.asarray(rgba).round(4).tolist()}
        if t == "mesh":
            mid = int(m.geom_dataid[g])
            if mid not in mesh_files:
                va, vn = m.mesh_vertadr[mid], m.mesh_vertnum[mid]
                fa, fn = m.mesh_faceadr[mid], m.mesh_facenum[mid]
                tm = trimesh.Trimesh(vertices=m.mesh_vert[va:va + vn].astype(np.float32),
                                     faces=m.mesh_face[fa:fa + fn], process=False)
                name = (m.mesh(mid).name or f"mesh{mid}") + ".glb"
                tm.export(out / "meshes" / name)
                mesh_files[mid] = name
            entry["mesh"] = "meshes/" + mesh_files[mid]
        dyn = b != 0 and m.body_weldid[b] != 0
        free = any(m.jnt_type[j] == mujoco.mjtJoint.mjJNT_FREE for j in range(m.njnt) if m.jnt_bodyid[j] == b)
        bodies.setdefault(bname, {"dynamic": bool(dyn), "free": bool(free),
                                  "mocap": bool(b and m.body_mocapid[b] >= 0), "geoms": []})["geoms"].append(entry)
    scene = {"source": str(model_path) if str(model_path).startswith("sim.") else
             str(Path(model_path).resolve().relative_to(REPO)) if Path(model_path).resolve().is_relative_to(REPO)
             else Path(model_path).name,
             "licence": "Meshes: MuJoCo Menagerie robotstudio_so101, Apache-2.0 (see web/NOTICE)",
             "bodies": bodies, "recorded_bodies": body_names}
    (out / "scene.json").write_text(json.dumps(scene, separators=(",", ":")))
    return scene


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def collect_evidence(ev: Path, out: Path, render_dir: Path, fixture: bool = False) -> dict:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    manifest: dict = {"schema": "lockstep/site-manifest/v1", "fixture": fixture, "evidence_present": False,
                      "files": {}, "incidents": [], "env_note": "All results are SIMULATION unless labelled [QNX]."}
    if not ev.exists():
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
        return manifest
    copied = 0
    for p in sorted(ev.rglob("*")):
        if not p.is_file() or p.name.startswith("."):
            continue
        rel = p.relative_to(ev)
        if p.stat().st_size <= MAX_FILE:  # copy everything: /verify re-hashes against SHA256SUMS
            _copy(p, out / rel)
            manifest["files"][rel.as_posix()] = {"sha256": _sha(p), "bytes": p.stat().st_size}
            copied += 1
    manifest["evidence_present"] = copied > 0
    for key, rel in (("summary", "summary.json"), ("ci", "ci/v1_vs_v2.json"), ("detectors", "detectors.json"),
                     ("faults", "faults/fault_matrix.json"), ("bodies", "bodies.json")):
        manifest[key] = rel if (ev / rel).exists() else None
    inc_root = ev / "incidents"
    for d in sorted(inc_root.glob("*")) if inc_root.exists() else []:
        if not d.is_dir():
            continue
        item: dict = {"id": d.name, "files": sorted(f.name for f in d.iterdir() if f.is_file())}
        for jf in ("card.json", "verdict.json"):
            if (d / jf).exists():
                try:
                    item[jf[:-5]] = json.loads((d / jf).read_text())
                except json.JSONDecodeError:
                    item[jf[:-5]] = None
        media = {}
        rd = render_dir / d.name
        for f in MEDIA:
            if (rd / f).exists():
                _copy(rd / f, out / "media" / d.name / f)
                media[f.split(".")[0] if f != "render.json" else "render"] = f"media/{d.name}/{f}"
        item["media"] = media
        manifest["incidents"].append(item)
    qnx_root = ev / "qnx"
    manifest["qnx_runs"] = sorted(p.name for p in qnx_root.iterdir() if p.is_dir()) if qnx_root.exists() else []
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def qnx_table(out: Path) -> dict:
    """Feature -> file:line rows using DEVOPS's scanner (tools/judge_md.py)."""
    try:
        import yaml
        from tools import judge_md
        spec = yaml.safe_load((REPO / "docs" / "requirements.yaml").read_text())
        feats, _ = judge_md.scan_sources(REPO)
    except Exception as e:  # requirements/tools not present yet
        data = {"available": False, "error": f"{type(e).__name__}: {e}", "features": []}
        (out / "qnx.json").write_text(json.dumps(data, indent=1))
        return data
    qnx_files = sorted(p.relative_to(REPO).as_posix() for p in (REPO / "evidence" / "qnx").rglob("*") if p.is_file()) \
        if (REPO / "evidence" / "qnx").exists() else []
    import fnmatch
    # On-target status per feature is owned by qnx/feature_evidence.py (computed from the lane logs); the site and
    # docs/JUDGE.md both read it, so they cannot disagree. The glob list below is kept as supporting files only.
    fe_path = REPO / "evidence" / "qnx" / "feature_evidence.json"
    fe = json.loads(fe_path.read_text()).get("features", {}) if fe_path.exists() else {}
    reqs = spec.get("requirements", [])
    rows = []
    for f in spec.get("features", []):
        rq = [r for r in reqs if f["id"] in r.get("features", [])]
        shown = sorted({q for r in rq for g in r.get("qnx_evidence", []) for q in qnx_files if fnmatch.fnmatch(q, g)})
        rows.append({"id": f["id"], "title": f["title"], "criteria": f.get("criteria", []),
                     "locations": [{"file": a, "line": b, "note": t} for a, b, t in feats.get(f["id"], [])],
                     "requirements": [r["id"] for r in rq], "qnx_evidence": shown,
                     "on_target": fe.get(f["id"])})
    data = {"available": True, "features": rows,
            "note": "Locations are QNX-EVIDENCE:Fnn tags found in source; empty = not implemented/tagged yet."}
    (out / "qnx.json").write_text(json.dumps(data, indent=1))
    return data


def stage_verifier(out: Path) -> list[str]:
    """Copy DEVOPS's stdlib-only verifier so /verify can run it in Pyodide, unmodified."""
    dst = out / "verify" / "tools"
    if dst.parent.exists():
        shutil.rmtree(dst.parent)
    dst.mkdir(parents=True)
    got = []
    for f in VERIFY_TOOLS:
        src = REPO / "tools" / f
        if src.exists():
            shutil.copy2(src, dst / f)
            got.append(f)
    (dst.parent / "index.json").write_text(json.dumps({"tools": got}))
    return got


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--evidence", default=str(REPO / "evidence"))
    ap.add_argument("--render-dir", default=str(REPO / "build" / "render"))
    ap.add_argument("--out", default=str(REPO / "web" / "public" / "generated"))
    ap.add_argument("--model", default=None)
    ap.add_argument("--fixture", action="store_true", help="mark site data as TEST FIXTURE (tests only)")
    a = ap.parse_args(argv)
    out = Path(a.out)
    ev = Path(a.evidence)
    data_dir = out / "data"
    man = collect_evidence(ev, data_dir, Path(a.render_dir), fixture=a.fixture)
    bodies = json.loads((ev / "bodies.json").read_text()) if (ev / "bodies.json").exists() else None
    model_path = resolve_model_path(a.model, ev)
    scene = export_model(model_path, out / "model", bodies)
    q = qnx_table(data_dir)
    vt = stage_verifier(out)
    n_mesh = len(list((out / "model" / "meshes").glob("*.glb")))
    print(f"[web_assets] evidence_present={man['evidence_present']} incidents={len(man['incidents'])} "
          f"files={len(man['files'])} fixture={a.fixture}")
    print(f"[web_assets] model from {scene['source']}: {len(scene['bodies'])} bodies, {n_mesh} GLB meshes")
    print(f"[web_assets] verifier staged: {vt}")
    print(f"[web_assets] qnx table: available={q['available']} features={len(q['features'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
