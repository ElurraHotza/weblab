from __future__ import annotations

from pathlib import Path

from .flowsutil import build_archive
from .util import log


def cmd_extract(args) -> int:
    src = Path(args.flows).expanduser().resolve()
    if src.is_dir() and (src / "traffic.flows").exists():
        src = src / "traffic.flows"
    if not src.exists():
        log(f"找不到文件: {src}")
        return 1
    out = Path(args.out).expanduser().resolve()
    meta = build_archive(src, args.site, out, bodies=args.bodies)
    log(f"站点 {meta['site']}: 保留 {meta['request_count']} 请求（本站 {meta['first_party']} + 相关第三方 {meta['third_party']}）")
    log(f"档案: {out}  (site.flows / index.json{' / bodies/' if args.bodies else ''})")
    return 0
