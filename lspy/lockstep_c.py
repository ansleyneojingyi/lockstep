"""ctypes wrapper for build/host/libls_core.{dylib,so} (SYS). CONTRACTS §6.

Build the library first:  make -C core   (or `make core`).
Library path override:    LS_CORE_LIB=/path/to/libls_core.dylib

Exposes:
  Mlp(path|bytes).forward(x) -> (members[M,H,NJ], mean[H,NJ], score)   (C inference)
  mlp_forward_ref(raw_bytes, x)  -> same, pure-numpy float32 reference with the C operation order
  obs_to_input(obs_dict) / obs_to_input_ref(obs_dict)
  Gate(cfg overrides).step(event dict) -> out dict    (ls_gate_step)
  sts_* encode/decode helpers, rad<->ticks, Chain (hash-chained log) + verify_chain_lines()
  fk_ee(q) -> xyz
"""
from __future__ import annotations

import ctypes as C
import hashlib
import json
import os
import platform
import struct
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
NJ, H, IN_DIM = 6, 10, 25
OUT_DIM = H * NJ
MODES = ["BOOT", "HOLD", "POLICY", "HELP", "HUMAN"]
REASONS = ["OK", "LEASE_EXPIRED", "STALE_EPOCH", "REPLAY_SEQ", "LIMIT_POS", "LIMIT_VEL", "LIMIT_WORKSPACE",
           "BAD_MSG", "NOT_PERMITTED", "POLICY_DEATH", "BUS_FAULT", "HELP_PENDING", "MODE", "INVALID"]
OPS = {"TAKE": 1, "CMD": 2, "RELEASE": 3, "RESOLVE": 4, "QUARANTINE": 5}
RESOLUTIONS = {"RESUME": 1, "CORRECTED": 2, "ABORT": 3}
EV = {"TICK": 1, "ATTACH": 2, "DEATH": 3, "ACT": 4, "HELP": 5, "TAKEOVER": 6}
LOG_BITS = ["MODE", "LEASE", "CLAMP", "HELP", "TAKEOVER", "RESOLVE", "DEATH", "FAULT", "BOOT", "REJECT"]


def _lib_path() -> Path:
    env = os.environ.get("LS_CORE_LIB")
    if env:
        return Path(env)
    name = "libls_core.dylib" if platform.system() == "Darwin" else "libls_core.so"
    bd = os.environ.get("BUILD_DIR")
    return (Path(bd) if bd else REPO / "build" / "host") / name


_lib = None


