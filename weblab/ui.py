"""Local WebLab control panel: click instead of typing CLI commands."""
from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urlparse

from . import __version__
from .paths import PKG, SESSIONS, THEME_CSS, ensure_dirs
from .util import free_port, log

STATIC = PKG / "ui_static"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class JobState:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.cmd = ""
        self.log = ""
        self.exit_code: int | None = None
        self.session_dir: Path | None = None
        self.started = 0.0
        self.phase = "idle"  # idle|starting|running|stopping

    def snapshot(self) -> dict:
        with self.lock:
            running = self.proc is not None and self.proc.poll() is None
            if self.phase == "starting" and not running:
                # still spawning
                running_flag = True
            elif self.phase == "stopping":
                running_flag = True
            else:
                running_flag = running or self.phase == "starting"
            return {
                "running": bool(running_flag and self.phase != "idle"),
                "phase": self.phase,
                "cmd": self.cmd,
                "log": self.log[-120000:],
                "exit_code": None if running_flag else self.exit_code,
                "session_dir": str(self.session_dir) if self.session_dir else None,
            }

    def append(self, text: str) -> None:
        with self.lock:
            self.log += text

    def start(self, cmd: str, argv: list[str], session_dir: Path | None = None) -> None:
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                raise RuntimeError("已有任务在跑，请先结束")
            self.cmd = cmd
            self.log = (self.log or "") + f"$ {' '.join(argv)}\n"
            self.exit_code = None
            self.session_dir = session_dir
            self.started = time.time()
            self.phase = "starting"
        # Never hold the lock across Popen — it can block and freeze /api/jobs/current.
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        proc = subprocess.Popen(
            argv,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        with self.lock:
            self.proc = proc
            self.phase = "running"
        threading.Thread(target=self._pump, args=(proc, cmd), daemon=True).start()

    def _pump(self, proc: subprocess.Popen, cmd: str) -> None:
        assert proc.stdout
        try:
            for line in proc.stdout:
                self.append(line)
                if cmd == "record" and line.lstrip().startswith("session:"):
                    path = Path(line.split(":", 1)[1].strip()).resolve()
                    if path.parent == SESSIONS.resolve() and (path / "meta.json").is_file():
                        with self.lock:
                            self.session_dir = path
        finally:
            code = proc.wait()
            with self.lock:
                self.exit_code = code
                self.phase = "idle"
                self.log += f"\n[exit {code}]\n"

    def soft_stop_record(self) -> bool:
        with self.lock:
            session = self.session_dir
            if self.cmd != "record" or self.phase != "running" or not session or not (session / ".ready").is_file():
                return False
            try:
                (session / ".stop").touch()
            except OSError as e:
                self.log += f"\n[ui] 写 .stop 失败: {e}\n"
                return False
            else:
                self.phase = "stopping"
                self.log += f"\n[ui] 已请求停止录制 → {session}\n[ui] 正在生成 actions.json / timeline.md…\n"
                return True

    def stop(self, force: bool = True) -> None:
        with self.lock:
            proc = self.proc
            cmd = self.cmd
            if proc is None or proc.poll() is not None:
                return
        if cmd == "record":
            self.soft_stop_record()
        with self.lock:
            if self.proc is not proc or proc.poll() is not None:
                return
            self.phase = "stopping"
        if not force:
            if cmd != "record":
                try:
                    proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
                except OSError:
                    with self.lock:
                        if self.proc is proc and proc.poll() is None:
                            self.phase = "running"
                    raise
            return
        pid = proc.pid
        self.append(f"\n[ui] 强制结束 pid={pid}…\n")

        def _kill():
            try:
                if os.name == "nt":
                    try:
                        proc.send_signal(signal.CTRL_BREAK_EVENT)
                    except Exception:
                        pass
                    time.sleep(0.8)
                    if proc.poll() is None:
                        subprocess.run(
                            ["taskkill", "/PID", str(pid), "/T", "/F"],
                            capture_output=True, timeout=3,
                            creationflags=CREATE_NO_WINDOW,
                        )
                else:
                    try:
                        proc.send_signal(signal.SIGINT)
                    except Exception:
                        pass
                    time.sleep(0.8)
                    if proc.poll() is None:
                        proc.kill()
            except Exception as e:
                with self.lock:
                    if self.proc is proc and self.phase == "stopping":
                        self.log += f"\n[ui] 结束任务失败: {e}\n"

        threading.Thread(target=_kill, daemon=True).start()


JOB = JobState()


def _session_meta(path: Path) -> dict:
    meta = {}
    mp = path / "meta.json"
    if mp.exists():
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                meta = data
        except (OSError, ValueError):
            pass
    return {
        "name": path.name,
        "path": str(path),
        "site": meta.get("site"),
        "url": meta.get("url"),
        "started": meta.get("started"),
        "ended": meta.get("ended"),
        "actions": meta.get("actions"),
        "requests": meta.get("requests"),
    }


def list_sessions() -> list[dict]:
    ensure_dirs()
    if not SESSIONS.is_dir():
        return []
    items = []
    for p in SESSIONS.iterdir():
        if not p.is_dir() or p.resolve().parent != SESSIONS.resolve():
            continue
        if not (p / "meta.json").exists() and not (p / "traffic.flows").exists():
            continue
        info = _session_meta(p)
        try:
            info["mtime"] = p.stat().st_mtime
        except OSError:
            info["mtime"] = 0
        items.append(info)
    items.sort(key=lambda x: x.get("mtime") or 0, reverse=True)
    return items


def _session_dir(name: str) -> Path:
    if not name or Path(name).name != name:
        raise FileNotFoundError("会话不存在")
    root = (SESSIONS / name).resolve()
    if root.parent != SESSIONS.resolve() or not root.is_dir():
        raise FileNotFoundError("会话不存在")
    return root


def session_artifacts(name: str) -> list[dict]:
    root = _session_dir(name)
    cands = [
        ("解析页面（index.html）", root / "dissect" / "index.html"),
        ("解析报告（report.md）", root / "dissect" / "report.md"),
        ("操作时间线", root / "timeline.md"),
        ("操作回放报告", root / "replay_actions" / "report.md"),
        ("录制信息（meta.json）", root / "meta.json"),
    ]
    out = []
    shots = sorted((root / "replay_actions").glob("step_*.png")) if (root / "replay_actions").is_dir() else []
    for label, p in cands + [(p.name, p) for p in shots[:6]]:
        target = p.resolve()
        if p.is_file() and target.is_relative_to(root) and target.suffix == p.suffix:
            artifact = {"label": label, "path": str(p)}
            report = target.parent / "dissect.json"
            if (target == root / "dissect" / "index.html" and report.resolve() == report
                    and report.is_file()):
                artifact["url"] = "/reports/" + quote(name, safe="") + "/index.html"
            out.append(artifact)
    return out


def _weblab_argv(*args: str) -> list[str]:
    return [sys.executable, "-m", "weblab", *args]


def cleanup_stale_recorders() -> list[str]:
    """Remove leftover readiness markers from completed recordings."""
    notes: list[str] = []
    if SESSIONS.is_dir():
        for p in SESSIONS.iterdir():
            ready = p / ".ready"
            if p.resolve().parent != SESSIONS.resolve() or not ready.is_file():
                continue
            try:
                meta = json.loads((p / "meta.json").read_text(encoding="utf-8"))
                if isinstance(meta, dict) and meta.get("ended"):
                    ready.unlink(missing_ok=True)
                    notes.append(f"清理已结束会话的标记: {p.name}")
            except (OSError, ValueError):
                pass
    return notes


def _start_job_worker(payload: dict) -> None:
    cmd = (payload.get("cmd") or "").strip()
    try:
        if cmd == "doctor":
            JOB.start("doctor", _weblab_argv("doctor"))
            return

        if cmd == "record":
            site = (payload.get("site") or "").strip()
            url = (payload.get("url") or "").strip()
            mode = (payload.get("mode") or "proxy").strip()
            if not site and not url:
                raise ValueError("需要 site 或 url")
            argv = _weblab_argv("record", "--mode", mode)
            if site:
                argv += ["--site", site]
            if url:
                argv += ["--url", url]
            if payload.get("open", True):
                argv += ["--open"]
            JOB.start("record", argv)
            return

        name = (payload.get("session") or "").strip()
        if not name:
            raise ValueError("需要 session")
        path = _session_dir(name)
        if cmd == "dissect":
            JOB.start("dissect", _weblab_argv("dissect", str(path)), session_dir=path)
            return
        if cmd == "replay-actions":
            argv = _weblab_argv("replay-actions", str(path))
            if payload.get("show"):
                argv.append("--show")
            JOB.start("replay-actions", argv, session_dir=path)
            return
        if cmd == "replay-site":
            JOB.start("replay-site", _weblab_argv("replay-site", str(path)), session_dir=path)
            return
        raise ValueError(f"未知命令: {cmd}")
    except Exception as e:
        with JOB.lock:
            JOB.log += f"\n[ui] 启动失败: {e}\n"
            JOB.phase = "idle"


def queue_job(payload: dict) -> None:
    cmd = (payload.get("cmd") or "").strip()
    if cmd not in ("doctor", "record", "dissect", "replay-actions", "replay-site"):
        raise ValueError("未知任务")
    if cmd == "record" and not ((payload.get("site") or "").strip() or (payload.get("url") or "").strip()):
        raise ValueError("需要 site 或 url")
    if cmd in ("dissect", "replay-actions", "replay-site") and not (payload.get("session") or "").strip():
        raise ValueError("需要 session")
    with JOB.lock:
        if JOB.phase != "idle" or (JOB.proc is not None and JOB.proc.poll() is None):
            raise RuntimeError("已有任务正在运行")
        JOB.phase = "starting"
        JOB.cmd = cmd
        JOB.log = f"[ui] 已接受任务: {cmd}\n"
        JOB.exit_code = None
        JOB.session_dir = None
    threading.Thread(target=_start_job_worker, args=(payload,), daemon=True).start()


def open_path(raw: str, workbench: str = "") -> Path:
    p = Path(raw).expanduser().resolve()
    root = SESSIONS.resolve()
    if not p.is_relative_to(root) or p == root:
        raise PermissionError("只能打开会话产物")
    candidates = session_artifacts(p.relative_to(root).parts[0])
    artifact = next((candidate for candidate in candidates if Path(candidate["path"]).resolve() == p), None)
    if artifact is None:
        raise PermissionError("只能打开会话产物")
    if workbench and artifact.get("url"):
        webbrowser.open(workbench + artifact["url"])
    elif os.name == "nt":
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return p


class Handler(BaseHTTPRequestHandler):
    server_version = f"WebLabUI/{__version__}"
    # Avoid hanging forever if client disappears
    timeout = 15

    def log_message(self, fmt, *args):
        return

    def _json(self, code: int, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _local_request(self) -> bool:
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update(("127.0.0.1", "localhost"))
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host not in allowed or (origin is not None and origin != f"http://{host}"):
            self._json(403, {"error": "请从本机 WebLab 地址访问"})
            return False
        return True

    def _content(self, body: bytes, content_type: str, *, policy: str = ""):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if policy:
            self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(body)

    def _report(self, path: str):
        parts = path.split("/")
        if len(parts) != 4:
            return self._json(404, {"error": "解析文件不存在"})
        name, filename = unquote(parts[2]), parts[3]
        try:
            directory = _session_dir(name) / "dissect"
            if directory.resolve() != directory:
                raise FileNotFoundError
            if filename == "index.html":
                if not (directory / "index.html").is_file():
                    raise FileNotFoundError
                report = directory / "dissect.json"
                if report.resolve() != report:
                    raise FileNotFoundError
                result = json.loads(report.read_text(encoding="utf-8"))
                if not isinstance(result, dict) or not result.get("states"):
                    return self._json(422, {"error": "解析报告格式无效"})
                from .dissect import render_html

                nonce = secrets.token_urlsafe(18)
                back = "/?" + urlencode({"session": name}) + "#dissect"
                policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; "
                          "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                markup = render_html(result, workbench_url=back, nonce=nonce)
                return self._content(markup.encode("utf-8"), "text/html; charset=utf-8", policy=policy)

            if re.fullmatch(r"state_[0-9]+\.png", filename):
                content_type = "image/png"
            elif re.fullmatch(r"state_[0-9]+-dom\.html\.txt", filename):
                content_type = "text/plain; charset=utf-8"
            else:
                raise FileNotFoundError
            asset = directory / filename
            if asset.resolve() != asset:
                raise FileNotFoundError
            return self._content(asset.read_bytes(), content_type)
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            return self._json(404, {"error": "解析文件不存在"})
        except (UnicodeError, json.JSONDecodeError):
            return self._json(422, {"error": "解析报告格式无效"})

    def do_GET(self):
        if not self._local_request():
            return
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            html = (STATIC / "index.html").read_bytes().replace(b"/*__THEME__*/", THEME_CSS.read_bytes())
            html = html.replace(b"<!--__VERSION__-->", escape(__version__).encode("utf-8"))
            return self._content(html, "text/html; charset=utf-8")
        if u.path.startswith("/reports/"):
            return self._report(u.path)
        if u.path == "/api/sessions":
            return self._json(200, {"sessions": list_sessions()})
        if u.path.startswith("/api/sessions/"):
            name = unquote(u.path[len("/api/sessions/"):])
            try:
                return self._json(200, {"name": name, "artifacts": session_artifacts(name)})
            except FileNotFoundError as e:
                return self._json(404, {"error": str(e)})
        if u.path == "/api/jobs/current":
            return self._json(200, JOB.snapshot())
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        if not self._local_request():
            return
        if self.headers.get_content_type() != "application/json":
            return self._json(415, {"error": "请求必须为 JSON"})
        u = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 65536:
                return self._json(413, {"error": "请求内容过大"})
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return self._json(400, {"error": "无效的 JSON 请求"})
        if not isinstance(payload, dict):
            return self._json(400, {"error": "请求必须为 JSON 对象"})
        if u.path == "/api/open":
            try:
                p = open_path(payload.get("path") or "", "http://" + self.headers["Host"])
                return self._json(200, {"ok": True, "path": str(p)})
            except (OSError, ValueError, TypeError) as e:
                return self._json(400, {"error": str(e)})
        if u.path == "/api/jobs":
            try:
                queue_job(payload)
                return self._json(200, {"ok": True, "accepted": True, **JOB.snapshot()})
            except Exception as e:
                return self._json(400, {"error": str(e)})
        if u.path == "/api/jobs/stop":
            force = bool(payload.get("force", True))
            if force:
                JOB.stop(force=True)
            elif JOB.snapshot().get("cmd") == "record":
                if not JOB.soft_stop_record():
                    return self._json(400, {"error": "录制尚未就绪或已经停止"})
            else:
                try:
                    JOB.stop(force=False)
                except OSError as e:
                    return self._json(400, {"error": str(e)})
            return self._json(200, {"ok": True, **JOB.snapshot()})
        if u.path == "/api/cleanup":
            notes = cleanup_stale_recorders() or ["没有已结束会话的残留标记"]
            return self._json(200, {"ok": True, "cleanup": notes, **JOB.snapshot()})
        return self._json(404, {"error": "not found"})


def cmd_ui(args) -> int:
    host = getattr(args, "host", "127.0.0.1")
    if host not in ("127.0.0.1", "localhost"):
        log("本地控制台只接受 127.0.0.1 或 localhost")
        return 2
    ensure_dirs()
    preferred = getattr(args, "port", None) or 8765
    port = free_port(preferred)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    url = f"http://{host}:{port}/"
    log(f"WebLab UI  v{__version__}")
    print(f"\n=== WebLab 控制台 ===\n打开: {url}\n数据目录 sessions: {SESSIONS}\nCtrl+C 结束\n")
    if not getattr(args, "no_open", False):
        threading.Timer(0.6, lambda: webbrowser.open(url + "?v=fix")).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
        log("UI 已停止")
    finally:
        httpd.server_close()
        JOB.stop()
    return 0
