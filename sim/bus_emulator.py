"""Feetech STS bus emulator (TCP 127.0.0.1:5555) + JSON-lines control side-channel (TCP 127.0.0.1:5556).

CONTRACTS §2/§3. The emulator is the TCP *server*; the robot side (host-shim rt-core, a test, or QEMU's
`-chardev socket,id=ser0,host=127.0.0.1,port=5555 -serial chardev:ser0` client) connects and speaks raw
bytes. One bus client at a time; a new connection is accepted after the previous one closes.

Physics advances by exactly ONE control tick (25 x 2 ms) when a SYNC_WRITE to GOAL_POSITION (0x2A) is
received. Everything else (PING/READ/WRITE/SYNC_READ, torque writes) does not advance time.

Devices: servos 1..6 (STS3215 register subset, see sim/sts.py), pose tracker 0x20 (READ 0x00 len 22),
target marker 0x21 (READ 0x00 len 12).

Byte-level faults (set through the control channel or env.apply_fault): `drop_bytes {n}` drops the next n
bytes the emulator would send; `corrupt_chk {n}` flips the CHK byte of the next n status packets;
`servo_no_reply {id, ticks}` suppresses replies of that servo; `tracker_dropout {ticks}` suppresses replies
of the tracker. Torque enable = 0 on a servo disables its MuJoCo actuator (passive joint).

Run:  PYTHONPATH=. .venv/bin/python -m sim.bus_emulator [--seed 0] [--card cards/x.json] [--port 5555 --ctl-port 5556]
"""
from __future__ import annotations

import argparse
import json
import socket
import struct
import sys
import threading
from typing import Any

import numpy as np

from sim import sts, units
from sim.env import NJ, So101Env

SERVO_IDS = tuple(range(1, NJ + 1))
PROTOCOL_VERSION = "lockstep-sts-emu/1"


def _jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, (np.bool_,)):
        return bool(x)
    return x