def lib() -> C.CDLL:
    global _lib
    if _lib is None:
        p = _lib_path()
        if not p.exists():
            raise FileNotFoundError(f"{p} not found: run `make -C core` first")
        L = C.CDLL(str(p))
        L.ls_sizeof.argtypes = [C.c_char_p]; L.ls_sizeof.restype = C.c_size_t
        L.ls_api_version.restype = C.c_int
        L.ls_kin_source_sha256.restype = C.c_char_p
        L.ls_mlp_load.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t]; L.ls_mlp_load.restype = C.c_int
        L.ls_mlp_check_contract.argtypes = [C.c_void_p]; L.ls_mlp_check_contract.restype = C.c_int
        L.ls_mlp_forward.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]
        L.ls_mlp_forward.restype = C.c_int
        L.ls_mlp_obs_to_input.argtypes = [C.c_void_p, C.c_void_p]
        L.ls_mlp_strerror.argtypes = [C.c_int]; L.ls_mlp_strerror.restype = C.c_char_p
        L.ls_gate_default_cfg.argtypes = [C.c_void_p]
        L.ls_gate_init.argtypes = [C.c_void_p, C.c_void_p]
        L.ls_gate_step.argtypes = [C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p]
        L.ls_gate_check_target.argtypes = [C.c_void_p, C.c_void_p]; L.ls_gate_check_target.restype = C.c_uint32
        L.ls_fk_ee.argtypes = [C.c_void_p, C.c_void_p]
        L.ls_sts_encode.argtypes = [C.c_void_p, C.c_size_t, C.c_uint8, C.c_uint8, C.c_void_p, C.c_size_t]
        L.ls_sts_encode.restype = C.c_size_t
        L.ls_sts_encode_status.argtypes = L.ls_sts_encode.argtypes; L.ls_sts_encode_status.restype = C.c_size_t
        L.ls_sts_encode_sync_read.argtypes = [C.c_void_p, C.c_size_t, C.c_uint8, C.c_uint8, C.c_void_p, C.c_size_t]
        L.ls_sts_encode_sync_read.restype = C.c_size_t
        L.ls_sts_encode_sync_write.argtypes = [C.c_void_p, C.c_size_t, C.c_uint8, C.c_uint8, C.c_void_p, C.c_void_p,
                                               C.c_size_t]
        L.ls_sts_encode_sync_write.restype = C.c_size_t
        L.ls_sts_decode.argtypes = [C.c_void_p, C.c_size_t, C.c_void_p, C.POINTER(C.c_size_t)]
        L.ls_sts_decode.restype = C.c_int
        L.ls_sts_checksum.argtypes = [C.c_uint8, C.c_uint8, C.c_uint8, C.c_void_p, C.c_size_t]
        L.ls_sts_checksum.restype = C.c_uint8
        L.ls_rad_to_ticks.argtypes = [C.c_double]; L.ls_rad_to_ticks.restype = C.c_uint16
        L.ls_ticks_to_rad.argtypes = [C.c_uint16]; L.ls_ticks_to_rad.restype = C.c_double
        L.ls_chain_init.argtypes = [C.c_void_p]
        L.ls_chain_hash.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t, C.c_void_p]
        L.ls_chain_record.argtypes = [C.c_void_p, C.c_uint32, C.c_char_p, C.c_char_p, C.c_char_p, C.c_void_p,
                                      C.c_void_p, C.c_char_p, C.c_size_t]
        L.ls_chain_record.restype = C.c_size_t
        L.ls_jobj_init.argtypes = [C.c_void_p]
        L.ls_jobj_int.argtypes = [C.c_void_p, C.c_char_p, C.c_int64]
        L.ls_jobj_str.argtypes = [C.c_void_p, C.c_char_p, C.c_char_p]
        L.ls_jobj_write.argtypes = [C.c_void_p, C.c_char_p, C.c_size_t]; L.ls_jobj_write.restype = C.c_size_t
        _lib = L
        _check_layouts(L)
    return _lib


# ----------------------------------------------------------------------------- struct mirrors
class Obs(C.Structure):
    _fields_ = [("epoch", C.c_uint32), ("seq", C.c_uint32), ("tick", C.c_uint32), ("q", C.c_float * NJ),
                ("qd", C.c_float * NJ), ("cube", C.c_float * 7), ("cube_valid", C.c_uint8),
                ("target", C.c_float * 3), ("mode", C.c_uint8)]


class Act(C.Structure):
    _fields_ = [("epoch", C.c_uint32), ("seq", C.c_uint32), ("base_tick", C.c_uint32), ("n", C.c_uint16),
                ("a", (C.c_float * NJ) * H)]


class Help(C.Structure):
    _fields_ = [("epoch", C.c_uint32), ("seq", C.c_uint32), ("tick", C.c_uint32), ("score", C.c_float),
                ("threshold", C.c_float)]


class Reply(C.Structure):
    _fields_ = [("status", C.c_int32), ("reason", C.c_uint32), ("resolution", C.c_uint32)]


class Takeover(C.Structure):
    _fields_ = [("op", C.c_uint32), ("arg", C.c_uint32), ("a", C.c_float * NJ)]


class GateCfg(C.Structure):
    _fields_ = [("qmin", C.c_double * NJ), ("qmax", C.c_double * NJ), ("pos_margin", C.c_double),
                ("vmax_tick", C.c_double * NJ), ("vreject_tick", C.c_double * NJ), ("ws_min", C.c_double * 3),
                ("ws_max", C.c_double * 3), ("base_pos", C.c_double * 3), ("lease_ms", C.c_uint32),
                ("auto_arm", C.c_uint8)]


class GateState(C.Structure):
    _fields_ = [(n, C.c_uint8) for n in ("mode", "armed", "attached", "help_pending", "bus_ok", "have_meas",
                                         "have_cmd", "have_human", "have_chunk", "clamping", "have_seq")] + [
        ("reason", C.c_uint32), ("epoch", C.c_uint32), ("last_seq", C.c_uint32), ("tick", C.c_uint32),
        ("lease_deadline_ms", C.c_uint64), ("chunk_base", C.c_uint32), ("chunk_n", C.c_uint16),
        ("chunk", (C.c_float * NJ) * H), ("q_meas", C.c_float * NJ), ("q_hold", C.c_float * NJ),
        ("q_cmd", C.c_float * NJ), ("q_human", C.c_float * NJ), ("help_seq", C.c_uint32), ("help_tick", C.c_uint32),
        ("n_act_ok", C.c_uint32), ("n_reject", C.c_uint32 * 14), ("n_clamp_ticks", C.c_uint32),
        ("n_help", C.c_uint32), ("n_takeover_denied", C.c_uint32)]


