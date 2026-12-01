"""STS framing golden vectors (checksums computed by hand, see comments) + decoder robustness."""
import json
from pathlib import Path

from sim import sts

# (description, bytes) -- CHK = ~(ID+LEN+INSTR+sum(P)) & 0xFF
GOLDEN = [
    # 01+02+01 = 0x04 -> ~ = 0xFB  (the canonical Feetech/Dynamixel-v1 PING example)
    ("ping id1", sts.ping(1), "FF FF 01 02 01 FB"),
    # 01+04+02+38+02 = 0x41 -> 0xBE
    ("read id1 present_position len2", sts.read(1, 0x38, 2), "FF FF 01 04 02 38 02 BE"),
    # 01+05+03+2A+00+08 = 0x3B -> 0xC4
    ("write id1 goal 2048", sts.write(1, 0x2A, [0x00, 0x08]), "FF FF 01 05 03 2A 00 08 C4"),
    # FE+0A+82+38+06+(1+..+6=0x15) = 0x1DD -> 0xDD -> 0x22
    ("sync_read 0x38 len6 ids1..6", sts.sync_read(0x38, 6, [1, 2, 3, 4, 5, 6]),
     "FF FF FE 0A 82 38 06 01 02 03 04 05 06 22"),
    # FE+16+83+2A+02+0x15+6*08 = 0x208 -> 0x08 -> 0xF7
    ("sync_write goals all 2048", sts.sync_write_goals([2048] * 6),
     "FF FF FE 16 83 2A 02 01 00 08 02 00 08 03 00 08 04 00 08 05 00 08 06 00 08 F7"),
    # 01+04+00+00+08 = 0x0D -> 0xF2
    ("status id1 pos 2048", sts.encode_status(1, 0, [0x00, 0x08]), "FF FF 01 04 00 00 08 F2"),
    # 20+04+02+00+16 = 0x3C -> 0xC3
    ("read tracker", sts.read(0x20, 0x00, 22), "FF FF 20 04 02 00 16 C3"),
    # 21+04+02+00+0C = 0x33 -> 0xCC
    ("read target", sts.read(0x21, 0x00, 12), "FF FF 21 04 02 00 0C CC"),
    # 03+04+03+28+00 = 0x32 -> 0xCD
    ("torque off id3", sts.write(3, 0x28, [0]), "FF FF 03 04 03 28 00 CD"),
]


def h(s: str) -> bytes:
    return bytes.fromhex(s.replace(" ", ""))


def test_golden_vectors():
    for name, got, want in GOLDEN:
        assert got == h(want), name


def test_golden_generator_matches_hand_vectors():
    gen = sts.golden_vectors()
    assert [(n, sts._hex(b)) for n, b in gen] == [(n, w) for n, _, w in GOLDEN]


def test_golden_file_in_sync():
    """sim/sts_golden_vectors.json is the cross-check file for core/sts_proto.c (SYS)."""
    p = Path(__file__).resolve().parents[2] / "sim" / "sts_golden_vectors.json"
    data = json.loads(p.read_text())
    assert [(d["name"], d["hex"]) for d in data["vectors"]] == [(n, w) for n, _, w in GOLDEN]


def test_decoder_roundtrip_and_resync():
    dec = sts.Decoder()
    stream = b"\x00\x13\xff" + h(GOLDEN[0][2]) + b"\xff\xff\x01\x02\x01\x00" + h(GOLDEN[4][2])
    pk = dec.feed(stream)
    assert [p.name for p in pk] == ["PING", "SYNC_WRITE"]
    assert dec.n_bad_chk == 1
    assert pk[1].params[:2] == b"\x2a\x02" and len(pk[1].params) == 20


def test_decoder_byte_by_byte():
    dec = sts.Decoder()
    out = []
    for b in h(GOLDEN[3][2]) + h(GOLDEN[5][2]):
        out += dec.feed(bytes([b]))
    assert len(out) == 2 and out[1].sid == 1 and out[1].instr == 0 and out[1].params == b"\x00\x08"


def test_tracker_pack():
    d = sts.pack_tracker(-1, 2, 3, [32767, 0, -5, 7], 1, 255)
    assert len(d) == sts.TRACKER_LEN
    u = sts.unpack_tracker(d)
    assert u == {"pos_um": (-1, 2, 3), "quat_i16": (32767, 0, -5, 7), "valid": 1, "seq": 255}
    assert len(sts.pack_target(1, 2, 3)) == sts.TARGET_LEN
