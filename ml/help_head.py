"""Learned help heads (HELP-IQ): tiny ReLU MLP that scores "ask for help now" from what the runtime sees.

Features f_t (all available to runtime/policy_main.c, CONTRACTS §4/§5), float32, in this order:
  f[0..24]  xn = (x - in_mean) / in_std       x = ls_mlp_obs_to_input(obs) (25), in_mean/in_std from the .lsw
  f[25]     t / 400                           t = task tick (ticks since the task target appeared; episode tick)
  f[26]     sw / (1 + sw)                     sw = windowed §5 ensemble score (double, ls_help_push) - libm-free squash
`*_notime` heads drop f[25] (n_in = 26). Then z = (f - mu) / sd (float32) -> Linear/ReLU ... -> Linear -> logit.

Heads (labels; trained ONLY on the help_train pool, evalx/preregistration.yaml `help_iq`):
  risk       y_t = episode failed                     (SAFE arXiv:2506.09937; ThriftyDAgger arXiv:2109.08273 risk)
  askvalue   y_t = failed AND held ask+oracle from the next probed checkpoint recovers it (ghost forks;
             evalx.helpdata.label_recoverable) - a direct estimate of P(ask at t is JUSTIFIED / timely)

Bit-exactness: `forward_ref` is the float32 C operation order of core/help_head.c (per output o:
acc = b[o]; acc += W[o][i] * z[i] for i ascending; product and sum each rounded, -ffp-contract=off).

File `.lsh` (little-endian): char magic[8]="LSHELP01"; u32 n_in; u32 n_layers; u32 dims[n_layers+1];
u32 x_dim(=25); u32 use_time; f32 x_mean[25], x_std[25]; f32 mu[n_in], sd[n_in]; per layer f32 W[out][in], b[out];
f64 threshold; f64 t_scale(=400).
`.lsh` v2 (magic "LSHELP02", EVAL-2 hybrid detector, help_iq_hybrid): identical, plus a trailing f64 deadline_ticks:
ask also when the task tick reaches deadline_ticks (once per task) - "deadline OR head". A head without a deadline is
always written as LSHELP01, so existing files and loaders are unchanged.
`.lsh` v3 (magic "LSHELP03", conformal recoverability gate, evalx/preregistration_v2.yaml): the LSHELP02 layout
followed by u32 mode and u32 window_ticks. mode 0 = OR (identical to LSHELP02), mode 1 = AND ("deadline AND
recoverable"): ask only at task ticks t in [deadline, deadline + window_ticks] and only if logit > threshold, at most
once per task; no ask in that window while the task is still running -> one NEEDS_RESET event. Only a head with
mode/window set is written as LSHELP03, so LSHELP01/02 files are byte-identical to before.

Head kind `recoverable` (preregistration_v2 recoverability_head): failing train episodes only, policy ticks
60..320, y_t = the RESCUE label of the next probe (label_recoverable) - P(help works | failing).
"""
from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

MAGIC = b"LSHELP01"
MAGIC2 = b"LSHELP02"
MAGIC3 = b"LSHELP03"
MODE_OR, MODE_AND = 0, 1
X_DIM = 25
T_SCALE = 400.0


# ----------------------------------------------------------------------------- features
def features(X, ticks, sw, x_mean, x_std, use_time=True) -> np.ndarray:
    """[T, n_in] float32 features with the exact float32 ops of core/help_head.c."""
    X = np.asarray(X, np.float32)
    xm, xs = np.asarray(x_mean, np.float32), np.asarray(x_std, np.float32)
    xn = (X - xm) / xs                                    # float32 elementwise, same as C
    sw = np.asarray(sw, np.float64)
    q = np.where(np.isfinite(sw), sw / (1.0 + sw), np.nan).astype(np.float32)   # double then cast, as C
    cols = [xn]
    if use_time:
        cols.append((np.asarray(ticks, np.float32) / np.float32(T_SCALE))[:, None])
    cols.append(q[:, None])
    return np.concatenate(cols, 1).astype(np.float32)


