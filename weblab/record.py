"""weblab record: capture this machine's traffic from the start, keep only the
filtered site, and record the user's in-page actions (injected recorder)."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

try:
    import pwd  # Unix only
except ImportError:  # Windows
    pwd = None  # type: ignore

from .browser import RecordingBrowser, write_profile
from .paths import ADDONS, CA_PEM, MITM_CONF, PKG, PROFILES, SESSIONS, ensure_dirs, find_mitmdump
from .util import detect_iface, free_port, log, stop_pid, write_json

HELPER = PKG / "transparent_helper.sh"


def _ensure_helper_executable() -> None:
    try:
        HELPER.chmod(HELPER.stat().st_mode | 0o111)
    except OSError:
        pass


def site_from(args) -> tuple[str, str]:
    url = args.url
    site = (args.site or "").strip().lower()
    if url and not site:
        host = (urlparse(url if "://" in url else "https://" + url).hostname or "").lower()
        parts = host.split(".")
        site = ".".join(parts[-3:]) if len(parts) > 2 and parts[-2] in ("com", "net", "org", "gov", "edu") else ".".join(parts[-2:])
    if not site:
        raise SystemExit("需要 --site 或 --url")
    site = site.lstrip(".").removeprefix("www.")
    if not url:
        url = f"https://www.{site}/"
    return site, url


def mitm_cmd(mode: str, port: int, site: str, session: Path) -> list[str]:
    return [find_mitmdump(), "--mode", mode, "--listen-host", "127.0.0.1",
            "--listen-port", str(port), "--set", f"confdir={MITM_CONF}",
            "--set", "http3=false", "-s", str(ADDONS / "session_recorder.py"),
            "--set", f"weblab_site={site}", "--set", f"weblab_session={session}", "--quiet"]


def sudo_ok_without_password() -> bool:
    if os.name == "nt" or not shutil.which("sudo"):
        return False
    return subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0


def start_transparent(port, site, session, stopfile, pw: str | None):
    if os.name == "nt" or pwd is None:
        return None, "当前系统不支持透明代理（需 Linux + iptables）"
    _ensure_helper_executable()
    user = pwd.getpwuid(os.getuid()).pw_name
    cmd = ["sudo"] + (["-S", "-p", ""] if pw is not None else []) + [
        "bash", str(HELPER), str(os.getuid()), str(port), str(os.getpid()), str(session),
        str(stopfile), f"{user}:{user}"] + mitm_cmd("transparent", port, site, session)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if pw is not None else None,
                            start_new_session=pw is not None)
    if pw is not None:
        try:
            proc.stdin.write((pw + "\n").encode())
            proc.stdin.close()
        except BrokenPipeError:
            pass
    hl = session / "helper.log"
    deadline = time.time() + 60
    while time.time() < deadline:
        txt = hl.read_text(errors="replace") if hl.exists() else ""
        if "HELPER_READY" in txt:
            return proc, None
        if "HELPER_MITM_DIED" in txt or "HELPER_IPTABLES_FAIL" in txt:
            proc.wait(timeout=20)
            return None, txt.strip().splitlines()[-1]
        if proc.poll() is not None:
            return None, f"sudo/helper 退出 code={proc.returncode}"
        time.sleep(0.3)
    stopfile.touch()
    return None, "透明代理启动超时"


def correlate(session: Path, site: str) -> dict:
    acts, reqs = [], []
    for name, lst in (("actions.jsonl", acts), ("requests.jsonl", reqs)):
        p = session / name
        if p.exists():
            for ln in p.read_text(encoding="utf-8", errors="replace").split("\n"):
                if not ln.strip():
                    continue
                try:
                    lst.append(json.loads(ln))
                except Exception:
                    pass
    acts.sort(key=lambda a: a.get("ts", 0))
    reqs.sort(key=lambda r: r.get("ts", 0))
    for i, a in enumerate(acts):
        a["step"] = i + 1
        start = a.get("ts", 0) - 150
        nxt = acts[i + 1]["ts"] if i + 1 < len(acts) else start + 6000
        end = min(max(nxt, start + 400), start + 6000)
        rel = [r for r in reqs if start <= r.get("ts", 0) < end]
        a["requests"] = [{"method": r["method"], "url": r["url"][:300], "status": r.get("status"),
                          "dest": r.get("dest"), "type": r.get("type"), "size": r.get("size")}
                         for r in rel[:40]]
        a["request_count"] = len(rel)
    out = {"site": site, "count": len(acts), "actions": acts}
    write_json(session / "actions.json", out)
    lines = [f"# 操作时间线 — {site}", "", f"共 {len(acts)} 个操作，{len(reqs)} 个相关请求。", "",
             "| # | 时间 | 类型 | 目标 | 细节 | 同时段请求 |", "|---|---|---|---|---|---|"]
    for a in acts:
        t = datetime.fromtimestamp(a.get("ts", 0) / 1000).strftime("%H:%M:%S.%f")[:-3]
        tgt = (a.get("selector") or a.get("url") or "")[:70].replace("|", "\\|")
        det = {"click": lambda: f"文本「{a.get('text', '')}」" + (f" href={a.get('href')}" if a.get("href") else ""),
               "input": lambda: f"值={a.get('value')}" + (" (已打码)" if a.get("masked") else ""),
               "nav": lambda: f"{a.get('kind')} 《{a.get('title', '')}》",
               "scroll": lambda: f"y={a.get('y')}",
               "key": lambda: a.get("key", ""),
               "open": lambda: str(a.get("target_url"))}.get(a.get("type"), lambda: "")()
        apis = [r for r in a["requests"] if r.get("dest") == "empty" or r["method"] != "GET"]
        sample = "; ".join(f"{r['method']} {urlparse(r['url']).path}" for r in apis[:3])
        lines.append(f"| {a['step']} | {t} | {a.get('type')} | `{tgt}` | {str(det).replace('|', '/')[:80]} | {a['request_count']} {sample[:120]} |")
    (session / "timeline.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"actions": len(acts), "requests": len(reqs)}


def cmd_record(args) -> int:
    ensure_dirs()
    site, url = site_from(args)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = args.name or f"{stamp}-{site}"
    if name in (".", "..") or any(c in name for c in ("/", "\\", ":")):
        log("会话名必须是单个目录名")
        return 1
    session = SESSIONS / name
    try:
        session.mkdir()
    except FileExistsError:
        log(f"会话已存在：{session}。请用 --name 指定新名称")
        return 1
    try:
        session.chmod(0o700)
    except OSError:
        pass
    stopfile = session / ".stop"
    port = free_port(args.port)
    pw = None
    if args.sudo_password_file:
        pw = Path(args.sudo_password_file).read_text().rstrip("\n")

    mode, proc, why = None, None, None
    if args.mode in ("auto", "transparent"):
        if os.name == "nt":
            why = "Windows 请用常规代理（--mode proxy）"
        elif pw is None and not sudo_ok_without_password() and not sys.stdin.isatty():
            why = "无 sudo 权限（非交互，且未给密码）"
        else:
            if pw is None and not sudo_ok_without_password():
                print("透明代理要改 iptables，需要 sudo 密码（只用于本次，结束自动撤销规则）：")
            proc, why = start_transparent(port, site, session, stopfile, pw)
            if proc:
                mode = "transparent"
        if not mode and args.mode == "transparent":
            log(f"透明代理失败：{why}")
            return 1
    pw = None
    if not mode:
        mode = "proxy"
        lf = open(session / "mitmdump.log", "a")
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        proc = subprocess.Popen(mitm_cmd("regular", port, site, session), stdout=lf, stderr=subprocess.STDOUT,
                                start_new_session=(os.name != "nt"), creationflags=creationflags)
        time.sleep(2)
        if proc.poll() is not None:
            log("mitmdump 启动失败，见 " + str(session / "mitmdump.log"))
            return 1

    pcap_pid = 0
    if args.pcap:
        pf = open(session / "tcpdump.log", "w")
        pp = subprocess.Popen(["tcpdump", "-i", detect_iface(), "-n", "-s", "0", "-U", "-w", str(session / "traffic.pcap"),
                               "tcp port 80 or tcp port 443 or udp port 53"], stdout=pf, stderr=pf,
                              start_new_session=True)
        pcap_pid = pp.pid

    profile = PROFILES / "weblab-record-profile"
    meta = {"site": site, "url": url, "mode": mode, "fallback_reason": why if mode == "proxy" else None,
            "port": port, "started": datetime.now().isoformat(timespec="seconds"),
            "ca": str(CA_PEM), "pcap": bool(args.pcap), "firefox_profile": str(profile)}
    write_json(session / "meta.json", meta)
    print()
    print(f"=== weblab record · {site} · 模式: {'透明代理（本用户 80/443 全部经过）' if mode == 'transparent' else '常规代理'} ===")
    if mode == "proxy":
        print(f"  {'按你的选择用常规代理' if args.mode == 'proxy' else f'透明代理不可用（{why}），已降级'}。请把浏览器代理设为 HTTP/HTTPS 127.0.0.1:{port}，")
        print(f"  或: export http_proxy=http://127.0.0.1:{port} https_proxy=http://127.0.0.1:{port}")
    print(f"  浏览器需信任 CA: {CA_PEM}（只导入你用来录制的 Firefox 配置，别装系统根证书）")
    print(f"  加 --open 会用专用配置 {profile} 自动打开（有 NSS certutil 则导入 CA；否则用 acceptInsecureCerts）")
    print(f"  只保存 {site} 及其引用的资源/接口；输入框的密码类字段一律打码。")
    print()
    print(f"  ▶ 请用浏览器打开 {url} ，操作完回到这里按 Ctrl+C 结束")
    print(f"  session: {session}")
    print()
    (session / ".ready").write_text(mode)

    browser: RecordingBrowser | None = None
    if args.open:
        write_profile(profile, proxy_port=port if mode == "proxy" else None, no_cache=False)
        try:
            browser = RecordingBrowser(profile, url, session / "geckodriver-open.log")
            browser.start()
        except Exception as e:
            log(f"--open 启动浏览器失败: {e}")
            browser = None

    stopping = {"v": False}

    def _stop(signum, frame):
        stopping["v"] = True

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGTERM"):
        try:
            signal.signal(signal.SIGTERM, _stop)
        except (OSError, ValueError):
            pass
    while not stopping["v"] and proc.poll() is None and not stopfile.exists():
        time.sleep(0.4)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    log("停止录制，清理中…")
    stopfile.touch()
    if mode == "proxy" and proc.poll() is None:
        try:
            if os.name == "nt":
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.send_signal(signal.SIGINT)
        except (OSError, ValueError, AttributeError):
            proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
    if pcap_pid:
        stop_pid(pcap_pid)
    if browser is not None:
        try:
            browser.stop()
        except Exception:
            pass
    hl = session / "helper.log"
    rules_left = None
    if mode == "transparent":
        for _ in range(40):
            if hl.exists() and "HELPER_DONE" in hl.read_text():
                break
            time.sleep(0.25)
        txt = hl.read_text() if hl.exists() else ""
        rules_left = int(txt.split("HELPER_RULES_LEFT=")[-1].split()[0]) if "HELPER_RULES_LEFT=" in txt else None
    stats = correlate(session, site)
    meta.update({"ended": datetime.now().isoformat(timespec="seconds"), "iptables_rules_left": rules_left,
                 **stats, "traffic_bytes": (session / "traffic.flows").stat().st_size if (session / "traffic.flows").exists() else 0})
    write_json(session / "meta.json", meta)
    for p in session.rglob("*"):
        try:
            os.chmod(p, 0o700 if p.is_dir() else 0o600)
        except PermissionError:
            pass
    (session / ".ready").unlink(missing_ok=True)
    stopfile.unlink(missing_ok=True)
    print(f"已保存: {session}")
    print(f"  相关请求 {stats['requests']} 个，操作 {stats['actions']} 个 → actions.json / timeline.md")
    if mode == "transparent":
        print(f"  iptables 规则剩余: {rules_left}（应为 0）")
    print("下一步（都可选）：")
    print(f"  weblab replay-site {session}")
    print(f"  weblab replay-actions {session}")
    print(f"  weblab dissect {session}")
    return 0


CLEANUP_SH = r'''
for t in iptables ip6tables; do
  for table in nat filter; do
    $t-save -t $table 2>/dev/null | grep -E -- '--comment "\?weblab-' | sed 's/^-A /-D /' | while read -r line; do
      eval "$t -t $table $line" && echo "removed: $t $table $line"
    done
  done
done
echo cleanup_done
'''


def cmd_cleanup(args) -> int:
    base = ["sudo"]
    inp = None
    if args.sudo_password_file:
        base += ["-S", "-p", ""]
        inp = Path(args.sudo_password_file).read_text().rstrip("\n") + "\n"
    r = subprocess.run(base + ["bash", "-c", CLEANUP_SH], input=inp, text=True)
    return r.returncode