class GateEv(C.Structure):
    _fields_ = [("kind", C.c_uint32), ("now_ms", C.c_uint64), ("tick", C.c_uint32), ("bus_ok", C.c_uint8),
                ("q_meas", C.c_float * NJ), ("epoch", C.c_uint32), ("permitted", C.c_uint8), ("tk", Takeover),
                ("act", Act), ("help", Help)]


class GateOut(C.Structure):
    _fields_ = [("reply_now", C.c_uint8), ("r", Reply), ("release_help", C.c_uint8), ("help_r", Reply),
                ("have_cmd", C.c_uint8), ("cmd", C.c_float * NJ), ("prev_mode", C.c_uint8), ("mode", C.c_uint8),
                ("log_mask", C.c_uint32), ("reason", C.c_uint32), ("epoch", C.c_uint32)]


class StsPkt(C.Structure):
    _fields_ = [("id", C.c_uint8), ("instr_or_err", C.c_uint8), ("n", C.c_uint8), ("p", C.c_uint8 * 253)]


class Chain_(C.Structure):
    _fields_ = [("seq", C.c_uint64), ("prev", C.c_uint8 * 32)]


def _check_layouts(L) -> None:
    for name, cls in [("obs", Obs), ("act", Act), ("help", Help), ("reply", Reply), ("takeover", Takeover),
                      ("gate", GateState), ("gate_cfg", GateCfg), ("gate_ev", GateEv), ("gate_out", GateOut),
                      ("chain", Chain_)]:
        cs = L.ls_sizeof(name.encode())
        if cs != C.sizeof(cls):
            raise RuntimeError(f"struct layout mismatch for {name}: C {cs} vs ctypes {C.sizeof(cls)}")


# ----------------------------------------------------------------------------- MLP
class Mlp:
    """C ensemble inference on a .lsw file (CONTRACTS §5)."""

    def __init__(self, src: str | os.PathLike | bytes):
        raw = Path(src).read_bytes() if not isinstance(src, (bytes, bytearray)) else bytes(src)
        self._buf = np.frombuffer(raw + b"\0" * (-len(raw) % 4), dtype=np.uint32).copy()  # 4-byte aligned copy
        self.raw = raw
        self._m = C.create_string_buffer(lib().ls_sizeof(b"mlp"))
        rc = lib().ls_mlp_load(self._m, self._buf.ctypes.data, len(raw))
        if rc != 0:
            raise ValueError(f".lsw load failed: {lib().ls_mlp_strerror(rc).decode()} ({rc})")
        hdr = struct.unpack_from("<II", raw, 8)
        self.n_members, self.n_layers = hdr
        dims = struct.unpack_from(f"<{self.n_layers + 1}I", raw, 16)
        self.dims = list(dims)
        self.in_dim, self.out_dim = dims[0], dims[-1]

    def forward(self, x) -> tuple[np.ndarray, np.ndarray, float]:
        x = np.ascontiguousarray(x, dtype=np.float32).reshape(self.in_dim)
        members = np.zeros((self.n_members, self.out_dim), np.float32)
        mean = np.zeros(self.out_dim, np.float32)
        score = C.c_float()
        rc = lib().ls_mlp_forward(self._m, x.ctypes.data, members.ctypes.data, mean.ctypes.data, C.byref(score))
        if rc != 0:
            raise ValueError(f"forward failed {rc}")
        if self.out_dim == OUT_DIM:
            return members.reshape(self.n_members, H, NJ), mean.reshape(H, NJ), float(np.float32(score.value))
        return members, mean, float(np.float32(score.value))


