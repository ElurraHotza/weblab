"""Data directories and tool discovery.

User data lives under WEBLAB_HOME (default ~/.local/share/weblab/), separate
from the installed package. Tools (mitmdump, firefox, geckodriver) are found on
PATH, then weblab setup 写入的 tools.json，再然后 Selenium 缓存。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent
ADDONS = PKG / "addons"
THEME_CSS = PKG / "ui_static" / "theme.css"


def _data_base() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser().resolve()
    return Path.home() / ".local" / "share"


def _default_home() -> Path:
    override = os.environ.get("WEBLAB_HOME", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return _data_base() / "weblab"


ROOT = _default_home()
RECORDINGS = ROOT / "recordings"
ARCHIVES = ROOT / "archives"
SESSIONS = ROOT / "sessions"
MITM_CONF = ROOT / ".mitmproxy"
PROFILES = ROOT / "profiles"
CA_PEM = MITM_CONF / "mitmproxy-ca-cert.pem"
TOOLS_JSON = ROOT / "tools.json"

DEFAULT_PORT = 8081


def _selenium_cache_root() -> Path:
    override = os.environ.get("SE_CACHE_PATH", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".cache" / "selenium"


def _read_tools() -> dict:
    if not TOOLS_JSON.is_file():
        return {}
    try:
        return json.loads(TOOLS_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _newest_file(root: Path, name: str) -> Path | None:
    if not root.is_dir():
        return None
    matches = [p for p in root.rglob(name) if p.is_file()]
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def find_selenium_manager() -> Path:
    """Locate selenium-manager shipped with the installed selenium package."""
    try:
        import selenium
    except ImportError as e:
        raise FileNotFoundError(
            "未安装 selenium。请先 pip install 'selenium>=4.15' 或重新安装 weblab。"
        ) from e
    pkg = Path(selenium.__file__).resolve().parent
    base = pkg / "webdriver" / "common"
    names = ("selenium-manager.exe", "selenium-manager")
    if os.name == "nt":
        plat_dirs = ["windows"]
    elif sys.platform == "darwin":
        plat_dirs = ["macos"]
    else:
        plat_dirs = ["linux"]
    candidates: list[Path] = []
    for d in plat_dirs:
        for n in names:
            candidates.append(base / d / n)
    for n in names:
        candidates.extend(pkg.rglob(n))
    seen: set[Path] = set()
    for c in candidates:
        try:
            c = c.resolve()
        except OSError:
            continue
        if c in seen:
            continue
        seen.add(c)
        if c.is_file():
            return c
    raise FileNotFoundError(
        "找不到 Selenium Manager（应随 selenium 包自带）。请升级：pip install -U 'selenium>=4.15'"
    )


def ensure_dirs() -> None:
    for p in (ROOT, RECORDINGS, ARCHIVES, SESSIONS, MITM_CONF, PROFILES):
        p.mkdir(parents=True, exist_ok=True)
    for p in (ROOT, RECORDINGS, ARCHIVES, SESSIONS, MITM_CONF, PROFILES):
        try:
            p.chmod(0o700)
        except OSError:
            pass


def _project_roots() -> list[Path]:
    """Possible project checkouts (editable / source tree) for venv fallback."""
    roots = []
    # package parent when running from a checkout (…/weblab-build/weblab/paths.py → …/weblab-build)
    roots.append(PKG.parent)
    try:
        roots.append(Path.cwd())
    except OSError:
        pass
    out, seen = [], set()
    for r in roots:
        r = r.resolve()
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _interpreter_bin_dir() -> Path:
    """Directory that holds console scripts for this interpreter.

    Do not resolve(sys.executable): in a venv, python is often a symlink to
    /usr/bin/python3, and resolve() would leave the venv.
    """
    if os.name == "nt":
        return Path(sys.prefix) / "Scripts"
    return Path(sys.prefix) / "bin"


def find_on_path_or_venv(name: str) -> str | None:
    # 1) same env as the running interpreter (pipx / pip install / active venv)
    bindir = _interpreter_bin_dir()
    for cand in (bindir / name, bindir / f"{name}.exe"):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    # 2) system PATH
    w = shutil.which(name)
    if w:
        return w
    # 3) development fallback: a venv sitting in the source checkout
    for root in _project_roots():
        for rel in (f"venv/bin/{name}", f".venv/bin/{name}", f".boxvenv/bin/{name}",
                    f"venv/Scripts/{name}.exe", f".venv/Scripts/{name}.exe"):
            p = root / rel
            if p.is_file():
                return str(p)
    return None


def find_mitmdump() -> str:
    p = find_on_path_or_venv("mitmdump")
    if p:
        return p
    raise FileNotFoundError(
        "找不到 mitmdump。请先安装本工具的依赖：pipx install . 或 "
        "pip install --user 'mitmproxy>=10,<13'，并确认 mitmdump 在 PATH 里。"
    )


def find_geckodriver() -> str:
    p = find_on_path_or_venv("geckodriver")
    if p:
        return p
    tools = _read_tools()
    tip = tools.get("geckodriver")
    if tip and Path(tip).is_file():
        return tip
    exe = "geckodriver.exe" if os.name == "nt" else "geckodriver"
    cached = _newest_file(_selenium_cache_root() / "geckodriver", exe)
    if cached:
        return str(cached)
    raise FileNotFoundError(
        "找不到 geckodriver。请运行：weblab setup\n"
        "（会用 Selenium Manager 自动下载；也可自行安装后放进 PATH）"
    )


_FIREFOX_CANDIDATES = (
    "firefox",
    "firefox-bin",
    "firefox-esr",
)


def find_firefox() -> str | None:
    """Return a Firefox binary path, or None if unknown."""
    for name in _FIREFOX_CANDIDATES:
        w = shutil.which(name)
        if w:
            # /usr/bin/firefox may be a snap wrapper; still usable as a launch name,
            # but geckodriver often prefers the real binary — keep the path.
            return w
    tools = _read_tools()
    tip = tools.get("firefox")
    if tip and Path(tip).is_file():
        return tip
    home = Path.home()
    extras = [
        Path("/usr/lib/firefox/firefox"),
        Path("/usr/lib64/firefox/firefox"),
        Path("/opt/firefox/firefox"),
        Path("/Applications/Firefox.app/Contents/MacOS/firefox"),
        home / "Applications" / "Firefox.app" / "Contents" / "MacOS" / "firefox",
        Path("/snap/firefox/current/usr/lib/firefox/firefox"),
        home / "snap" / "firefox" / "common" / ".local" / "share" / "firefox" / "firefox",
        # Windows
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Mozilla Firefox" / "firefox.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Mozilla Firefox" / "firefox.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Mozilla Firefox" / "firefox.exe",
    ]
    for p in extras:
        if not p or not str(p).strip("\\/"):
            continue
        if p.is_file() and (os.name == "nt" or os.access(p, os.X_OK)):
            return str(p)
    exe = "firefox.exe" if os.name == "nt" else "firefox"
    cached = _newest_file(_selenium_cache_root() / "firefox", exe)
    if cached:
        return str(cached)
    return None


def firefox_is_snap(binary: str | None) -> bool:
    if not binary:
        return False
    try:
        resolved = Path(binary).resolve().as_posix().lower()
    except OSError:
        resolved = binary.lower()
    return "/snap/" in resolved
