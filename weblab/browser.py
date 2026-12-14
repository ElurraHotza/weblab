"""Minimal W3C WebDriver client for Firefox + geckodriver, plus a dedicated
profile builder (CA imported only into that profile)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from .paths import CA_PEM, PROFILES, find_firefox, find_geckodriver, firefox_is_snap
from .util import free_port, log, stop_pid

ELEM = "element-6066-11e4-a52e-4f735466cecf"


def find_nss_certutil() -> str | None:
    """Mozilla NSS certutil only — not Windows system32\\certutil.exe."""
    w = shutil.which("certutil")
    if not w:
        return None
    if os.name == "nt":
        low = w.replace("/", "\\").lower()
        if low.endswith("\\system32\\certutil.exe") or low.endswith("\\syswow64\\certutil.exe"):
            return None
        r = subprocess.run([w, "-H"], capture_output=True, text=True, errors="replace")
        help_txt = (r.stdout or "") + (r.stderr or "")
        if "-d database" not in help_txt.lower() and "CertUtil:" in help_txt:
            return None
    return w


def write_profile(profile: Path, proxy_port: int | None = None, no_cache: bool = True) -> Path:
    if profile.exists():
        shutil.rmtree(profile)
    profile.mkdir(parents=True)
    prefs = {
        "network.http.http3.enable": False,
        "network.http.http3.enable_0rtt": False,
        "app.update.enabled": False, "app.update.auto": False,
        "browser.shell.checkDefaultBrowser": False,
        "browser.startup.homepage": "about:blank", "browser.startup.page": 0,
        "browser.sessionstore.resume_from_crash": False,
        "datareporting.policy.dataSubmissionEnabled": False,
        "toolkit.telemetry.enabled": False,
        "browser.aboutwelcome.enabled": False,
        "signon.rememberSignons": False,
        "dom.webnotifications.enabled": False, "geo.enabled": False,
        "browser.tabs.warnOnClose": False,
        "dom.disable_open_during_load": False,
        "browser.safebrowsing.malware.enabled": False,
        "browser.safebrowsing.phishing.enabled": False,
        "extensions.getAddons.cache.enabled": False,
        "network.captive-portal-service.enabled": False,
        "network.connectivity-service.enabled": False,
        # keep Firefox's own background traffic (remote settings, telemetry, prefetch) out of
        # the recording / replay so only the target site shows up
        "services.settings.server": "http://127.0.0.1:9/",
        "toolkit.telemetry.unified": False, "toolkit.telemetry.server": "",
        "datareporting.healthreport.uploadEnabled": False,
        "app.normandy.enabled": False, "app.shield.optoutstudies.enabled": False,
        "browser.newtabpage.activity-stream.feeds.telemetry": False,
        "browser.newtabpage.activity-stream.feeds.topsites": False,
        "browser.newtabpage.activity-stream.feeds.section.topstories": False,
        "browser.newtabpage.enabled": False,
        "browser.safebrowsing.downloads.enabled": False,
        "browser.safebrowsing.provider.mozilla.updateURL": "",
        "browser.safebrowsing.provider.google4.updateURL": "",
        "browser.safebrowsing.provider.google.updateURL": "",
        "extensions.update.enabled": False, "extensions.blocklist.enabled": False,
        "browser.search.update": False, "browser.search.suggest.enabled": False,
        "network.prefetch-next": False, "network.dns.disablePrefetch": True,
        "network.predictor.enabled": False,
        "security.OCSP.enabled": 0, "security.remote_settings.crlite_filters.enabled": False,
        "media.gmp-manager.updateEnabled": False,
        "browser.ping-centre.telemetry": False,
        "identity.fxaccounts.enabled": False,
    }
    if no_cache:
        prefs.update({"browser.cache.disk.enable": False, "browser.cache.memory.enable": False})
    if proxy_port:
        prefs.update({"network.proxy.type": 1, "network.proxy.http": "127.0.0.1",
                      "network.proxy.http_port": proxy_port, "network.proxy.ssl": "127.0.0.1",
                      "network.proxy.ssl_port": proxy_port,
                      "network.proxy.no_proxies_on": "localhost, 127.0.0.1"})
    else:
        prefs["network.proxy.type"] = 0
    lines = [f'user_pref({json.dumps(k)}, {json.dumps(v)});' for k, v in prefs.items()]
    (profile / "user.js").write_text("\n".join(lines) + "\n", encoding="utf-8")
    cu = find_nss_certutil()
    if CA_PEM.exists() and cu:
        subprocess.run([cu, "-N", "-d", f"sql:{profile}", "--empty-password"], capture_output=True)
        r = subprocess.run([cu, "-A", "-n", "weblab-mitmproxy", "-t", "C,,", "-i", str(CA_PEM),
                            "-d", f"sql:{profile}"], capture_output=True, text=True)
        if r.returncode != 0:
            log("NSS certutil 导入 CA 失败: " + (r.stderr or r.stdout)[:200])
    return profile


class WebDriver:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"
        self.sid = None

    def _req(self, method, path, body=None, timeout=60):
        data = None if body is None else json.dumps(body).encode()
        r = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            r.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                out = json.loads(resp.read().decode() or "null")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path} -> {e.code}: {e.read().decode(errors='replace')[:600]}") from e
        return out.get("value") if isinstance(out, dict) and "value" in out else out

    def s(self, p=""):
        return f"/session/{self.sid}{p}"

    def new_session(self, caps):
        v = self._req("POST", "/session", {"capabilities": {"alwaysMatch": caps}}, timeout=120)
        self.sid = v.get("sessionId")
        return v

    def quit(self):
        if self.sid:
            try:
                self._req("DELETE", self.s(), timeout=20)
            except Exception:
                pass
            self.sid = None

    def get(self, url):
        return self._req("POST", self.s("/url"), {"url": url}, timeout=90)

    def url(self):
        return self._req("GET", self.s("/url"), timeout=20) or ""

    def title(self):
        return self._req("GET", self.s("/title"), timeout=20) or ""

    def source(self):
        return self._req("GET", self.s("/source"), timeout=60) or ""

    def js(self, script, args=None, timeout=60):
        return self._req("POST", self.s("/execute/sync"), {"script": script, "args": args or []}, timeout=timeout)

    def shot(self, path: Path, full: bool = False):
        ep = "/moz/screenshot/full" if full else "/screenshot"
        path.write_bytes(base64.b64decode(self._req("GET", self.s(ep), timeout=90)))

    def find(self, css):
        try:
            return self._req("POST", self.s("/element"), {"using": "css selector", "value": css}, timeout=20)
        except Exception:
            return None

    def click(self, el):
        self._req("POST", self.s(f"/element/{el[ELEM]}/click"), {}, timeout=30)

    def clear(self, el):
        self._req("POST", self.s(f"/element/{el[ELEM]}/clear"), {}, timeout=20)

    def type(self, el, text):
        self._req("POST", self.s(f"/element/{el[ELEM]}/value"), {"text": text}, timeout=30)

    def handles(self):
        return self._req("GET", self.s("/window/handles"), timeout=20) or []

    def handle(self):
        return self._req("GET", self.s("/window"), timeout=20)

    def switch(self, h):
        return self._req("POST", self.s("/window"), {"handle": h}, timeout=20)

    def set_size(self, w, h):
        try:
            self._req("POST", self.s("/window/rect"), {"width": w, "height": h}, timeout=20)
        except Exception:
            pass


class Firefox:
    """Context manager: geckodriver + headless (or visible) Firefox with a fresh profile.

    acceptInsecureCerts defaults to True: these profiles are throwaway and talk to a
    local mitmproxy. On Windows there is usually no NSS certutil to import the CA.
    """

    def __init__(self, profile: Path, log_path: Path, headless: bool = True, size=(1400, 900),
                 accept_insecure: bool = True):
        self.profile, self.log_path, self.headless, self.size = profile, log_path, headless, size
        self.accept_insecure = accept_insecure
        self.driver = None
        self.wd: WebDriver | None = None

    def __enter__(self) -> WebDriver:
        gd = find_geckodriver()
        port = free_port()
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        with self.log_path.open("w", encoding="utf-8") as lf:
            self.driver = subprocess.Popen(
                [gd, "--host", "127.0.0.1", "--port", str(port)],
                stdout=lf, stderr=subprocess.STDOUT,
                start_new_session=(os.name != "nt"), creationflags=creationflags,
            )
        try:
            return self._connect(port)
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def _connect(self, port: int) -> WebDriver:
        for _ in range(200):
            if self.driver.poll() is not None:
                raise RuntimeError(
                    "geckodriver 退出: "
                    + self.log_path.read_text(encoding="utf-8", errors="replace")[-800:]
                )
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
                break
            except OSError:
                time.sleep(0.1)
        args = ["-profile", str(self.profile), f"--width={self.size[0]}", f"--height={self.size[1]}"]
        if self.headless:
            args.insert(0, "--headless")
        opts: dict = {"args": args}
        ff = find_firefox()
        # Snap Firefox: do not pass binary — let snap geckodriver resolve it.
        # Other installs: pass the binary we found so geckodriver does not guess wrong.
        if ff and not firefox_is_snap(ff):
            opts["binary"] = ff
        caps = {"browserName": "firefox", "acceptInsecureCerts": self.accept_insecure,
                "pageLoadStrategy": "normal", "moz:firefoxOptions": opts}
        self.wd = WebDriver(port)
        self.wd.new_session(caps)
        self.wd.set_size(*self.size)
        return self.wd

    def __exit__(self, *exc):
        if self.wd:
            self.wd.quit()
        if self.driver and self.driver.poll() is None:
            stop_pid(self.driver.pid)
            self.driver.wait(timeout=5)
        if os.name != "nt" and shutil.which("pkill"):
            try:
                owner = Path.home().owner()
            except (OSError, KeyError):
                owner = None
            if owner:
                subprocess.run(
                    ["pkill", "-u", str(owner), "-f", f"firefox.*{self.profile}"],
                    capture_output=True,
                )
        return False


@contextmanager
def replay_browser(proxy_port: int, log_path: Path, *, headless: bool = True):
    """Keep concurrent replays and stored browser data in separate profiles."""
    with tempfile.TemporaryDirectory(prefix="weblab-replay-", dir=PROFILES) as tmp:
        profile = write_profile(Path(tmp) / "browser", proxy_port=proxy_port)
        with Firefox(profile, log_path, headless=headless) as wd:
            yield wd


class RecordingBrowser:
    """Visible Firefox via geckodriver for `weblab record --open` (keeps running until stop)."""

    def __init__(self, profile: Path, url: str, log_path: Path):
        self._fx = Firefox(profile, log_path, headless=False, accept_insecure=True)
        self.url = url
        self.wd: WebDriver | None = None

    def start(self) -> None:
        self.wd = self._fx.__enter__()
        self.wd.get(self.url)

    def stop(self) -> None:
        self._fx.__exit__(None, None, None)
        self.wd = None