def parse_lsw(raw: bytes) -> dict:
    off = 8
    if raw[:8] != b"LSMLP001":
        raise ValueError("bad magic")
    M, L = struct.unpack_from("<II", raw, off); off += 8
    dims = list(struct.unpack_from(f"<{L + 1}I", raw, off)); off += 4 * (L + 1)
    din, dout = struct.unpack_from("<II", raw, off); off += 8

    def arr(n):
        nonlocal off
        a = np.frombuffer(raw, np.float32, n, off).copy(); off += 4 * n
        return a
    p = {"M": M, "L": L, "dims": dims, "in_mean": arr(din), "in_std": arr(din), "out_mean": arr(dout),
         "out_std": arr(dout), "W": [], "b": []}
    for _ in range(M):
        Ws, bs = [], []
        for l in range(L):
            Ws.append(arr(dims[l + 1] * dims[l]).reshape(dims[l + 1], dims[l])); bs.append(arr(dims[l + 1]))
        p["W"].append(Ws); p["b"].append(bs)
    if off != len(raw):
        raise ValueError("trailing bytes")
    return p


def mlp_forward_ref(raw: bytes, x) -> tuple[np.ndarray, np.ndarray, float]:
    """Pure-numpy float32 reference with exactly the C operation order (see core/mlp.h)."""
    p = parse_lsw(raw)
    f32 = np.float32
    x = np.asarray(x, f32)
    M, L = p["M"], p["L"]
    outs = []
    for e in range(M):
        h = (x - p["in_mean"]) / p["in_std"]
        for l in range(L):
            W, b = p["W"][e][l], p["b"][e][l]
            y = b.copy()
            for i in range(W.shape[1]):
                y = y + W[:, i] * h[i]
            if l + 1 < L:
                y = np.where(y > f32(0), y, f32(0)).astype(f32)
            h = y
        outs.append(h * p["out_std"] + p["out_mean"])
    s = np.zeros_like(outs[0])
    for e in range(M):
        s = s + outs[e]
    mu = s / f32(M)
    v = np.zeros_like(mu)
    for e in range(M):
        d = outs[e] - mu
        v = v + d * d
    v = v / f32(M)
    ratio = v / (p["out_std"] * p["out_std"])
    acc = f32(0)
    for k in range(ratio.shape[0]):
        acc = f32(acc + ratio[k])
    score = f32(acc / f32(ratio.shape[0]))
    members = np.stack(outs)
    if members.shape[1] == OUT_DIM:
        return members.reshape(M, H, NJ), mu.reshape(H, NJ), float(score)
    return members, mu, float(score)


def _obs_struct(o: dict) -> Obs:
    s = Obs()
    s.q[:] = [float(v) for v in o["q"]]
    s.qd[:] = [float(v) for v in o["qd"]]
    cube = list(o.get("cube_pos", [0, 0, 0])) + list(o.get("cube_quat", [1, 0, 0, 0]))
    s.cube[:] = [float(v) for v in cube]
    s.cube_valid = 1 if o.get("cube_valid", 1) else 0
    s.target[:] = [float(v) for v in o["target"]]
    return s


def obs_to_input(o: dict) -> np.ndarray:
    """25-d policy input built by the C code (ls_mlp_obs_to_input). o uses sim.env obs keys."""
    s = _obs_struct(o)
    out = np.zeros(IN_DIM, np.float32)
    lib().ls_mlp_obs_to_input(C.byref(s), out.ctypes.data)
    return out


def obs_to_input_ref(o: dict) -> np.ndarray:
    """Numpy float32 reference of ls_mlp_obs_to_input (same op order)."""
    f = np.float32
    q = np.asarray(o["q"], f); qd = np.asarray(o["qd"], f)
    cp = np.asarray(o.get("cube_pos", [0, 0, 0]), f)
    w, x, y, z = (f(v) for v in o.get("cube_quat", [1, 0, 0, 0]))
    one, two = f(1), f(2)
    rot = [one - two * (y * y + z * z), two * (x * y + w * z), two * (x * z - w * y),
           two * (x * y - w * z), one - two * (x * x + z * z), two * (y * z + w * x)]
    tgt = np.asarray(o["target"], f)
    valid = f(1) if o.get("cube_valid", 1) else f(0)
    return np.concatenate([q, qd, cp, np.asarray(rot, f), tgt, [valid]]).astype(f)


