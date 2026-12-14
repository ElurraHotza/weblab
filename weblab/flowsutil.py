"""Shared helpers: reading flows, building an ordered replay archive, resolving
a session or archive directory."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from urllib.parse import urlparse

from .bodies import decode_body
from .util import (content_type_short, header_value, host_matches_site, log,
                   referer_or_origin_matches, safe_relpath_from_url, sha256_bytes,
                   write_json)


ARCHIVE_FORMAT = 2


def read_flows(path: Path):
    from mitmproxy.http import HTTPFlow
    from mitmproxy.io import FlowReader
    with open(path, "rb") as f:
        for flow in FlowReader(f).stream():
            if isinstance(flow, HTTPFlow) and flow.request is not None:
                yield flow


def looks_like_challenge(flow) -> bool:
    resp = getattr(flow, "response", None)
    if resp is None:
        return False
    try:
        raw = resp.content or b""
    except Exception:
        return False
    if len(raw) > 4096:
        return False
    low = raw.lower()
    return b"eo_bot_ssid" in low or (b"location.href" in low and b"cookie" in low)


def build_archive(src: Path, site: str, out: Path, bodies: bool = False) -> dict:
    """Retain response versions, including repeated visits to the same URL."""
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".archive-", dir=out) as scratch:
        staging = Path(scratch)
        meta = _write_archive(src, site, staging, out / "bodies" if bodies else None)
        for filename in ("site.flows", "index.json", "meta.json"):
            (staging / filename).replace(out / filename)
        return meta


def _write_archive(src: Path, site: str, out: Path, bdir: Path | None) -> dict:
    from mitmproxy.io import FlowWriter
    site = site.strip().lower().lstrip(".")
    related = []
    complete = set()
    for flow in read_flows(src):
        req = flow.request
        is_site = host_matches_site(req.pretty_host, site)
        if is_site or referer_or_origin_matches(req, site):
            related.append((is_site, flow))
            if (req.method in ("GET", "HEAD") and flow.response is not None
                    and flow.response.status_code == 200 and not looks_like_challenge(flow)):
                complete.add((req.method, req.pretty_url))
    # Responses may finish in a different order than the requests were made.
    related.sort(key=lambda pair: pair[1].request.timestamp_start)
    index, fp, tp = [], 0, 0
    with open(out / "site.flows", "wb") as fo:
        w = FlowWriter(fo)
        for is_site, flow in related:
            req, resp = flow.request, flow.response
            if ((req.method, req.pretty_url) in complete and resp is not None
                    and (resp.status_code == 304 or looks_like_challenge(flow))):
                continue
            w.add(flow)
            fp += is_site
            tp += not is_site
            data, binfo = (decode_body(resp) if resp is not None else (b"", {"encoding": "", "decoded": False, "raw_size": 0}))
            ct = header_value(getattr(resp, "headers", None), "Content-Type") if resp else ""
            # size / sha256 describe the decoded body (what you'd open); raw_size is on the wire
            e = {"url": req.pretty_url, "method": req.method, "host": req.pretty_host,
                 "status": resp.status_code if resp is not None else None,
                 "content_type": ct, "type": content_type_short(ct), "size": len(data),
                 "sha256": sha256_bytes(data) if data else "", "first_party": is_site,
                 "encoding": binfo["encoding"], "decoded": binfo["decoded"], "raw_size": binfo["raw_size"],
                 "path": urlparse(req.pretty_url).path,
                 "dest": req.headers.get("Sec-Fetch-Dest", "")}
            if binfo.get("decode_error"):
                e["decode_error"] = binfo["decode_error"]
            if bdir and data:
                p = bdir / f"{req.method}_{e['status'] or 0}_{safe_relpath_from_url(req.pretty_url)}"
                p.parent.mkdir(parents=True, exist_ok=True)
                if p.exists():
                    p = p.with_name(p.name + "_" + e["sha256"][:8])
                p.write_bytes(data)
                e["body_file"] = str(p.relative_to(bdir.parent))
            index.append(e)
    meta = {"site": site, "source_flows": str(src), "flows_file": "site.flows",
            "request_count": len(index), "first_party": fp, "third_party": tp,
            "total_response_bytes": sum(x["size"] for x in index), "dedupe_get": False,
            "archive_format": ARCHIVE_FORMAT,
            "bodies_decoded": sum(1 for x in index if x["decoded"]),
            "bodies_decode_failed": sum(1 for x in index if x.get("decode_error"))}
    write_json(out / "index.json", {"meta": meta, "requests": index})
    write_json(out / "meta.json", meta)
    return meta


def resolve_source(path: str | Path) -> dict:
    """Return info for a session dir, an archive dir, or a .flows file."""
    p = Path(path).expanduser().resolve()
    if p.is_file() and p.suffix == ".flows":
        return {"kind": "flows", "dir": p.parent, "flows": p, "site": None, "actions": None}
    if p.is_dir() and (p / "traffic.flows").exists():
        meta = json.loads((p / "meta.json").read_text(encoding="utf-8")) if (p / "meta.json").exists() else {}
        site = meta.get("site")
        arch = p / "archive"
        src = p / "traffic.flows"
        try:
            cached = json.loads((arch / "meta.json").read_text(encoding="utf-8"))
            current = (cached.get("archive_format") == ARCHIVE_FORMAT
                       and (arch / "site.flows").stat().st_mtime_ns >= src.stat().st_mtime_ns)
        except (OSError, ValueError, AttributeError):
            current = False
        if not current:
            log(f"从 session 生成回放档案 → {arch}")
            build_archive(src, site or "", arch)
        return {"kind": "session", "dir": p, "flows": arch / "site.flows", "site": site,
                "actions": (p / "actions.json") if (p / "actions.json").exists() else None,
                "meta": meta}
    if p.is_dir() and (p / "site.flows").exists():
        meta = json.loads((p / "meta.json").read_text(encoding="utf-8")) if (p / "meta.json").exists() else {}
        return {"kind": "archive", "dir": p, "flows": p / "site.flows", "site": meta.get("site"),
                "actions": None, "meta": meta}
    raise FileNotFoundError(f"不是 session/档案/flows: {p}")
