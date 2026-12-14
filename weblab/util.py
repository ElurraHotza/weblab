from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def free_port(preferred: int | None = None) -> int:
    if preferred is not None:
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", preferred))
            s.close()
            return preferred
        except OSError:
            s.close()
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def detect_iface() -> str:
    r = subprocess.run(["ip", "-br", "addr"], text=True, capture_output=True)
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] != "lo" and parts[1] == "UP":
            return parts[0]
    return "enp0s3"


def stop_pid(pid: int, grace: float = 5.0) -> None:
    if not pid:
        return
    if os.name == "nt":
        # os.kill(pid, 0) / SIGKILL are unreliable or missing on Windows.
        subprocess.run(["taskkill", "/PID", str(pid), "/T"], capture_output=True, timeout=max(grace, 1))
        deadline = time.time() + grace
        while time.time() < deadline:
            alive = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, errors="replace"
            )
            if str(pid) not in (alive.stdout or ""):
                return
            time.sleep(0.2)
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=5)
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.time() + grace
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
            time.sleep(0.2)
        except ProcessLookupError:
            return
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def host_matches_site(host: str, site: str) -> bool:
    host = (host or "").lower().rstrip(".")
    site = site.lower().lstrip(".").rstrip(".")
    if not host or not site:
        return False
    return host == site or host.endswith("." + site)


def url_host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def header_value(headers, name: str) -> str:
    if headers is None:
        return ""
    target = name.lower()
    try:
        # mitmproxy Headers
        if hasattr(headers, "get"):
            v = headers.get(name) or headers.get(target)
            if v is None and hasattr(headers, "items"):
                for k, val in headers.items():
                    if str(k).lower() == target:
                        return str(val)
            return "" if v is None else str(v)
    except Exception:
        pass
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == target:
                return str(v)
    return ""


def referer_or_origin_matches(flow_req, site: str) -> bool:
    ref = header_value(getattr(flow_req, "headers", None), "Referer")
    ori = header_value(getattr(flow_req, "headers", None), "Origin")
    for v in (ref, ori):
        if v and host_matches_site(url_host(v), site):
            return True
    return False


def safe_relpath_from_url(url: str) -> str:
    u = urlparse(url)
    host = u.hostname or "unknown"
    path = u.path or "/"
    if path.endswith("/"):
        path = path + "index"
    # flatten query lightly for uniqueness
    q = ""
    if u.query:
        q = "__" + re.sub(r"[^A-Za-z0-9._-]+", "_", u.query)[:80]
    raw = f"{host}{path}{q}"
    raw = re.sub(r"[^A-Za-z0-9._/-]+", "_", raw)
    raw = raw.replace("..", "_")
    if len(raw) > 180:
        raw = raw[:140] + "_" + sha256_bytes(url.encode())[:16]
    return raw


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def content_type_short(ct: str) -> str:
    ct = (ct or "").split(";")[0].strip().lower()
    if not ct:
        return "unknown"
    if "json" in ct:
        return "json"
    if "html" in ct:
        return "html"
    if "javascript" in ct or ct.endswith("ecmascript"):
        return "js"
    if "css" in ct:
        return "css"
    if ct.startswith("image/"):
        return "image"
    if ct.startswith("font/") or "woff" in ct:
        return "font"
    if "text/" in ct:
        return "text"
    return ct