# ----------------------------------------------------------------------------- gate
class Gate:
    """Thin wrapper around ls_gate_step. cfg overrides are GateCfg field names."""

    def __init__(self, **cfg):
        self.cfg = GateCfg()
        lib().ls_gate_default_cfg(C.byref(self.cfg))
        for k, v in cfg.items():
            f = getattr(self.cfg, k)
            if hasattr(f, "__len__"):
                f[:] = v
            else:
                setattr(self.cfg, k, v)
        self.state = GateState()
        lib().ls_gate_init(C.byref(self.state), C.byref(self.cfg))

    @property
    def mode(self) -> str:
        return MODES[self.state.mode]

    def step(self, kind: str, now_ms: int = 0, **kw) -> dict:
        ev = GateEv()
        ev.kind = EV[kind]; ev.now_ms = now_ms
        if kind == "TICK":
            ev.tick = kw.get("tick", self.state.tick); ev.bus_ok = 1 if kw.get("bus_ok", True) else 0
            ev.q_meas[:] = [float(v) for v in kw.get("q_meas", [0.0] * NJ)]
        elif kind == "DEATH":
            ev.epoch = kw.get("epoch", self.state.epoch)
        elif kind == "ACT":
            a = kw["a"]
            ev.act.epoch = kw.get("epoch", self.state.epoch); ev.act.seq = kw["seq"]
            ev.act.base_tick = kw.get("base_tick", self.state.tick); ev.act.n = len(a)
            for h_, row in enumerate(a):
                ev.act.a[h_][:] = [float(v) for v in row]
        elif kind == "HELP":
            ev.help.epoch = kw.get("epoch", self.state.epoch); ev.help.seq = kw["seq"]
            ev.help.tick = self.state.tick; ev.help.score = kw.get("score", 1.0); ev.help.threshold = kw.get("threshold", 0.5)
        elif kind == "TAKEOVER":
            ev.permitted = 1 if kw.get("permitted", True) else 0
            ev.tk.op = OPS[kw["op"]]; ev.tk.arg = RESOLUTIONS.get(kw.get("arg", ""), 0)
            ev.tk.a[:] = [float(v) for v in kw.get("a", [0.0] * NJ)]
        out = GateOut()
        lib().ls_gate_step(C.byref(self.state), C.byref(self.cfg), C.byref(ev), C.byref(out))
        return {"reply_now": bool(out.reply_now), "status": out.r.status, "reason": REASONS[out.r.reason],
                "release_help": bool(out.release_help), "help_resolution": out.help_r.resolution,
                "have_cmd": bool(out.have_cmd), "cmd": list(out.cmd), "mode": MODES[out.mode],
                "prev_mode": MODES[out.prev_mode], "log": [n for i, n in enumerate(LOG_BITS) if out.log_mask >> i & 1],
                "decision_reason": REASONS[out.reason], "epoch": out.epoch}


def fk_ee(q) -> np.ndarray:
    qa = (C.c_double * NJ)(*[float(v) for v in q])
    out = (C.c_double * 3)()
    lib().ls_fk_ee(qa, out)
    return np.array(list(out))


# ----------------------------------------------------------------------------- STS
def _bytes(b) -> tuple:
    b = bytes(b)
    return (C.c_uint8 * max(1, len(b)))(*b), len(b)


def sts_encode(id_: int, instr: int, params: bytes = b"") -> bytes:
    out = (C.c_uint8 * 300)()
    p, n = _bytes(params)
    k = lib().ls_sts_encode(out, 300, id_, instr, p, n)
    if not k:
        raise ValueError("encode failed")
    return bytes(out[:k])


def sts_encode_status(id_: int, err: int, params: bytes = b"") -> bytes:
    out = (C.c_uint8 * 300)()
    p, n = _bytes(params)
    k = lib().ls_sts_encode_status(out, 300, id_, err, p, n)
    if not k:
        raise ValueError("encode failed")
    return bytes(out[:k])


def sts_sync_read(addr: int, length: int, ids) -> bytes:
    out = (C.c_uint8 * 300)(); i, n = _bytes(ids)
    return bytes(out[:lib().ls_sts_encode_sync_read(out, 300, addr, length, i, n)])


def sts_sync_write(addr: int, dlen: int, ids, data: bytes) -> bytes:
    out = (C.c_uint8 * 300)(); i, n = _bytes(ids); d, _ = _bytes(data)
    return bytes(out[:lib().ls_sts_encode_sync_write(out, 300, addr, dlen, i, d, n)])


