"""`make demo-host` — launch the real Lockstep processes on the host over real sockets,
supervise them, collect their logs into build/demo/ (evidence/demo/ only when asked: `make demo-host EVIDENCE=1`), verify what they wrote, and exit
non-zero on any failure. QNX-free; every artefact is labelled env HOST.

The process graph lives in a YAML config (default tools/demo_host.yaml) so component owners
can adjust command lines without touching this supervisor. Per process:

  name:      unique name (log file <out_dir>/logs/<name>.log)
  cmd:       argv list; placeholders {python} {root} {build_dir} {run_dir} {out_dir} {seed}
             plus any `vars:` from the config or `--set k=v` on the command line
  requires:  paths that must exist before launch (missing -> exit 2 naming the owner)
  owner:     who provides it (for the error message)
  ready:     {tcp: "host:port"} | {path: "<file or unix socket>"} | {log: "<regex>"} | omitted
  role:      "service" (default: must stay up until the driver finishes) or "driver"
             (its exit status is the demo result; exactly one driver)
  env:       extra environment

Top-level: free_ports (must be free before start), timeout_s (driver), chain_logs (globs in
out_dir that must be valid hash-chained decision logs), expect_files (globs that must exist).

Exit codes: 0 success; 1 a process failed / check failed / timeout; 2 a component is missing.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.common import REPO_ROOT, git_dirty, git_head, sha256_file  # noqa: E402
from tools.verify import verify_chain  # noqa: E402
from tools import sha256sums  # noqa: E402


class DemoError(Exception):
    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def log(msg: str) -> None:
    print(f"[demo-host] {msg}", flush=True)


def subst(x, vars_: dict):
    if isinstance(x, str):
        return x.format(**vars_)
    if isinstance(x, list):
        return [subst(i, vars_) for i in x]
    if isinstance(x, dict):
        return {k: subst(v, vars_) for k, v in x.items()}
    return x


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.2)
        return s.connect_ex((host, port)) != 0


def tcp_ready(addr: str) -> bool:
    host, port = addr.rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), timeout=0.2):
            return True
    except OSError:
        return False


class Proc:
    def __init__(self, spec: dict, out_dir: Path, env: dict):
        self.spec = spec
        self.name = spec["name"]
        self.role = spec.get("role", "service")
        self.log_path = out_dir / "logs" / f"{self.name}.log"
        self.env = env
        self.p: subprocess.Popen | None = None
        self.logf = None
        self.stopped_by_us = False

    def start(self, cwd: Path) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.logf = open(self.log_path, "wb")
        env = dict(self.env)
        env.update({k: str(v) for k, v in self.spec.get("env", {}).items()})
        log(f"start {self.name}: {' '.join(self.spec['cmd'])}")
        try:
            self.p = subprocess.Popen(self.spec["cmd"], cwd=cwd, env=env, stdout=self.logf,
                                      stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            raise DemoError(f"{self.name}: cannot exec {self.spec['cmd'][0]!r}: {e}", 2) from e

    def poll(self):
        return None if self.p is None else self.p.poll()

    def log_text(self) -> str:
        try:
            return self.log_path.read_text(errors="replace")
        except OSError:
            return ""

    def wait_ready(self, timeout: float) -> None:
        ready = self.spec.get("ready")
        if not ready:
            return
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            rc = self.poll()
            if rc is not None:
                raise DemoError(f"{self.name} exited with status {rc} before becoming ready; tail:\n{tail(self.log_text())}")
            if "tcp" in ready and tcp_ready(ready["tcp"]):
                return
            if "path" in ready and os.path.exists(ready["path"]):
                return
            if "log" in ready and re.search(ready["log"], self.log_text(), re.M):
                return
            time.sleep(0.05)
        raise DemoError(f"{self.name} not ready after {timeout:.0f}s (waiting for {ready}); tail:\n{tail(self.log_text())}")

    def stop(self, grace: float = 5.0) -> None:
        if self.p is None or self.p.poll() is not None:
            return
        self.stopped_by_us = True
        try:
            os.killpg(self.p.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            self.p.wait(grace)
        except subprocess.TimeoutExpired:
            log(f"{self.name} ignored SIGTERM; SIGKILL")
            try:
                os.killpg(self.p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.p.wait()

    def close(self) -> None:
        if self.logf:
            self.logf.close()


def tail(text: str, n: int = 15) -> str:
    return "\n".join("    | " + l for l in text.splitlines()[-n:])


def load_config(path: Path, overrides: dict) -> tuple[dict, dict]:
    cfg = yaml.safe_load(path.read_text())
    vars_ = {
        "python": sys.executable,
        "root": str(REPO_ROOT),
        "build_dir": os.environ.get("BUILD_DIR", str(REPO_ROOT / "build" / "host")),
        "seed": "1",
    }
    vars_.update({k: str(v) for k, v in (cfg.get("vars") or {}).items()})
    vars_.update(overrides)
    # second pass so vars may reference each other ({root}/...)
    for _ in range(3):
        vars_ = {k: v.format(**vars_) if isinstance(v, str) else v for k, v in vars_.items()}
    return cfg, vars_


def run(config: Path, overrides: dict, keep_out: bool = False) -> int:
    cfg, vars_ = load_config(config, overrides)
    out_dir = Path(vars_.get("out_dir", str(REPO_ROOT / "build" / "demo")))
    run_dir = Path(vars_.get("run_dir", "/tmp/lockstep-demo"))
    specs = [subst(p, vars_) for p in cfg["processes"]]
    drivers = [s for s in specs if s.get("role") == "driver"]
    if len(drivers) != 1:
        raise DemoError(f"config must define exactly one role: driver (found {len(drivers)})", 2)

    # 1. preflight: every component exists
    missing = []
    for s in specs:
        for r in s.get("requires", []):
            rp = Path(r) if os.path.isabs(r) else REPO_ROOT / r
            if not rp.exists():
                missing.append(f"  - {s['name']}: '{r}' missing (owner: {s.get('owner', '?')})")
    if missing:
        raise DemoError("components not available yet — nothing was run, nothing faked:\n" + "\n".join(missing), 2)
    for hp in cfg.get("free_ports", []):
        host, port = (hp.rsplit(":", 1) if isinstance(hp, str) else ("127.0.0.1", hp))
        if not port_free(host, int(port)):
            raise DemoError(f"port {host}:{port} already in use (stale emulator/QEMU?) — stop it and retry", 1)

    # 2. fresh output + run dirs
    if out_dir.exists() and not keep_out:
        shutil.rmtree(out_dir)
    (out_dir / "logs").mkdir(parents=True, exist_ok=True)
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["LS_RUN_DIR"] = str(run_dir)
    env["LS_OUT_DIR"] = str(out_dir)
    env["LS_SEED"] = str(vars_["seed"])

    procs = [Proc(s, out_dir, env) for s in specs]
    failure: str | None = None
    driver_rc = None
    timeout = float(cfg.get("timeout_s", 120))
    try:
        # 3. start in order, each must become ready
        for pr in procs:
            pr.start(REPO_ROOT)
            pr.wait_ready(float(pr.spec.get("ready_timeout_s", 30)))
            if pr.role == "service":
                log(f"{pr.name} ready")
        # 4. supervise until the driver exits
        driver = next(p for p in procs if p.role == "driver")
        t_end = time.monotonic() + timeout
        while True:
            driver_rc = driver.poll()
            if driver_rc is not None:
                break
            for pr in procs:
                if pr.role == "service" and pr.poll() is not None and not pr.spec.get("may_exit"):
                    raise DemoError(f"service {pr.name} died (status {pr.poll()}) while the driver was running; tail:\n{tail(pr.log_text())}")
            if time.monotonic() > t_end:
                raise DemoError(f"driver {driver.name} did not finish within {timeout:.0f}s")
            time.sleep(0.05)
        log(f"driver {driver.name} exited with status {driver_rc}")
        if driver_rc != 0:
            failure = f"driver {driver.name} failed (status {driver_rc}); tail:\n{tail(driver.log_text())}"
        # services must still be alive at the end (otherwise they died silently)
        for pr in procs:
            if pr.role == "service" and pr.poll() is not None and not pr.spec.get("may_exit"):
                failure = failure or f"service {pr.name} exited early (status {pr.poll()})"
    except DemoError as e:
        failure = str(e)
        if e.code == 2:
            raise
    finally:
        for pr in reversed(procs):
            pr.stop()
            pr.close()

    # 5. collect artefacts written into run_dir that the config asks for
    for pat in cfg.get("collect", []):
        for f in sorted(glob.glob(str(run_dir / pat))):
            shutil.copy2(f, out_dir / Path(f).name)

    # 6. post-run checks on what the processes wrote
    checks = []
    for pat in cfg.get("expect_files", []):
        hits = sorted(glob.glob(str(out_dir / pat)))
        checks.append({"check": f"exists:{pat}", "ok": bool(hits), "detail": f"{len(hits)} file(s)"})
    for pat in cfg.get("chain_logs", []):
        hits = sorted(glob.glob(str(out_dir / pat)))
        if not hits:
            checks.append({"check": f"chain:{pat}", "ok": False, "detail": "no decision log written"})
        for h in hits:
            ok, detail = verify_chain(Path(h))
            checks.append({"check": f"chain:{Path(h).name}", "ok": ok, "detail": detail})
    driver_result = None
    if cfg.get("driver_result"):
        dr_path = out_dir / cfg["driver_result"]
        try:
            driver_result = json.loads(dr_path.read_text())
        except (OSError, json.JSONDecodeError) as e:
            checks.append({"check": f"driver_result:{cfg['driver_result']}", "ok": False, "detail": str(e)})
        if driver_result is not None:
            checks.append({"check": "driver_result", "ok": driver_result.get("result") == "PASS",
                           "detail": "; ".join(driver_result.get("failures", [])) or "PASS"})
            head = (driver_result.get("log_head") or {}).get("head")
            for pat in cfg.get("chain_logs", []):
                for h in sorted(glob.glob(str(out_dir / pat))):
                    hs = {json.loads(l).get("h") for l in Path(h).read_text().splitlines() if l.strip()}
                    checks.append({"check": f"loghead_in_chain:{Path(h).name}", "ok": bool(head) and head in hs,
                                   "detail": f"console loghead {str(head)[:16]}… {'found' if head in hs else 'NOT found'}"})
    for c in checks:
        log(f"check {'PASS' if c['ok'] else 'FAIL'} {c['check']}: {c['detail']}")
    if failure is None and not all(c["ok"] for c in checks):
        failure = "post-run checks failed"

    # 7. manifest (no wall-clock fields) + SHA256SUMS
    manifest = {
        "schema": "lockstep/demo-run/v1",
        "env": "HOST",
        "result": "PASS" if failure is None else "FAIL",
        "failure": failure,
        "seed": int(vars_["seed"]) if str(vars_["seed"]).isdigit() else vars_["seed"],
        "commit": git_head(),
        "dirty": git_dirty(),
        "config": {"path": config.relative_to(REPO_ROOT).as_posix() if config.is_relative_to(REPO_ROOT) else str(config),
                   "sha256": sha256_file(config)},
        "processes": [{"name": p.name, "role": p.role,
                       "argv": [a.replace(str(REPO_ROOT), "<repo>") for a in p.spec["cmd"]],
                       "exit_status": p.p.returncode if p.p else None,
                       "stopped_by_supervisor": p.stopped_by_us,
                       "log": f"logs/{p.name}.log"} for p in procs],
        "checks": checks,
    }
    if driver_result is not None:
        manifest["driver"] = {k: driver_result.get(k) for k in ("summary", "args", "result", "failures")}
        manifest["driver"]["file"] = cfg["driver_result"]
    (out_dir / "run.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    sha256sums.write(out_dir)
    if failure:
        log("FAIL: " + failure)
        log(f"logs kept in {out_dir}")
        return 1
    log(f"PASS — artefacts in {out_dir}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the Lockstep host demo (real processes, real sockets).")
    ap.add_argument("--config", default=str(REPO_ROOT / "tools" / "demo_host.yaml"))
    ap.add_argument("--seed", default="1")
    ap.add_argument("--set", action="append", default=[], metavar="K=V", help="override a config var")
    ap.add_argument("--keep-out", action="store_true", help="do not wipe out_dir first")
    a = ap.parse_args(argv)
    overrides = {"seed": str(a.seed)}
    for kv in a.set:
        k, _, v = kv.partition("=")
        overrides[k] = v
    try:
        return run(Path(a.config).resolve(), overrides, a.keep_out)
    except DemoError as e:
        log(("MISSING: " if e.code == 2 else "FAIL: ") + str(e))
        return e.code


if __name__ == "__main__":
    sys.exit(main())
