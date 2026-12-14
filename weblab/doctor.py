"""weblab doctor — report missing tools; never installs anything."""
from __future__ import annotations

import importlib.metadata
import os
import shutil
import sys
from . import __version__
from .paths import (ARCHIVES, CA_PEM, MITM_CONF, PROFILES, RECORDINGS, ROOT, SESSIONS,
                    _interpreter_bin_dir, ensure_dirs, find_firefox, find_geckodriver,
                    find_mitmdump)


def _ok(msg: str) -> None:
    print(f"  [OK] {msg}")


def _bad(msg: str, hint: str = "") -> None:
    print(f"  [缺失] {msg}")
    if hint:
        print(f"      → {hint}")


def _warn(msg: str, hint: str = "") -> None:
    print(f"  ! {msg}")
    if hint:
        print(f"      → {hint}")


def _pkg_ver(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def cmd_doctor(_args=None) -> int:
    print(f"weblab doctor  v{__version__}")
    print(f"Python          {sys.version.split()[0]}  ({sys.executable})")
    print()

    problems = 0

    print("【Python 依赖】")
    for name, need in (("mitmproxy", ">=10.1.4,<13"), ("selenium", ">=4.15")):
        ver = _pkg_ver(name)
        if ver:
            _ok(f"{name} {ver}")
        else:
            problems += 1
            _bad(f"未安装 {name}", f"pip install '{name}{need}' 或重新 pipx/pip 安装本工具")

    print()
    print("【外部命令】")
    try:
        md = find_mitmdump()
        _ok(f"mitmdump → {md}")
    except FileNotFoundError as e:
        problems += 1
        _bad("mitmdump 不在 PATH", str(e))

    ff = find_firefox()
    if ff:
        _ok(f"Firefox → {ff}")
    else:
        problems += 1
        _bad("找不到 Firefox", "运行：weblab setup   （自动下载；也可自行安装系统 Firefox）")

    try:
        gd = find_geckodriver()
        _ok(f"geckodriver → {gd}")
    except FileNotFoundError:
        problems += 1
        _bad("找不到 geckodriver", "运行：weblab setup   （自动下载）")

    from .browser import find_nss_certutil
    nss = find_nss_certutil()
    if nss:
        _ok(f"NSS certutil → {nss}")
    else:
        _warn("NSS certutil 未找到",
              "可选：Debian/Ubuntu 用 apt install libnss3-tools；Windows 可跳过（--open / 回放会用 acceptInsecureCerts）")
    for opt, hint in (
        ("tcpdump", "可选：record --pcap 时用"),
        ("iptables", "可选：透明代理模式需要（通常系统自带）"),
    ):
        w = shutil.which(opt)
        if w:
            _ok(f"{opt} → {w}")
        else:
            _warn(f"{opt} 未找到", hint)

    print()
    print("【数据目录】")
    env_src = "WEBLAB_HOME" if os.environ.get("WEBLAB_HOME", "").strip() else ""
    print("  WEBLAB_HOME = " + str(ROOT)
          + (f"  （来自 {env_src}）" if env_src else "  （默认）"))
    try:
        ensure_dirs()
        for p in (ROOT, RECORDINGS, ARCHIVES, SESSIONS, MITM_CONF, PROFILES):
            mode = oct(p.stat().st_mode & 0o777)
            _ok(f"{p}  权限 {mode}")
        if CA_PEM.exists():
            _ok(f"录制 CA 已存在：{CA_PEM}")
        else:
            _warn("尚无录制 CA", "第一次 record / replay 时由 mitmproxy 自动生成，无需手动准备")
    except OSError as e:
        problems += 1
        _bad(f"无法创建数据目录：{e}", "检查 WEBLAB_HOME 是否可写")

    # note when we fell back to a checkout-local venv (not the active interpreter's bin)
    try:
        md = find_mitmdump()
    except FileNotFoundError:
        md = ""
    sib = str(_interpreter_bin_dir())
    norm = md.replace(chr(92), "/")
    if md and not md.startswith(sib) and ("/venv/" in norm or "/.venv/" in norm or "/.boxvenv/" in norm):
        print()
        _warn(f"当前用到了源码目录里的 venv：{md}",
              "正式使用建议 pipx install . 或 pip install --user .，让 mitmdump 与 weblab 在同一环境")

    print()
    if problems:
        print(f"结果：发现 {problems} 项必需依赖缺失，请按上面的提示安装后再试。")
        print("提示：Firefox/geckodriver 可用 `weblab setup` 自动下载；doctor 本身不安装。")
        return 1
    print("结果：必需项都已就绪。可以开始：weblab record --site example.com --mode proxy")
    return 0
