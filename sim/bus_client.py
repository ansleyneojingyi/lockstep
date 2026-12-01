"""Minimal robot-side STS bus client (reference implementation of the CONTRACTS §2 tick protocol).

Used by tests and host demos to drive the emulator over a real socket exactly like rt-core does:
SYNC_READ(0x38, len 6, ids 1..6) -> READ 0x20 -> READ 0x21 -> SYNC_WRITE(0x2A, goals).
"""
from __future__ import annotations

import socket
import struct
import time

import numpy as np

from sim import sts, units

SERVO_IDS = list(range(1, 7))


class BusClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 5555, timeout: float = 2.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.timeout = timeout
        self.dec = sts.Decoder()
        self.pending: list[sts.Packet] = []

    def close(self) -> None:
        self.sock.close()

    def send(self, data: bytes) -> None:
        self.sock.sendall(data)

    def recv_packets(self, n: int, timeout: float | None = None) -> list[sts.Packet]:
        """Wait for up to n status packets (returns fewer on timeout)."""
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while len(self.pending) < n:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            self.sock.settimeout(left)
            try:
                data = self.sock.recv(4096)
            except socket.timeout:
                break
            if not data:
                break
            self.pending += self.dec.feed(data)
        out, self.pending = self.pending[:n], self.pending[n:]
        return out

    def transact(self, data: bytes, n_replies: int, timeout: float | None = None) -> list[sts.Packet]:
        self.send(data)
        return self.recv_packets(n_replies, timeout)

    # ---- one control tick ----
    def read_state(self, timeout: float | None = None) -> dict:
        reps = self.transact(sts.sync_read(sts.REG_PRESENT_POSITION, 6, SERVO_IDS), 6, timeout)
        q = {}
        qd = {}
        load = {}
        for p in reps:
            pos, spd, ld = struct.unpack("<HHH", p.params)
            q[p.sid] = units.ticks_to_rad(pos)
            qd[p.sid] = units.ticksps_to_radps(units.sm_decode(spd, units.SPEED_SIGN_BIT))
            load[p.sid] = units.sm_decode(ld, units.LOAD_SIGN_BIT)
        tr = self.transact(sts.read(sts.TRACKER_ID, 0x00, sts.TRACKER_LEN), 1, timeout)
        tg = self.transact(sts.read(sts.TARGET_ID, 0x00, sts.TARGET_LEN), 1, timeout)
        out = {"q": q, "qd": qd, "load": load, "tracker": None, "target": None}
        if tr:
            t = sts.unpack_tracker(tr[0].params)
            out["tracker"] = {"pos": units.um_to_m(np.array(t["pos_um"])), "quat": units.i16_to_quat(t["quat_i16"]),
                              "valid": t["valid"], "seq": t["seq"]}
        if tg:
            out["target"] = units.um_to_m(np.array(sts.unpack_target(tg[0].params)))
        return out

    def write_goals(self, goal_rad) -> None:
        self.send(sts.sync_write_goals(units.rad_to_ticks(np.asarray(goal_rad))))

    def sync(self) -> None:
        """Barrier: broadcast writes get no reply, so round-trip a PING to make sure the emulator has
        processed everything sent so far (needed before using the control channel from another socket)."""
        if not self.transact(sts.ping(SERVO_IDS[0]), 1):
            raise TimeoutError("bus sync ping got no reply")

    def set_torque(self, sid: int, on: bool) -> list[sts.Packet]:
        return self.transact(sts.write(sid, sts.REG_TORQUE_ENABLE, [1 if on else 0]), 1)
