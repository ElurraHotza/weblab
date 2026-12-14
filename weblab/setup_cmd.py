"""weblab setup — download Firefox + geckodriver via Selenium Manager (needs network)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .paths import ROOT, TOOLS_JSON, ensure_dirs, find_firefox, find_geckodriver, find_selenium_manager
from .util import log, write_json


def _run_manager(sm: Path, args: list[str]) -> dict:
    cmd = [str(sm), *args, "--output", "JSON"]
    r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace")
    raw = (r.stdout or "").strip() or (r.stderr or "").strip()
    data = None
    # Manager may print logs then JSON; take the last {...} block
    if "{" in raw:
        try:
            data = json.loads(raw[raw.rfind("{") :])
        except json.JSONDecodeError:
            # try first brace to end
            try:
                data = json.loads(raw[raw.find("{") :])
            except json.JSONDecodeError:
                data = None
    if r.returncode != 0 or not data:
        msg = raw[-800:] if raw else f"exit {r.returncode}"
        raise RuntimeError(f"Selenium Manager 失败：{msg}")
    result = data.get("result") or {}
    if result.get("code", 0) not in (0, None) and not result.get("driver_path"):
        raise RuntimeError(result.get("message") or raw[-800:])
    return result


def cmd_setup(args) -> int:
    ensure_dirs()
    print("weblab setup：用 Selenium Manager 自动准备 Firefox + geckodriver")
    print("（下载到本机缓存，不改系统安装；需要能访问外网）")
    print()

    try:
        sm = find_selenium_manager()
    except FileNotFoundError as e:
        log(str(e))
        return 1
    print(f"  Selenium Manager → {sm}")

    browser = getattr(args, "browser", "firefox") or "firefox"
    force = bool(getattr(args, "force", False))

    if not force:
        ff0 = find_firefox()
        try:
            gd0 = find_geckodriver()
        except FileNotFoundError:
            gd0 = None
        if ff0 and gd0:
            print(f"  已就绪，跳过下载（加 --force 可重下）")
            print(f"  Firefox     → {ff0}")
            print(f"  geckodriver → {gd0}")
            write_json(TOOLS_JSON, {
                "updated": datetime.now(timezone.utc).isoformat(),
                "source": "existing",
                "firefox": ff0,
                "geckodriver": gd0,
            })
            print()
            print("下一步：weblab doctor")
            return 0

    extra = []
    if getattr(args, "proxy", None):
        extra += ["--proxy", args.proxy]
    if getattr(args, "insecure", False):
        extra.append("--insecure")
    cache = getattr(args, "cache", None)
    if cache:
        extra += ["--cache-path", str(Path(cache).expanduser())]

    print(f"  正在下载/解析 {browser} 与对应驱动…")
    try:
        result = _run_manager(sm, ["--browser", browser, *extra])
    except RuntimeError as e:
        log(str(e))
        log("若在公司网络，可试：weblab setup --proxy http://127.0.0.1:7890")
        return 1

    browser_path = result.get("browser_path") or ""
    driver_path = result.get("driver_path") or ""
    if not driver_path or not Path(driver_path).is_file():
        log(f"未得到有效 geckodriver 路径：{result}")
        return 1
    if not browser_path or not Path(browser_path).is_file():
        log(f"未得到有效 Firefox 路径：{result}")
        return 1

    write_json(TOOLS_JSON, {
        "updated": datetime.now(timezone.utc).isoformat(),
        "source": "selenium-manager",
        "browser": browser,
        "firefox": browser_path,
        "geckodriver": driver_path,
        "manager": str(sm),
        "home": str(ROOT),
    })

    print(f"  ✓ Firefox     → {browser_path}")
    print(f"  ✓ geckodriver → {driver_path}")
    print(f"  已写入 {TOOLS_JSON}")
    print()
    print("下一步：weblab doctor")
    print("然后可：weblab record --site example.com --mode proxy")
    return 0