class Head:
    def __init__(self, dims, Ws, bs, mu, sd, x_mean, x_std, use_time, threshold=float("nan"), deadline=-1.0,
                 mode=None, window=0):
        self.dims = list(dims)
        self.Ws = [np.asarray(w, np.float32) for w in Ws]
        self.bs = [np.asarray(b, np.float32) for b in bs]
        self.mu, self.sd = np.asarray(mu, np.float32), np.asarray(sd, np.float32)
        self.x_mean, self.x_std = np.asarray(x_mean, np.float32), np.asarray(x_std, np.float32)
        self.use_time = bool(use_time)
        self.threshold = float(threshold)
        self.deadline = float(deadline)      # < 0: no deadline (pure head)
        self.mode = mode                     # None: LSHELP01/02; MODE_OR / MODE_AND: LSHELP03
        self.window = int(window)            # AND mode: gate open for task ticks [deadline, deadline + window]

    @property
    def is_and(self) -> bool:
        return self.mode == MODE_AND

    def gate_open(self, t) -> bool:
        """AND mode: task tick t is inside [deadline, deadline + window]."""
        return self.is_and and self.deadline <= t <= self.deadline + self.window

    def gate_closed_after(self, t) -> bool:
        """AND mode: the gate window of this task has passed (t > deadline + window)."""
        return self.is_and and t > self.deadline + self.window

    def deadline_ticks(self):
        return int(self.deadline) if self.deadline >= 0 else None

    # ---- reference forward (bit-exact with C)
    def forward_ref(self, F: np.ndarray) -> np.ndarray:
        z = ((np.asarray(F, np.float32) - self.mu) / self.sd).astype(np.float32)
        h = z
        L = len(self.Ws)
        for l, (W, b) in enumerate(zip(self.Ws, self.bs)):
            acc = np.broadcast_to(b, (len(h), len(b))).astype(np.float32).copy()
            for i in range(W.shape[1]):
                acc = (acc + (W[:, i][None, :] * h[:, i:i + 1]).astype(np.float32)).astype(np.float32)
            h = np.where(acc > 0, acc, np.float32(0)).astype(np.float32) if l < L - 1 else acc
        return h[:, 0]

    def score_one(self, x, t, sw) -> float:
        F = features(np.asarray(x, np.float32)[None, :], [t], [sw], self.x_mean, self.x_std, self.use_time)
        return float(self.forward_ref(F)[0])

    def score_trace(self, X, ticks, sw, src=None) -> np.ndarray:
        F = features(X, ticks, sw, self.x_mean, self.x_std, self.use_time)
        s = np.full(len(F), np.nan, np.float64)
        ok = np.all(np.isfinite(F), 1)
        if src is not None:
            ok &= np.asarray(src) == 0
        if ok.any():
            s[ok] = self.forward_ref(F[ok]).astype(np.float64)
        return s

    # ---- file
    def to_bytes(self) -> bytes:
        n_in = self.dims[0]
        v3 = self.mode is not None
        assert not v3 or (self.deadline >= 0 and self.mode in (MODE_OR, MODE_AND) and self.window >= 0)
        v2 = self.deadline >= 0 and not v3
        out = (MAGIC3 if v3 else MAGIC2 if v2 else MAGIC) + struct.pack("<II", n_in, len(self.Ws)) + struct.pack(f"<{len(self.dims)}I", *self.dims)
        out += struct.pack("<II", X_DIM, int(self.use_time))
        out += self.x_mean.astype("<f4").tobytes() + self.x_std.astype("<f4").tobytes()
        out += self.mu.astype("<f4").tobytes() + self.sd.astype("<f4").tobytes()
        for W, b in zip(self.Ws, self.bs):
            out += W.astype("<f4").tobytes() + b.astype("<f4").tobytes()
        out += struct.pack("<dd", self.threshold, T_SCALE)
        if v2 or v3:
            out += struct.pack("<d", self.deadline)
        if v3:
            out += struct.pack("<II", int(self.mode), int(self.window))
        return out

    def save(self, path) -> Path:
        p = Path(path)
        p.write_bytes(self.to_bytes())
        return p

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Head":
        assert raw[:8] in (MAGIC, MAGIC2, MAGIC3), "bad magic"
        off = 8
        n_in, nl = struct.unpack_from("<II", raw, off); off += 8
        dims = list(struct.unpack_from(f"<{nl + 1}I", raw, off)); off += 4 * (nl + 1)
        xd, ut = struct.unpack_from("<II", raw, off); off += 8

        def arr(n):
            nonlocal off
            a = np.frombuffer(raw, "<f4", n, off).astype(np.float32)
            off += 4 * n
            return a
        xm, xs, mu, sd = arr(xd), arr(xd), arr(n_in), arr(n_in)
        Ws, bs = [], []
        for l in range(nl):
            Ws.append(arr(dims[l + 1] * dims[l]).reshape(dims[l + 1], dims[l]))
            bs.append(arr(dims[l + 1]))
        thr, ts = struct.unpack_from("<dd", raw, off); off += 16
        dl, mode, win = -1.0, None, 0
        if raw[:8] in (MAGIC2, MAGIC3):
            (dl,) = struct.unpack_from("<d", raw, off); off += 8
            assert dl >= 0
        if raw[:8] == MAGIC3:
            mode, win = struct.unpack_from("<II", raw, off); off += 8
            assert mode in (MODE_OR, MODE_AND) and win <= 100000
        assert off == len(raw) and ts == T_SCALE
        return cls(dims, Ws, bs, mu, sd, xm, xs, bool(ut), thr, dl, mode, win)

    @classmethod
    def load(cls, path) -> "Head":
        return cls.from_bytes(Path(path).read_bytes())


