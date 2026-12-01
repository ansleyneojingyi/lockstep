"""Bus emulator over real TCP sockets: framing, tick protocol, torque, byte-level faults, control channel."""
import json
import socket
import struct

import numpy as np
import pytest

from sim import sts, units
from sim.bus_client import SERVO_IDS, BusClient
from sim.bus_emulator import BusEmulator
from sim.oracle import Oracle


class Ctl:
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.f = self.s.makefile("rw")

    def __call__(self, **req):
        self.f.write(json.dumps(req) + "\n")
        self.f.flush()
        return json.loads(self.f.readline())

    def close(self):
        self.s.close()


@pytest.fixture()
def emu():
    e = BusEmulator(seed=3, port=0, ctl_port=0)
    bp, cp = e.start()
    cl, ctl = BusClient(port=bp, timeout=1.0), Ctl(cp)
    yield e, cl, ctl
    cl.close()
    ctl.close()
    e.stop()


def test_ping_and_model_number(emu):
    e, cl, ctl = emu
    for sid in [*SERVO_IDS, sts.TRACKER_ID, sts.TARGET_ID]:
        r = cl.transact(sts.ping(sid), 1)
        assert len(r) == 1 and r[0].sid == sid and r[0].instr == 0 and r[0].params == b""
    assert cl.transact(sts.ping(0x10), 1, timeout=0.2) == []  # unknown id: silence
    r = cl.transact(sts.read(1, sts.REG_MODEL_NUMBER, 2), 1)
    assert struct.unpack("<H", r[0].params)[0] == 777


def test_tick_protocol_and_physics_advance(emu):
    e, cl, ctl = emu
    assert ctl(op="state")["tick"] == 0
    s = cl.read_state()
    assert sorted(s["q"]) == SERVO_IDS and s["tracker"]["valid"] == 1
    env_q = e.env.obs()["q"]
    q = np.array([s["q"][i] for i in SERVO_IDS])
    assert np.max(np.abs(q - env_q)) <= 0.5 * units.RAD_PER_TICK + 1e-12
    assert np.allclose(s["target"], e.env.target, atol=1e-6)
    assert np.allclose(s["tracker"]["pos"], e.env.tracker["pos"], atol=1e-6)
    # reads and non-goal writes do not advance time
    cl.transact(sts.read(1, sts.REG_PRESENT_POSITION, 2), 1)
    cl.send(sts.sync_write(sts.REG_ACCEL, 1, [(i, b"\x00") for i in SERVO_IDS]))
    cl.sync()
    assert ctl(op="state")["tick"] == 0
    goal = q.copy()
    goal[0] += 0.2
    for _ in range(10):
        cl.read_state()
        cl.write_goals(goal)
    cl.sync()
    st = ctl(op="state")
    assert st["tick"] == 10
    assert abs(st["qpos"][0] - goal[0]) < 0.02
    s = cl.read_state()
    assert abs(s["q"][1] - goal[0]) < 0.02


def test_oracle_closed_loop_over_socket(emu):
    e, cl, ctl = emu
    orc = Oracle(e.env)
    for t in range(150):
        s = cl.read_state()
        obs = {"tick": t, "q": np.array([s["q"][i] for i in SERVO_IDS]), "cube_pos": s["tracker"]["pos"],
               "cube_quat": s["tracker"]["quat"], "cube_valid": s["tracker"]["valid"], "target": s["target"]}
        cl.write_goals(orc.act(obs))
    cl.sync()
    rep = ctl(op="success")
    assert rep["ok"] and rep["success"], rep
    st = ctl(op="stats")
    assert st["ticks_advanced"] == 150 and st["rx_bad_chk"] == 0


def test_torque_off_over_bus(emu):
    e, cl, ctl = emu
    q0 = cl.read_state()["q"]
    for sid in SERVO_IDS:
        r = cl.set_torque(sid, False)
        assert r and r[0].sid == sid
    assert struct.unpack("<B", cl.transact(sts.read(2, sts.REG_TORQUE_ENABLE, 1), 1)[0].params)[0] == 0
    for _ in range(20):
        cl.read_state()
        cl.write_goals([q0[i] for i in SERVO_IDS])  # ignored while torque is off
    q1 = cl.read_state()["q"]
    assert max(abs(q1[i] - q0[i]) for i in (2, 3, 4)) > 0.1
    load = cl.read_state()["load"]
    assert all(v == 0 for v in load.values())