def sts_decode(buf: bytes) -> tuple[int, dict | None, int]:
    """Returns (rc, packet|None, consumed). rc: 1 packet, 0 need more, -1 checksum, -2 length."""
    b, n = _bytes(buf)
    pk = StsPkt(); used = C.c_size_t()
    rc = lib().ls_sts_decode(b, n, C.byref(pk), C.byref(used))
    pkt = {"id": pk.id, "instr_or_err": pk.instr_or_err, "params": bytes(pk.p[:pk.n])} if rc == 1 else None
    return rc, pkt, used.value


def sts_checksum(id_: int, length: int, instr: int, params: bytes) -> int:
    p, n = _bytes(params)
    return lib().ls_sts_checksum(id_, length, instr, p, n)


def rad_to_ticks(r: float) -> int:
    return int(lib().ls_rad_to_ticks(float(r)))


def ticks_to_rad(t: int) -> float:
    return float(lib().ls_ticks_to_rad(int(t)))


# ----------------------------------------------------------------------------- chain
def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def chain_hash(prev: bytes, canon: str) -> bytes:
    return hashlib.sha256(b"LSv1\0" + prev + canon.encode()).digest()


class Chain:
    """C hash chain (ls_chain_record with empty inputs/decision) — used to cross-check the Python verifier."""

    def __init__(self):
        self._c = Chain_()
        lib().ls_chain_init(C.byref(self._c))

    def record(self, tick: int, kind: str, mode: str, reason: str) -> str:
        buf = C.create_string_buffer(4096)
        n = lib().ls_chain_record(C.byref(self._c), tick, kind.encode(), mode.encode(), reason.encode(), None, None,
                                  buf, 4096)
        if not n:
            raise ValueError("chain record failed")
        return buf.value.decode()

    @staticmethod
    def c_hash(prev: bytes, canon: str) -> bytes:
        out = (C.c_uint8 * 32)()
        p = (C.c_uint8 * 32)(*prev)
        lib().ls_chain_hash(p, canon.encode(), len(canon.encode()), out)
        return bytes(out)


def verify_chain_lines(lines) -> tuple[bool, int, str]:
    """Verify a JSONL decision log (CONTRACTS §8). Returns (ok, n_lines, message)."""
    prev = bytes(32)
    n = 0
    for i, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if canonical(obj) != line:
            return False, n, f"line {i}: not canonical JSON"
        if obj.get("seq") != n:
            return False, n, f"line {i}: seq {obj.get('seq')} != {n}"
        if obj.get("prev") != prev.hex():
            return False, n, f"line {i}: prev mismatch"
        h = obj.pop("h"); obj.pop("prev")
        calc = chain_hash(prev, canonical(obj))
        if calc.hex() != h:
            return False, n, f"line {i}: hash mismatch"
        prev = calc
        n += 1
    return True, n, "ok"


# ----------------------------------------------------------------------------- temporal ensembling + help (RT-ML)
# core/temporal_ens.{c,h}: C mirror of ml/rollout.py TemporalEnsembler and the windowed ask rule (ML-1 items 2, 6).
_te_bound = False


def _te_lib() -> C.CDLL:
    global _te_bound
    L = lib()
    if not _te_bound:
        i64 = C.c_int64
        L.ls_te_init.argtypes = [C.c_void_p, C.c_double, C.c_int]; L.ls_te_init.restype = C.c_int
        L.ls_te_reset.argtypes = [C.c_void_p]; L.ls_te_reset.restype = None
        L.ls_te_add.argtypes = [C.c_void_p, i64, C.c_void_p]; L.ls_te_add.restype = C.c_uint32
        L.ls_te_add_d.argtypes = [C.c_void_p, i64, C.c_void_p]; L.ls_te_add_d.restype = C.c_uint32
        L.ls_te_action.argtypes = [C.c_void_p, i64, C.c_void_p]; L.ls_te_action.restype = C.c_uint32
        L.ls_te_plan.argtypes = [C.c_void_p, i64, i64, C.c_void_p, C.c_void_p]; L.ls_te_plan.restype = C.c_uint32
        L.ls_te_exp.argtypes = [C.c_double]; L.ls_te_exp.restype = C.c_double
        L.ls_te_np_sum.argtypes = [C.c_void_p, C.c_size_t]; L.ls_te_np_sum.restype = C.c_double
        L.ls_te_sizeof.restype = C.c_size_t
        L.ls_help_init.argtypes = [C.c_void_p, C.c_double, C.c_uint32, C.c_uint32]; L.ls_help_init.restype = C.c_int
        L.ls_help_reset_scores.argtypes = [C.c_void_p]; L.ls_help_reset_scores.restype = None
        L.ls_help_step.argtypes = [C.c_void_p, i64, C.c_float, C.POINTER(C.c_double)]; L.ls_help_step.restype = C.c_int
        L.ls_help_step_d.argtypes = [C.c_void_p, i64, C.c_double, C.POINTER(C.c_double)]
        L.ls_help_step_d.restype = C.c_int
        L.ls_help_set_refr_until.argtypes = [C.c_void_p, i64]; L.ls_help_set_refr_until.restype = None
        L.ls_help_sizeof.restype = C.c_size_t
        _te_bound = True
    return L