# ----------------------------------------------------------------------------- training
REC_TICKS = (60, 320)     # preregistration_v2 recoverability_head.rows


def training_set(eps, kind, x_mean, x_std, use_time):
    from evalx.helpdata import label_recoverable
    Fs, Ys, G = [], [], []
    for gi, e in enumerate(eps):
        F = features(e["X"], e["TICK"], e["SW"], x_mean, x_std, use_time)
        ok = (np.asarray(e["SRC"]) == 0) & np.all(np.isfinite(F), 1)
        if kind == "risk":
            y = np.full(len(F), 0.0 if e["success"] else 1.0, np.float32)
        elif kind == "askvalue":
            y = label_recoverable(e)
        elif kind == "recoverable":       # P(help works | failing): failing episodes only, ticks 60..320
            if e["success"]:
                continue
            y = label_recoverable(e)
            tk = np.asarray(e["TICK"])
            ok &= (tk >= REC_TICKS[0]) & (tk <= REC_TICKS[1])
        else:
            raise ValueError(kind)
        Fs.append(F[ok]); Ys.append(y[ok]); G.append(np.full(ok.sum(), gi))
    return np.concatenate(Fs), np.concatenate(Ys), np.concatenate(G)


def train(eps, kind, x_mean, x_std, use_time=True, hidden=(32, 32), epochs=60, lr=3e-3, weight_decay=1e-4,
          seed=0) -> Head:
    import torch
    F, Y, _ = training_set(eps, kind, x_mean, x_std, use_time)
    mu = F.mean(0).astype(np.float32)
    sd = (F.std(0) + 1e-6).astype(np.float32)
    Z = (F - mu) / sd
    torch.manual_seed(seed)
    dims = [F.shape[1], *hidden, 1]
    layers = []
    for i in range(len(dims) - 1):
        layers.append(torch.nn.Linear(dims[i], dims[i + 1]))
        if i < len(dims) - 2:
            layers.append(torch.nn.ReLU())
    net = torch.nn.Sequential(*layers)
    pos = float(Y.mean())
    pw = torch.tensor((1 - pos) / max(pos, 1e-6))
    opt = torch.optim.AdamW(net.parameters(), lr=lr, weight_decay=weight_decay)
    Zt, Yt = torch.tensor(Z), torch.tensor(Y)
    g = torch.Generator().manual_seed(seed)
    bs = 1024
    for ep in range(epochs):
        perm = torch.randperm(len(Zt), generator=g)
        for k in range(0, len(Zt), bs):
            idx = perm[k:k + bs]
            loss = torch.nn.functional.binary_cross_entropy_with_logits(net(Zt[idx])[:, 0], Yt[idx], pos_weight=pw)
            opt.zero_grad()
            loss.backward()
            opt.step()
    lin = [m for m in net if isinstance(m, torch.nn.Linear)]
    h = Head(dims, [m.weight.detach().numpy() for m in lin], [m.bias.detach().numpy() for m in lin], mu, sd,
             x_mean, x_std, use_time)
    with torch.no_grad():   # convergence report (weighted BCE as optimised, vs the best constant predictor)
        fin = float(torch.nn.functional.binary_cross_entropy_with_logits(net(Zt)[:, 0], Yt, pos_weight=pw))
        c = torch.full_like(Yt, float(np.log(max(pos, 1e-6) * float(pw) / max(1 - pos, 1e-6))))
        const = float(torch.nn.functional.binary_cross_entropy_with_logits(c, Yt, pos_weight=pw))
    h.train_info = {"rows": int(len(Y)), "positive_rate": pos, "final_weighted_bce": fin,
                    "constant_weighted_bce": const, "converged": bool(fin < const)}
    return h


