"""Independent Python implementation of the Feetech STS framing subset (CONTRACTS §2).

Deliberately does NOT import the C library (core/sts_proto.c) so it can serve as an independent
encoder/decoder when cross-checking the C implementation.

Packet:  FF FF ID LEN INSTR P0..Pn CHK      LEN = n_params + 2
Status:  FF FF ID LEN ERR   P0..Pn CHK
CHK   = ~(ID + LEN + INSTR/ERR + sum(P)) & 0xFF     (FTServo_Python scservo_sdk, protocol_packet_handler.py)
Multi-byte register values are little-endian (STS series).
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

HEADER = b"\xff\xff"
BROADCAST = 0xFE

PING, READ, WRITE, REG_WRITE, ACTION, SYNC_READ, SYNC_WRITE = 0x01, 0x02, 0x03, 0x04, 0x05, 0x82, 0x83
INSTR_NAMES = {PING: "PING", READ: "READ", WRITE: "WRITE", REG_WRITE: "REG_WRITE", ACTION: "ACTION",
               SYNC_READ: "SYNC_READ", SYNC_WRITE: "SYNC_WRITE"}

# Servo registers (STS3215 control table subset)
REG_MODEL_NUMBER = 0x03   # u16
REG_ID = 0x05             # u8
REG_BAUD = 0x06           # u8
REG_MIN_POS = 0x09        # u16
REG_MAX_POS = 0x0B        # u16
REG_TORQUE_ENABLE = 0x28  # u8
REG_ACCEL = 0x29          # u8
REG_GOAL_POSITION = 0x2A  # u16
REG_GOAL_TIME = 0x2C      # u16
REG_GOAL_SPEED = 0x2E     # u16
REG_LOCK = 0x37           # u8
REG_PRESENT_POSITION = 0x38  # u16
REG_PRESENT_SPEED = 0x3A     # i16 sign-magnitude bit 15
REG_PRESENT_LOAD = 0x3C      # i16 sign-magnitude bit 10
REG_PRESENT_VOLTAGE = 0x3E   # u8 (0.1 V)
REG_PRESENT_TEMP = 0x3F      # u8 (deg C)
REG_STATUS = 0x41            # u8
REG_MOVING = 0x42            # u8
REG_PRESENT_CURRENT = 0x45   # u16

STS3215_MODEL = 777  # LeRobot MODEL_NUMBER_TABLE["sts3215"]

TRACKER_ID = 0x20
TARGET_ID = 0x21
TRACKER_LEN = 22  # i32 x,y,z (um), i16 qw,qx,qy,qz (x32767), u8 valid, u8 seq
TARGET_LEN = 12   # i32 x,y,z (um)


def checksum(body: bytes | bytearray) -> int:
    """body = ID, LEN, INSTR/ERR, params (everything between header and CHK)."""
    return (~sum(body)) & 0xFF


def encode_packet(sid: int, instr: int, params: bytes | bytearray | list[int] = b"") -> bytes:
    params = bytes(params)
    if not 0 <= sid <= 0xFE:
        raise ValueError("id out of range")
    if len(params) + 2 > 0xFF:
        raise ValueError("too many params")
    body = bytes([sid, len(params) + 2, instr]) + params
    return HEADER + body + bytes([checksum(body)])


def encode_status(sid: int, err: int, params: bytes | bytearray | list[int] = b"") -> bytes:
    return encode_packet(sid, err, params)


# ---- instruction helpers (robot side) ----
def ping(sid: int) -> bytes:
    return encode_packet(sid, PING)


def read(sid: int, addr: int, length: int) -> bytes:
    return encode_packet(sid, READ, [addr, length])


def write(sid: int, addr: int, data: bytes | list[int]) -> bytes:
    return encode_packet(sid, WRITE, bytes([addr]) + bytes(data))


def sync_read(addr: int, length: int, ids: list[int]) -> bytes:
    return encode_packet(BROADCAST, SYNC_READ, bytes([addr, length]) + bytes(ids))


def sync_write(addr: int, length: int, items: list[tuple[int, bytes]]) -> bytes:
    p = bytearray([addr, length])
    for sid, data in items:
        if len(data) != length:
            raise ValueError("sync_write data length mismatch")
        p.append(sid)
        p += data
    return encode_packet(BROADCAST, SYNC_WRITE, p)


def u16(v: int) -> bytes:
    return struct.pack("<H", int(v) & 0xFFFF)


def sync_write_goals(goal_ticks) -> bytes:
    return sync_write(REG_GOAL_POSITION, 2, [(i + 1, u16(t)) for i, t in enumerate(goal_ticks)])


def pack_tracker(x_um: int, y_um: int, z_um: int, q16, valid: int, seq: int) -> bytes:
    return struct.pack("<iiihhhhBB", x_um, y_um, z_um, *[int(v) for v in q16], valid & 0xFF, seq & 0xFF)


def unpack_tracker(data: bytes) -> dict:
    x, y, z, qw, qx, qy, qz, valid, seq = struct.unpack("<iiihhhhBB", bytes(data))
    return {"pos_um": (x, y, z), "quat_i16": (qw, qx, qy, qz), "valid": valid, "seq": seq}


def pack_target(x_um: int, y_um: int, z_um: int) -> bytes:
    return struct.pack("<iii", x_um, y_um, z_um)


def unpack_target(data: bytes) -> tuple[int, int, int]:
    return struct.unpack("<iii", bytes(data))


# ---- stream decoder ----
@dataclass
class Packet:
    sid: int
    instr: int  # instruction (requests) or ERR byte (status replies)
    params: bytes
    raw: bytes = b""

    @property
    def name(self) -> str:
        return INSTR_NAMES.get(self.instr, f"0x{self.instr:02X}")


@dataclass
class Decoder:
    """Incremental byte-stream decoder. Resynchronises on the FF FF header after garbage or a bad CHK.
    Note: an ID byte of 0xFF is invalid, so `FF FF FF` is treated as a header preceded by one garbage byte."""
    buf: bytearray = field(default_factory=bytearray)
    n_ok: int = 0
    n_bad_chk: int = 0
    n_garbage: int = 0
    n_bad_len: int = 0

    def feed(self, data: bytes) -> list[Packet]:
        self.buf += data
        out: list[Packet] = []
        b = self.buf
        while True:
            i = b.find(HEADER)
            if i < 0:
                keep = 1 if b.endswith(b"\xff") else 0
                self.n_garbage += len(b) - keep
                del b[:len(b) - keep]
                break
            if i > 0:
                self.n_garbage += i
                del b[:i]
            if len(b) >= 3 and b[2] == 0xFF:  # FF FF FF ...: slide by one
                self.n_garbage += 1
                del b[:1]
                continue
            if len(b) < 4:
                break
            ln = b[3]
            if ln < 2:
                self.n_bad_len += 1
                del b[:2]
                continue
            total = 4 + ln
            if len(b) < total:
                break
            body = bytes(b[2:total - 1])
            chk = b[total - 1]
            if checksum(body) != chk:
                self.n_bad_chk += 1
                del b[:2]  # resync: search for the next header after this one
                continue
            out.append(Packet(sid=body[0], instr=body[2], params=body[3:], raw=bytes(b[:total])))
            self.n_ok += 1
            del b[:total]
        return out


# ---- golden vectors for cross-checking other implementations (core/sts_proto.c) ----
def golden_vectors() -> list[tuple[str, bytes]]:
    return [
        ("ping id1", ping(1)),
        ("read id1 present_position len2", read(1, REG_PRESENT_POSITION, 2)),
        ("write id1 goal 2048", write(1, REG_GOAL_POSITION, [0x00, 0x08])),
        ("sync_read 0x38 len6 ids1..6", sync_read(REG_PRESENT_POSITION, 6, [1, 2, 3, 4, 5, 6])),
        ("sync_write goals all 2048", sync_write_goals([2048] * 6)),
        ("status id1 pos 2048", encode_status(1, 0, [0x00, 0x08])),
        ("read tracker", read(TRACKER_ID, 0x00, TRACKER_LEN)),
        ("read target", read(TARGET_ID, 0x00, TARGET_LEN)),
        ("torque off id3", write(3, REG_TORQUE_ENABLE, [0])),
    ]


def _hex(b: bytes) -> str:
    return " ".join(f"{x:02X}" for x in b)


def main(argv=None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="write STS golden vectors JSON")
    ap.add_argument("--golden", default="sim/sts_golden_vectors.json")
    a = ap.parse_args(argv)
    doc = {"schema": "lockstep/sts-golden/v1",
           "checksum": "CHK = ~(ID + LEN + INSTR_or_ERR + sum(params)) & 0xFF",
           "vectors": [{"name": n, "hex": _hex(b)} for n, b in golden_vectors()]}
    with open(a.golden, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")
    print(f"wrote {a.golden} ({len(doc['vectors'])} vectors)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
