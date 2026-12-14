"""Serve recorded responses locally through mitmdump.

- Answers browser/telemetry noise hosts with an empty 204 (never upstream).
- Logs every request with hit/miss to weblab_reqlog (JSON lines).
- Logs unmatched requests to weblab_misses_log.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from mitmproxy import ctx, http, io

if __package__ == "weblab.addons":
    from .replay_index import ReplayIndex, request_destination
else:
    # mitmdump adds the script's own directory to its import path.
    from replay_index import ReplayIndex, request_destination

NOISE_HOST_SUFFIXES = (
    "services.mozilla.com", "cdn.mozilla.net", "mozilla.org", "mozilla.com", "firefox.com",
    "arms-retcode.aliyuncs.com", "sdk.rum.aliyuncs.com", "google-analytics.com",
    "googletagmanager.com", "hm.baidu.com",
)


def is_noise(host: str) -> bool:
    host = (host or "").lower()
    return any(host == s or host.endswith("." + s) for s in NOISE_HOST_SUFFIXES)


class OfflineReplay:
    def load(self, loader):
        loader.add_option("weblab_archive", str, "", "offline HTTP flows")
        loader.add_option("weblab_documents", str, "", "document versions needed for page analysis")
        loader.add_option("weblab_strict", bool, False, "require all query parameters to match")
        loader.add_option("weblab_misses_log", str, "", "unmatched requests (jsonl)")
        loader.add_option("weblab_reqlog", str, "", "all requests with hit/miss (jsonl)")

    def running(self):
        opts = ctx.options
        documents = json.loads(Path(opts.weblab_documents).read_text(encoding="utf-8")) if opts.weblab_documents else []
        with open(opts.weblab_archive, "rb") as source:
            flows = (flow for flow in io.FlowReader(source).stream()
                     if isinstance(flow, http.HTTPFlow) and flow.request is not None)
            self.index = ReplayIndex(flows, strict=opts.weblab_strict, documents=documents)

    def _w(self, opt: str, rec: dict):
        p = getattr(ctx.options, opt, "")
        if p:
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def _rec(self, flow, result, detail=""):
        req = flow.request
        return {"ts": round(time.time() * 1000), "result": result, "method": req.method,
                "url": req.pretty_url[:1500], "host": req.pretty_host,
                "dest": request_destination(req), "flow_index": flow.metadata.get("weblab_index"),
                "match": flow.metadata.get("weblab_match"),
                "status": flow.response.status_code if flow.response else None, "detail": detail[:200]}

    def request(self, flow: http.HTTPFlow):
        item = self.index.take(flow.request) if hasattr(self, "index") else None
        if item is not None:
            index, response, match = item
            flow.metadata["weblab_index"] = index
            flow.metadata["weblab_match"] = match
            flow.response = response.copy()
            flow.is_replay = "response"
        elif is_noise(flow.request.pretty_host):
            flow.response = http.Response.make(204, b"", {"Content-Type": "text/plain"})
            flow.metadata["weblab_noise"] = True
        else:
            # A dropped connection causes the browser to retry one missing asset
            # several times, distorting both the timeline and the miss count.
            flow.response = http.Response.make(404, b"", {"Cache-Control": "no-store"})

    def server_connect(self, data):
        # Also cover empty archives and connections opened before the HTTP hook.
        data.server.error = "WebLab offline replay blocks upstream connections"

    def response(self, flow: http.HTTPFlow):
        if flow.metadata.get("weblab_noise"):
            self._w("weblab_reqlog", self._rec(flow, "stubbed_noise"))
            return
        hit = bool(getattr(flow, "is_replay", None) == "response")
        rec = self._rec(flow, "hit" if hit else "miss")
        self._w("weblab_reqlog", rec)
        if not hit:
            self._w("weblab_misses_log", rec)

    def error(self, flow: http.HTTPFlow):
        rec = self._rec(flow, "miss", str(flow.error or ""))
        self._w("weblab_reqlog", rec)
        self._w("weblab_misses_log", rec)


addons = [OfflineReplay()]