class BusEmulator:
    def __init__(self, seed: int = 0, card: dict | None = None, host: str = "127.0.0.1",
                 port: int = 5555, ctl_port: int = 5556):
        self.env = So101Env(seed=seed, card=card)
        self.lock = threading.RLock()
        self.host, self.port, self.ctl_port = host, port, ctl_port
        self.regs = {sid: bytearray(256) for sid in SERVO_IDS}
        self.snapshots: dict[int, dict] = {}
        self._next_snap = 1
        self.stats = {"rx_packets": 0, "rx_bad_chk": 0, "rx_garbage": 0, "tx_packets": 0, "tx_dropped_bytes": 0,
                      "tx_corrupted": 0, "ticks_advanced": 0, "unknown_instr": 0, "bus_clients": 0}
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._socks: list[socket.socket] = []
        self._init_regs()

    # ------------------------------------------------------------------ registers
    def _init_regs(self) -> None:
        env = self.env
        lo = units.rad_to_ticks(env.ctrlrange[:, 0])
        hi = units.rad_to_ticks(env.ctrlrange[:, 1])
        for i, sid in enumerate(SERVO_IDS):
            r = self.regs[sid]
            r[:] = bytes(256)
            r[sts.REG_MODEL_NUMBER:sts.REG_MODEL_NUMBER + 2] = sts.u16(sts.STS3215_MODEL)
            r[sts.REG_ID] = sid
            r[sts.REG_BAUD] = 0  # 1 Mbps
            r[sts.REG_MIN_POS:sts.REG_MIN_POS + 2] = sts.u16(lo[i])
            r[sts.REG_MAX_POS:sts.REG_MAX_POS + 2] = sts.u16(hi[i])
            r[sts.REG_PRESENT_VOLTAGE] = 120
            r[sts.REG_PRESENT_TEMP] = 30
        self._sync_regs_from_env()

    def _sync_regs_from_env(self) -> None:
        """Goal/torque registers mirror env.ctrl/env.torque (after reset/restore)."""
        env = self.env
        goals = units.rad_to_ticks(env.d.ctrl[:NJ])
        for i, sid in enumerate(SERVO_IDS):
            self.regs[sid][sts.REG_GOAL_POSITION:sts.REG_GOAL_POSITION + 2] = sts.u16(goals[i])
            self.regs[sid][sts.REG_TORQUE_ENABLE] = 1 if env.torque[i] else 0

    def _refresh_present(self, sid: int) -> None:
        env = self.env
        i = sid - 1
        q = env.q_reported[i]
        qd = env.d.qvel[i]
        force = env.d.actuator_force[i] if env.torque[i] else 0.0
        r = self.regs[sid]
        r[sts.REG_PRESENT_POSITION:sts.REG_PRESENT_POSITION + 2] = sts.u16(units.rad_to_ticks(q))
        r[sts.REG_PRESENT_SPEED:sts.REG_PRESENT_SPEED + 2] = sts.u16(
            units.sm_encode(units.radps_to_ticksps(qd), units.SPEED_SIGN_BIT))
        r[sts.REG_PRESENT_LOAD:sts.REG_PRESENT_LOAD + 2] = sts.u16(
            units.sm_encode(units.load_permille(force, env.force_max[i]), units.LOAD_SIGN_BIT))
        r[sts.REG_STATUS] = 0
        r[sts.REG_MOVING] = 1 if abs(qd) > 0.05 else 0
        r[sts.REG_PRESENT_CURRENT:sts.REG_PRESENT_CURRENT + 2] = sts.u16(int(abs(force) / env.force_max[i] * 500))

    def _write_reg(self, sid: int, addr: int, data: bytes) -> None:
        r = self.regs[sid]
        end = min(256, addr + len(data))
        r[addr:end] = data[:end - addr]
        if addr <= sts.REG_TORQUE_ENABLE < end:
            en = self.env.torque.copy()
            en[sid - 1] = r[sts.REG_TORQUE_ENABLE] != 0
            self.env.set_torque(en)
            # enable-at-present: on enable the goal register is set to the present position (no lurch)
            if en[sid - 1]:
                r[sts.REG_GOAL_POSITION:sts.REG_GOAL_POSITION + 2] = sts.u16(
                    units.rad_to_ticks(self.env.d.ctrl[sid - 1]))

    def goals_rad(self) -> np.ndarray:
        t = [struct.unpack_from("<H", self.regs[sid], sts.REG_GOAL_POSITION)[0] for sid in SERVO_IDS]
        return units.ticks_to_rad(np.array(t))

    # ------------------------------------------------------------------ packet handling
    def _status(self, sid: int, params: bytes = b"") -> bytes:
        return sts.encode_status(sid, 0, params)

    def _device_read(self, sid: int, addr: int, ln: int) -> bytes | None:
        env = self.env
        if sid in self.regs:
            if env.servo_silent(sid):
                return None
            self._refresh_present(sid)
            r = self.regs[sid]
            if addr + ln > 256:
                return None
            return self._status(sid, bytes(r[addr:addr + ln]))
        if sid == sts.TRACKER_ID:
            if env.tracker_dropped():
                return None
            tr = env.tracker
            pu = units.m_to_um(tr["pos"])
            data = sts.pack_tracker(int(pu[0]), int(pu[1]), int(pu[2]), units.quat_to_i16(tr["quat"]),
                                    tr["valid"], tr["seq"])
            return self._status(sid, data[addr:addr + ln] if addr + ln <= len(data) else b"")
        if sid == sts.TARGET_ID:
            tu = units.m_to_um(env.target)
            data = sts.pack_target(int(tu[0]), int(tu[1]), int(tu[2]))
            return self._status(sid, data[addr:addr + ln] if addr + ln <= len(data) else b"")
        return None

    def _known(self, sid: int) -> bool:
        return sid in self.regs or sid in (sts.TRACKER_ID, sts.TARGET_ID)

    def handle_packet(self, pkt: sts.Packet) -> list[bytes]:
        """Returns the list of status packets to send (unfaulted)."""
        env = self.env
        sid, ins, p = pkt.sid, pkt.instr, pkt.params
        out: list[bytes] = []
        if ins == sts.PING:
            if sid != sts.BROADCAST and self._known(sid) and not (sid in self.regs and env.servo_silent(sid)) \
                    and not (sid == sts.TRACKER_ID and env.tracker_dropped()):
                out.append(self._status(sid))
        elif ins == sts.READ and len(p) == 2:
            if sid != sts.BROADCAST:
                r = self._device_read(sid, p[0], p[1])
                if r is not None:
                    out.append(r)
        elif ins == sts.WRITE and len(p) >= 2:
            targets = SERVO_IDS if sid == sts.BROADCAST else ((sid,) if sid in self.regs else ())
            for t in targets:
                self._write_reg(t, p[0], bytes(p[1:]))
            if sid in self.regs and not env.servo_silent(sid):
                out.append(self._status(sid))
        elif ins == sts.SYNC_WRITE and sid == sts.BROADCAST and len(p) >= 2:
            addr, ln = p[0], p[1]
            items = p[2:]
            if ln > 0 and len(items) % (ln + 1) == 0:
                for k in range(0, len(items), ln + 1):
                    t = items[k]
                    if t in self.regs:
                        self._write_reg(t, addr, bytes(items[k + 1:k + 1 + ln]))
                if addr == sts.REG_GOAL_POSITION:
                    env.step(self.goals_rad())
                    self.stats["ticks_advanced"] += 1
        elif ins == sts.SYNC_READ and sid == sts.BROADCAST and len(p) >= 2:
            addr, ln = p[0], p[1]
            for t in p[2:]:
                if t in self.regs:
                    r = self._device_read(t, addr, ln)
                    if r is not None:
                        out.append(r)
        else:
            self.stats["unknown_instr"] += 1
        return out

    def _apply_tx_faults(self, packets: list[bytes]) -> bytes:
        f = self.env.faults
        buf = bytearray()
        for pk in packets:
            pk = bytearray(pk)
            if f["corrupt_chk"] > 0:
                pk[-1] ^= 0xFF
                f["corrupt_chk"] -= 1
                self.stats["tx_corrupted"] += 1
            buf += pk
            self.stats["tx_packets"] += 1
        if f["drop_bytes"] > 0 and buf:
            n = min(f["drop_bytes"], len(buf))
            f["drop_bytes"] -= n
            self.stats["tx_dropped_bytes"] += n
            del buf[:n]
        return bytes(buf)

    def process_bytes(self, data: bytes, decoder: sts.Decoder) -> bytes:
        """Feed raw robot->emulator bytes; return emulator->robot bytes (after byte-level faults)."""
        with self.lock:
            pkts = decoder.feed(data)
            self.stats["rx_bad_chk"] = decoder.n_bad_chk
            self.stats["rx_garbage"] = decoder.n_garbage
            out = bytearray()
            for pk in pkts:
                self.stats["rx_packets"] += 1
                out += self._apply_tx_faults(self.handle_packet(pk))
            return bytes(out)

    # ------------------------------------------------------------------ control channel
    def control(self, req: dict) -> dict:
        op = req.get("op")
        env = self.env
        with self.lock:
            try:
                if op == "reset":
                    seed = req.get("seed")
                    obs = env.reset(seed=None if seed is None else int(seed), card=req.get("card"))
                    self._init_regs()
                    return {"ok": True, "tick": env.tick, "obs": _jsonable(obs), "init": _jsonable(env.init_info)}
                if op == "state":
                    s = env.true_state()
                    ok, reason = env.success()
                    return {"ok": True, **_jsonable(s), "seed": env.seed, "obs": _jsonable(env.obs()),
                            "success": ok, "reason": reason, "faults": _jsonable(env.faults),
                            "events": _jsonable(env.event_log), "init": _jsonable(env.init_info),
                            "goals": _jsonable(self.goals_rad())}
                if op == "snapshot":
                    sid = self._next_snap
                    self._next_snap += 1
                    self.snapshots[sid] = {"env": env.snapshot(), "regs": {k: bytes(v) for k, v in self.regs.items()}}
                    return {"ok": True, "id": sid, "tick": env.tick}
                if op == "restore":
                    snap = self.snapshots.get(int(req.get("id", -1)))
                    if snap is None:
                        return {"ok": False, "error": "unknown snapshot id"}
                    env.restore(snap["env"])
                    for k, v in snap["regs"].items():
                        self.regs[k][:] = v
                    self._sync_regs_from_env()
                    return {"ok": True, "tick": env.tick}
                if op == "drop_snapshot":
                    self.snapshots.pop(int(req.get("id", -1)), None)
                    return {"ok": True}
                if op in ("fault", "perturb"):
                    kw = {k: v for k, v in req.items() if k not in ("op", "kind")}
                    kind = req.get("kind")
                    if not kind:
                        return {"ok": False, "error": "missing kind"}
                    (env.apply_fault if op == "fault" else env.apply_perturbation)(kind, **kw)
                    return {"ok": True, "tick": env.tick}
                if op == "poses":   # read-only: world poses of the render bodies (for a live 3D view); no RNG is drawn
                    return {"ok": True, "tick": env.tick, "poses": [float(x) for x in env.world_poses().ravel()]}
                if op == "success":
                    ok, reason = env.success()
                    return {"ok": True, "success": ok, "reason": reason, "tick": env.tick}
                if op == "record":
                    path = req.get("path")
                    if not path:
                        return {"ok": False, "error": "missing path"}
                    env.start_record(path)
                    return {"ok": True, "path": path}
                if op == "stop_record":
                    info = env.stop_record()
                    return {"ok": True, **(info or {"frames": 0})}
                if op == "stats":
                    return {"ok": True, **self.stats, "tick": env.tick}
                if op == "hello":
                    return {"ok": True, "protocol": PROTOCOL_VERSION, "tick": env.tick}
                if op == "shutdown":
                    self._stop.set()
                    return {"ok": True}
                return {"ok": False, "error": f"unknown op {op!r}"}
            except Exception as e:  # report errors to the client, keep serving
                return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # ------------------------------------------------------------------ servers
    def _listen(self, port: int) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, port))
        s.listen(4)
        s.settimeout(0.2)
        self._socks.append(s)
        return s

    def _bus_loop(self, srv: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                c, _ = srv.accept()
            except (socket.timeout, OSError):
                continue
            self.stats["bus_clients"] += 1
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            c.settimeout(0.2)
            dec = sts.Decoder()
            with c:
                while not self._stop.is_set():
                    try:
                        data = c.recv(4096)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    if not data:
                        break
                    out = self.process_bytes(data, dec)
                    if out:
                        try:
                            c.sendall(out)
                        except OSError:
                            break

    def _ctl_client(self, c: socket.socket) -> None:
        c.settimeout(0.2)
        buf = b""
        with c:
            while not self._stop.is_set():
                try:
                    data = c.recv(65536)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not data:
                    break
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        req = json.loads(line)
                        rep = self.control(req) if isinstance(req, dict) else {"ok": False, "error": "not an object"}
                    except json.JSONDecodeError as e:
                        rep = {"ok": False, "error": f"bad json: {e}"}
                    try:
                        c.sendall((json.dumps(rep) + "\n").encode())
                    except OSError:
                        return

    def _ctl_loop(self, srv: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                c, _ = srv.accept()
            except (socket.timeout, OSError):
                continue
            t = threading.Thread(target=self._ctl_client, args=(c,), daemon=True)
            t.start()

    def start(self) -> tuple[int, int]:
        bus = self._listen(self.port)
        ctl = self._listen(self.ctl_port)
        self.port, self.ctl_port = bus.getsockname()[1], ctl.getsockname()[1]
        for target, s in ((self._bus_loop, bus), (self._ctl_loop, ctl)):
            t = threading.Thread(target=target, args=(s,), daemon=True)
            t.start()
            self._threads.append(t)
        return self.port, self.ctl_port

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2)
        for s in self._socks:
            try:
                s.close()
            except OSError:
                pass

    def serve_forever(self) -> None:
        self.start()
        print(f"[bus_emulator] STS bus on {self.host}:{self.port}, control on {self.host}:{self.ctl_port} "
              f"(seed={self.env.seed})", flush=True)
        try:
            while not self._stop.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        self.stop()
        print("[bus_emulator] stopped", flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    ap.add_argument("--ctl-port", type=int, default=5556)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--card", default=None, help="scenario card JSON")
    a = ap.parse_args(argv)
    card = None
    if a.card:
        with open(a.card) as f:
            card = json.load(f)
    BusEmulator(seed=a.seed, card=card, host=a.host, port=a.port, ctl_port=a.ctl_port).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