# ----------------------------------------------------------------------------- C binding (core/help_head.c)
class CHead:
    """ctypes binding of core/help_head.c in build/host/libls_core (parity tests / tooling)."""

    def __init__(self, src):
        import ctypes as C
        from lspy import lockstep_c as lc
        L = lc.lib()
        L.ls_hh_load.argtypes = [C.c_void_p, C.c_void_p, C.c_size_t]
        L.ls_hh_load.restype = C.c_int
        L.ls_hh_score.argtypes = [C.c_void_p, C.c_void_p, C.c_int64, C.c_double]
        L.ls_hh_score.restype = C.c_float
        L.ls_hh_task_tick.argtypes = [C.c_void_p, C.c_int64, C.c_void_p]
        L.ls_hh_task_tick.restype = C.c_int64
        L.ls_hh_gate_state.argtypes = [C.c_void_p, C.c_int64]
        L.ls_hh_gate_state.restype = C.c_int
        L.ls_hh_and_decide.argtypes = [C.c_void_p, C.c_int64, C.c_float, C.POINTER(C.c_int)]
        L.ls_hh_and_decide.restype = C.c_int
        raw = src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
        self._L, self._C = L, C
        self._buf = (C.c_uint32 * ((len(raw) + 3) // 4))()      # 4-byte aligned, kept alive (not copied by C)
        C.memmove(self._buf, raw, len(raw))
        self._h = (C.c_uint8 * 1024)()                            # >= sizeof(ls_hh_t)
        rc = L.ls_hh_load(self._h, self._buf, len(raw))
        if rc != 0:
            raise ValueError(f"ls_hh_load: {rc}")
        self._task = (C.c_uint8 * 64)()

    def score(self, x, t, sw) -> np.float32:
        x = np.ascontiguousarray(x, np.float32)
        return np.float32(self._L.ls_hh_score(self._h, x.ctypes.data, int(t), float(sw)))

    def gate_state(self, t) -> int:
        """ls_hh_gate_state: 0 none (OR mode), 1 before, 2 open, 3 past."""
        return int(self._L.ls_hh_gate_state(self._h, int(t)))

    def and_decide(self, t, logit, done) -> int:
        """ls_hh_and_decide with a per-task ctypes c_int `done`: 0 nothing, 1 ASK, 2 NEEDS_RESET."""
        return int(self._L.ls_hh_and_decide(self._h, int(t), self._C.c_float(float(logit)), self._C.byref(done)))

    def task_tick(self, tick, target) -> int:
        tg = np.ascontiguousarray(target, np.float32)
        return int(self._L.ls_hh_task_tick(self._task, int(tick), tg.ctypes.data))