TE_MODES = {"te": 0, "latest": 1}


def te_exp(x: float) -> float:
    """ls_te_exp: libm-free exp used for the ACT weights."""
    return float(_te_lib().ls_te_exp(float(x)))


def np_sum_c(a) -> float:
    """ls_te_np_sum: numpy float64 pairwise add.reduce order, in C."""
    a = np.ascontiguousarray(a, np.float64)
    return float(_te_lib().ls_te_np_sum(a.ctypes.data, a.size))


class TemporalEnsemblerC:
    """C ACT temporal ensembler (ls_te_*). Same interface as ml.rollout.TemporalEnsembler (add/action/plan/reset)."""

    def __init__(self, horizon: int = H, m: float = -0.5, mode: str = "te"):
        if horizon != H:
            raise ValueError(f"C ensembler horizon is fixed at LS_H={H}")
        L = _te_lib()
        self.H, self.m, self.mode = H, float(m), mode
        self._s = C.create_string_buffer(L.ls_te_sizeof())
        if L.ls_te_init(self._s, self.m, TE_MODES[mode]) != 0:
            raise ValueError(f"ls_te_init rejected m={m} mode={mode}")

    def reset(self) -> None:
        _te_lib().ls_te_reset(self._s)

    def add(self, t: int, chunk) -> int:
        """chunk [H,NJ]: float32 arrays use ls_te_add (as policy_main), float64 use ls_te_add_d."""
        c = np.asarray(chunk)
        if c.dtype == np.float32:
            c = np.ascontiguousarray(c, np.float32).reshape(H * NJ)
            return int(_te_lib().ls_te_add(self._s, int(t), c.ctypes.data))
        c = np.ascontiguousarray(c, np.float64).reshape(H * NJ)
        return int(_te_lib().ls_te_add_d(self._s, int(t), c.ctypes.data))

    def action(self, t: int) -> np.ndarray:
        a = np.zeros(NJ, np.float64)
        if _te_lib().ls_te_action(self._s, int(t), a.ctypes.data) == 0:
            raise ValueError(f"no chunk covers tick {t}")
        return a

    def plan(self, t: int, upto: int | None = None) -> np.ndarray:
        out = np.zeros((H, NJ), np.float64)
        have = np.zeros(H, np.uint8)
        _te_lib().ls_te_plan(self._s, int(t), (2 ** 63 - 1) if upto is None else int(upto), out.ctypes.data,
                             have.ctypes.data)
        out[have == 0] = np.nan
        return out


class HelpDeciderC:
    """C windowed help decision (ls_help_*): sw = mean of last `window` scores; ask if sw > thr and t >= refr_until.
    threshold None => never ask."""

    def __init__(self, threshold: float | None, window: int = 3, refractory: int = 20):
        L = _te_lib()
        self._s = C.create_string_buffer(L.ls_help_sizeof())
        thr = -1.0 if threshold is None else float(threshold)
        if L.ls_help_init(self._s, thr, int(window), int(refractory)) != 0:
            raise ValueError("ls_help_init rejected arguments")

    def step(self, t: int, score: float, as_float32: bool = False) -> tuple[bool, float]:
        sw = C.c_double()
        if as_float32:
            ask = _te_lib().ls_help_step(self._s, int(t), float(score), C.byref(sw))
        else:
            ask = _te_lib().ls_help_step_d(self._s, int(t), float(score), C.byref(sw))
        return bool(ask), float(sw.value)

    def reset_scores(self) -> None:
        _te_lib().ls_help_reset_scores(self._s)

    def set_refr_until(self, t: int) -> None:
        _te_lib().ls_help_set_refr_until(self._s, int(t))
