"""Offline website replay through a local mitmdump addon."""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from .flowsutil import resolve_source
from .paths import ADDONS, MITM_CONF, ensure_dirs, find_mitmdump
from .util import free_port, log, stop_pid


def replay_cmd(flows: Path, port: int, misses: Path, reqlog: Path | None, strict: bool = False,
               documents: Path | None = None) -> list[str]:
    cmd = [find_mitmdump(), "--listen-host", "127.0.0.1", "--listen-port", str(port),
           "--set", f"confdir={MITM_CONF}", "--set", f"weblab_archive={flows}",
           "--set", "connection_strategy=lazy", "--set", "upstream_cert=false", "--set", "http3=false",
           "-s", str(ADDONS / "offline_replay.py"), "--set", f"weblab_misses_log={misses}", "--quiet"]
    if reqlog:
        cmd += ["--set", f"weblab_reqlog={reqlog}"]
    if strict:
        cmd += ["--set", "weblab_strict=true"]
    if documents:
        cmd += ["--set", f"weblab_documents={documents}"]
    return cmd


class ReplayProxy:
    """Background offline replay proxy (context manager)."""

    def __init__(self, flows: Path, workdir: Path, port: int = 0, strict: bool = False,
                 documents: list[int] | None = None):
        self.flows, self.workdir = flows, workdir
        self.port = free_port(port or None)
        self.misses = workdir / "misses.log"
        self.reqlog = workdir / "replay_requests.jsonl"
        self.strict = strict
        self.documents = documents
        self.proc = None

    def __enter__(self):
        self.workdir.mkdir(parents=True, exist_ok=True)
        for p in (self.misses, self.reqlog):
            p.unlink(missing_ok=True)
        plan = None
        if self.documents:
            plan = self.workdir / "documents.json"
            plan.write_text(json.dumps(self.documents), encoding="utf-8")
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with open(self.workdir / "mitm_replay.log", "w") as lf:
            self.proc = subprocess.Popen(
                replay_cmd(self.flows, self.port, self.misses, self.reqlog, self.strict, plan),
                stdout=lf, stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"), creationflags=creationflags,
            )
        for _ in range(150):
            if self.proc.poll() is not None:
                raise RuntimeError("回放代理退出: " + (self.workdir / "mitm_replay.log").read_text(encoding="utf-8", errors="replace")[-600:])
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.3).close()
                return self
            except OSError:
                time.sleep(0.2)
        stop_pid(self.proc.pid)
        raise RuntimeError("回放代理未启动")

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            stop_pid(self.proc.pid)
            self.proc.wait(timeout=5)
        return False

    def requests_since(self, ts_ms: int, until_ms: int | None = None) -> list[dict]:
        out = []
        if self.reqlog.exists():
            for ln in self.reqlog.read_text(encoding="utf-8", errors="replace").split("\n"):
                if not ln.strip():
                    continue
                try:
                    r = json.loads(ln)
                except Exception:
                    continue
                if r["ts"] >= ts_ms and (until_ms is None or r["ts"] < until_ms):
                    out.append(r)
        return out


def cmd_replay(args) -> int:
    ensure_dirs()
    try:
        src = resolve_source(args.archive)
    except FileNotFoundError as e:
        log(str(e))
        return 1
    port = free_port(args.port)
    work = src["dir"] if src["kind"] != "session" else src["dir"] / "replay_site"
    work.mkdir(parents=True, exist_ok=True)
    misses, reqlog = work / "misses.log", work / "replay_requests.jsonl"
    misses.unlink(missing_ok=True)
    print(f"\n=== weblab replay-site（离线，不连上游）===\n档案: {src['flows']}\n代理: 127.0.0.1:{port}\n"
          f"未命中: {misses}\n浏览器走这个代理、信任 weblab CA，打开录制时的原网址即可。Ctrl+C 结束。\n")
    creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen(
        replay_cmd(src["flows"], port, misses, reqlog, args.strict),
        start_new_session=(os.name != "nt"),
        creationflags=creationflags,
    )

    def _cleanup(*_):
        if proc.poll() is None:
            try:
                if os.name == "nt":
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    proc.send_signal(signal.SIGINT)
            except (OSError, ValueError, AttributeError):
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
        n = len(misses.read_text(encoding="utf-8", errors="replace").splitlines()) if misses.exists() else 0
        log(f"未命中 {n} 条 → {misses}")
        sys.exit(0)

    signal.signal(signal.SIGINT, _cleanup)
    if hasattr(signal, "SIGTERM"):
        try:
            signal.signal(signal.SIGTERM, _cleanup)
        except (OSError, ValueError):
            pass
    return proc.wait()
