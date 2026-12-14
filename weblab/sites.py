from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from urllib.parse import urlparse

from .util import log


def iter_flows(path: Path):
    from mitmproxy.io import FlowReader

    with open(path, "rb") as f:
        reader = FlowReader(f)
        for flow in reader.stream():
            yield flow


def cmd_sites(args) -> int:
    path = Path(args.flows).expanduser().resolve()
    if path.is_dir():
        path = path / "traffic.flows" if (path / "traffic.flows").exists() else path / "site.flows"
    if not path.exists():
        log(f"找不到文件: {path}")
        return 1

    stats = defaultdict(lambda: {"count": 0, "bytes": 0, "methods": defaultdict(int), "status": defaultdict(int)})
    total = 0
    skipped = 0

    for flow in iter_flows(path):
        req = getattr(flow, "request", None)
        resp = getattr(flow, "response", None)
        if req is None:
            skipped += 1
            continue
        host = (req.host or urlparse(req.pretty_url).hostname or "?").lower()
        total += 1
        st = stats[host]
        st["count"] += 1
        st["methods"][req.method] += 1
        body_len = 0
        if resp is not None:
            st["status"][str(resp.status_code)] += 1
            try:
                body_len = len(resp.raw_content or b"")
            except Exception:
                body_len = 0
        st["bytes"] += body_len

    rows = sorted(stats.items(), key=lambda kv: (-kv[1]["count"], kv[0]))
    print(f"flows: {path}")
    print(f"HTTP(S) 请求: {total}  跳过: {skipped}  主机数: {len(rows)}")
    print()
    print(f"{'HOST':<40} {'REQS':>6} {'RESP_BYTES':>12} {'TOP_STATUS':>12}")
    print("-" * 76)
    for host, st in rows:
        top_status = "-"
        if st["status"]:
            top_status = sorted(st["status"].items(), key=lambda x: -x[1])[0][0]
        print(f"{host:<40} {st['count']:>6} {st['bytes']:>12} {top_status:>12}")
    return 0
