from __future__ import annotations

import argparse
import sys

from . import __version__
from .paths import ensure_dirs
from .report_output import ReportError

EPILOG = """常用命令
  weblab setup                               自动下载 Firefox + geckodriver（需联网）
  weblab doctor                              检查本机依赖是否齐全
  weblab record --site example.com           录制指定站点的流量和操作
  weblab replay-site    <session|archive>    离线还原网站
  weblab replay-actions <session>            回放操作并逐步截图
  weblab dissect        <session|archive>    解析页面，生成可点选元素的报告
  weblab ui                                  打开本地工作台
"""


def main(argv=None) -> int:
    # Redirected output can use a Windows code page that cannot print every symbol.
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "errors", None) == "strict" and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    p = argparse.ArgumentParser(prog="weblab", description="本地网站录制、页面解析、操作回放和离线还原工具",
                                epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"weblab {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("record", help="开始抓本机流量，只保存指定网站，并记录你在该站的操作")
    r.add_argument("--site", help="网站域名，如 example.com")
    r.add_argument("--url", help="要打开的网址（可代替 --site）")
    r.add_argument("--mode", choices=["auto", "transparent", "proxy"], default="auto",
                   help="auto=先试透明代理，失败降级为常规代理")
    r.add_argument("--port", type=int, default=8081)
    r.add_argument("--name", help="session 名（默认 时间戳-域名）")
    r.add_argument("--pcap", action="store_true", help="同时 tcpdump 留底")
    r.add_argument("--open", action="store_true", help="用专用 Firefox 配置（已信任 CA）自动打开网址")
    r.add_argument("--sudo-password-file", help="非交互时给 sudo 的密码文件（600 权限，用完请删）")

    s = sub.add_parser("sites", help="列出录制里的主机和流量")
    s.add_argument("flows")
    e = sub.add_parser("extract", help="从 flows/session 按站点打成离线档案")
    e.add_argument("flows")
    e.add_argument("--site", required=True)
    e.add_argument("-o", "--out", required=True)
    e.add_argument("--bodies", action="store_true")

    for name in ("replay-site", "replay"):
        rp = sub.add_parser(name, help="离线还原网站（replay 为旧名）")
        rp.add_argument("archive", help="session 目录、档案目录或 .flows")
        rp.add_argument("--port", type=int, default=8081)
        rp.add_argument("--strict", action="store_true", help="不做模糊参数匹配")

    ra = sub.add_parser("replay-actions", help="离线回放操作并逐步截图")
    ra.add_argument("session")
    ra.add_argument("--show", action="store_true", help="显示浏览器窗口（默认无界面）")

    d = sub.add_parser("dissect", help="解析页面，生成本地页面和报告")
    d.add_argument("source", help="session 目录或档案目录")
    d.add_argument("-o", "--out", help="输出到空目录或已有的 WebLab 解析报告目录")
    d.add_argument("--md-only", action="store_true", help="只生成 report.md")
    d.add_argument("--pages-only", action="store_true", help="session 也只按 HTML 文档逐页拆，不重放操作")
    d.add_argument("--term", help="搜索词提示（默认从操作记录里推断）")
    d.add_argument("--max-pages", type=int, help="补解析的录制页面数上限（默认全部）")

    su = sub.add_parser("setup", help="自动下载 Firefox + geckodriver（Selenium Manager，需联网）")
    su.add_argument("--force", action="store_true", help="已有也重新下载")
    su.add_argument("--proxy", help="下载用的 HTTP 代理，如 http://127.0.0.1:7890")
    su.add_argument("--insecure", action="store_true", help="下载时不校验 TLS（不推荐）")
    su.add_argument("--cache", help="Selenium 缓存目录（默认 ~/.cache/selenium）")

    sub.add_parser("doctor", help="检查 Python/依赖/Firefox/geckodriver/数据目录是否就绪（不安装任何东西）")

    ui = sub.add_parser("ui", help="打开本地图形控制台（录制 / 解析页面 / 回放）")
    ui.add_argument("--host", default="127.0.0.1", choices=["127.0.0.1", "localhost"])
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--no-open", action="store_true", help="不自动打开浏览器")

    c = sub.add_parser("cleanup", help="清掉残留的 weblab iptables 规则（需 sudo）")
    c.add_argument("--sudo-password-file")

    a = p.parse_args(argv)
    if a.cmd not in ("doctor", "setup", "ui"):
        ensure_dirs()
    if a.cmd == "setup":
        from .setup_cmd import cmd_setup
        return cmd_setup(a)
    if a.cmd == "doctor":
        from .doctor import cmd_doctor
        return cmd_doctor(a)
    if a.cmd == "record":
        from .record import cmd_record
        return cmd_record(a)
    if a.cmd == "cleanup":
        from .record import cmd_cleanup
        return cmd_cleanup(a)
    if a.cmd == "sites":
        from .sites import cmd_sites
        return cmd_sites(a)
    if a.cmd == "extract":
        from .extract import cmd_extract
        return cmd_extract(a)
    if a.cmd in ("replay-site", "replay"):
        from .replay import cmd_replay
        return cmd_replay(a)
    try:
        if a.cmd == "replay-actions":
            from .actions import cmd_replay_actions
            return cmd_replay_actions(a)
        if a.cmd == "dissect":
            from .dissect import cmd_dissect
            return cmd_dissect(a)
    except ReportError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if a.cmd == "ui":
        from .ui import cmd_ui
        return cmd_ui(a)
    return 2