def test_byte_level_faults(emu):
    e, cl, ctl = emu
    assert ctl(op="fault", kind="corrupt_chk", n=1)["ok"]
    cl.send(sts.ping(1))
    cl.send(sts.ping(2))
    r = cl.recv_packets(2, timeout=0.5)
    assert [p.sid for p in r] == [2] and cl.dec.n_bad_chk == 1
    assert ctl(op="fault", kind="drop_bytes", n=3)["ok"]
    r = cl.transact(sts.ping(3), 1, timeout=0.3)
    assert r == []  # 3 of 6 bytes dropped -> incomplete frame
    cl.dec = sts.Decoder()  # robot-side resync
    assert len(cl.transact(sts.ping(3), 1)) == 1
    assert ctl(op="fault", kind="servo_no_reply", id=4, ticks=2)["ok"]
    r = cl.transact(sts.sync_read(sts.REG_PRESENT_POSITION, 6, SERVO_IDS), 6, timeout=0.3)
    assert sorted(p.sid for p in r) == [1, 2, 3, 5, 6]
    assert ctl(op="fault", kind="tracker_invalid", ticks=1)["ok"]
    r = cl.transact(sts.read(sts.TRACKER_ID, 0, 22), 1)
    assert sts.unpack_tracker(r[0].params)["valid"] == 0
    assert ctl(op="fault", kind="tracker_dropout", ticks=1)["ok"]
    assert cl.transact(sts.read(sts.TRACKER_ID, 0, 22), 1, timeout=0.3) == []
    cl.write_goals(e.env.obs()["q"])
    cl.sync()  # one tick later both faults have expired
    r = cl.transact(sts.read(sts.TRACKER_ID, 0, 22), 1)
    assert sts.unpack_tracker(r[0].params)["valid"] == 1
    st = ctl(op="stats")
    assert st["tx_corrupted"] == 1 and st["tx_dropped_bytes"] == 3


def test_garbage_and_bad_checksum_from_robot(emu):
    e, cl, ctl = emu
    bad = bytearray(sts.ping(1))
    bad[-1] ^= 0x55
    r = cl.transact(b"\x00\x42\xff" + bytes(bad) + sts.ping(5), 2, timeout=0.5)
    assert [p.sid for p in r] == [5]
    st = ctl(op="stats")
    assert st["rx_bad_chk"] == 1 and st["rx_garbage"] >= 2


def test_control_snapshot_restore_replay(emu, tmp_path):
    e, cl, ctl = emu
    orc = Oracle(e.env)

    def run(n, t0):
        goals, poses = [], []
        for t in range(n):
            s = cl.read_state()
            obs = {"tick": t0 + t, "q": np.array([s["q"][i] for i in SERVO_IDS]), "cube_pos": s["tracker"]["pos"],
                   "cube_quat": s["tracker"]["quat"], "cube_valid": s["tracker"]["valid"], "target": s["target"]}
            g = orc.act(obs)
            goals.append(g)
            cl.write_goals(g)
        cl.sync()
        return goals

    run(20, 0)
    snap = ctl(op="snapshot")
    assert snap["ok"] and snap["tick"] == 20
    ostate = orc.state()
    assert ctl(op="perturb", kind="push", target="cube", force=[0, 0.2, 0], duration_ticks=2)["ok"]
    assert ctl(op="record", path=str(tmp_path / "a.f32"))["ok"]
    run(30, 20)
    rec = ctl(op="stop_record")
    assert rec["frames"] == 31
    a = ctl(op="state")
    assert ctl(op="restore", id=snap["id"])["ok"]
    assert ctl(op="state")["tick"] == 20
    orc.set_state(ostate)
    assert ctl(op="perturb", kind="push", target="cube", force=[0, 0.2, 0], duration_ticks=2)["ok"]
    assert ctl(op="record", path=str(tmp_path / "b.f32"))["ok"]
    run(30, 20)
    ctl(op="stop_record")
    b = ctl(op="state")
    assert a["qpos"] == b["qpos"] and a["qvel"] == b["qvel"]
    assert (tmp_path / "a.f32").read_bytes() == (tmp_path / "b.f32").read_bytes()
    assert ctl(op="restore", id=12345)["ok"] is False
    assert ctl(op="bogus")["ok"] is False


def test_reset_with_card(emu):
    e, cl, ctl = emu
    card = {"sim": {"seed": 77, "init": {"target": [0.2, -0.12]}}}
    r = ctl(op="reset", seed=77, card=card)
    assert r["ok"] and r["tick"] == 0 and abs(r["init"]["target"][1] + 0.12) < 1e-12
    s = cl.read_state()
    assert np.allclose(s["target"], [0.2, -0.12, 0.0], atol=1e-6)


@pytest.mark.skipif(__import__("shutil").which("qemu-system-aarch64") is None, reason="qemu not installed")
def test_qemu_chardev_client_connects():
    """QEMU (no guest, paused with -S) connects to the bus port as a chardev socket client."""
    import subprocess
    import time
    e = BusEmulator(seed=0, port=0, ctl_port=0)
    bp, _ = e.start()
    p = subprocess.Popen(["qemu-system-aarch64", "-M", "virt", "-cpu", "cortex-a57", "-display", "none", "-S",
                          "-monitor", "none", "-chardev", f"socket,id=ser0,host=127.0.0.1,port={bp}",
                          "-serial", "chardev:ser0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        t0 = time.monotonic()
        while e.stats["bus_clients"] < 1 and time.monotonic() - t0 < 10:
            time.sleep(0.1)
        assert e.stats["bus_clients"] == 1 and p.poll() is None
    finally:
        p.terminate()
        p.wait(timeout=10)
        e.stop()
