"""`make recgate` on a fresh clone: the help_train cache (build/evalx/helpdata/<model>_train.pkl) is a build artefact,
so evalx.recgate.train_eps must create it (via evalx.helpdata) instead of crashing on a missing file."""
from __future__ import annotations

import pickle

from evalx import helpdata, recgate


def test_train_eps_builds_missing_train_cache(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(helpdata, "path_for", lambda art, split, out=None: tmp_path / "helpdata" / f"m_{split}.pkl")
    monkeypatch.setattr(helpdata, "load_prereg", lambda: {})

    def fake_collect(art, prereg, split, workers=None, sizes=None):
        calls.append(split)
        return [{"split": split, "success": True}]

    monkeypatch.setattr(helpdata, "collect", fake_collect)
    # train2 is written by `recgate collect --split train2` (its own cached step); stand it in here
    (tmp_path / "helpdata").mkdir(parents=True)
    (tmp_path / "helpdata" / "m_train2.pkl").write_bytes(pickle.dumps([{"split": "train2", "success": False}]))
    assert not (tmp_path / "helpdata" / "m_train.pkl").exists()

    eps = recgate.train_eps()

    assert calls == ["train"]
    assert (tmp_path / "helpdata" / "m_train.pkl").exists()
    assert [e["split"] for e in eps] == ["train", "train2"]
