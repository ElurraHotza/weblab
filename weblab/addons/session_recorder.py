"""weblab session recorder (mitmproxy addon).

- Saves flows related to the filtered site (host match, or Referer/Origin from it)
  to <session>/traffic.flows, BEFORE any modification (original bytes).
- Appends a request timeline to <session>/requests.jsonl.
- Injects recorder_inject.js into HTML pages of the site and answers
  /__weblab__/act locally (never forwarded), appending to actions.jsonl.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlparse

from mitmproxy import ctx, http
from mitmproxy.io import FlowWriter

ACT_PATH = "/__weblab__/act"
INJECT_FILE = Path(__file__).with_name("recorder_inject.js")


def host_match(host: str, site: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return bool(site) and (host == site or host.endswith("." + site))


class SessionRecorder:
    def __init__(self):
        self.site = ""
        self.dir: Path | None = None
        self.writer = None
        self.fh = None
        self.inject = ""
        self.n_flows = 0
        self.n_actions = 0

    def load(self, loader):
        loader.add_option("weblab_site", str, "", "filtered site domain")
        loader.add_option("weblab_session", str, "", "session directory")
        loader.add_option("weblab_inject", bool, True, "inject action recorder")

    def configure(self, updated):
        if "weblab_session" in updated or "weblab_site" in updated:
            self.site = ctx.options.weblab_site.lower().lstrip(".")
            d = ctx.options.weblab_session
            if d:
                self.dir = Path(d)
                self.dir.mkdir(parents=True, exist_ok=True)
                if self.fh is None:
                    self.fh = open(self.dir / "traffic.flows", "ab")
                    self.writer = FlowWriter(self.fh)
            try:
                self.inject = INJECT_FILE.read_text(encoding="utf-8")
            except OSError:
                self.inject = ""

    def _append(self, name: str, obj) -> None:
        if not self.dir:
            return
        with open(self.dir / name, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def _related(self, flow: http.HTTPFlow) -> tuple[bool, bool]:
        req = flow.request
        if host_match(req.pretty_host, self.site):
            return True, True
        for h in ("Referer", "Origin"):
            v = req.headers.get(h, "")
            if v and host_match(urlparse(v).hostname or "", self.site):
                return True, False
        return False, False

    def request(self, flow: http.HTTPFlow):
        req = flow.request
        if req.path.split("?")[0] == ACT_PATH and host_match(req.pretty_host, self.site):
            flow.metadata["weblab_internal"] = True
            now = time.time()
            try:
                events = json.loads((req.content or b"[]").decode("utf-8", "replace") or "[]")
            except Exception:
                events = []
            if isinstance(events, dict):
                events = [events]
            for ev in events:
                if isinstance(ev, dict):
                    ev["recv_ts"] = round(now * 1000)
                    self._append("actions.jsonl", ev)
                    self.n_actions += 1
            flow.response = http.Response.make(204, b"", {"Cache-Control": "no-store"})

    def _log(self, flow: http.HTTPFlow, first_party: bool):
        req, resp = flow.request, flow.response
        rec = {
            "ts": round(req.timestamp_start * 1000),
            "end": round((resp.timestamp_end or req.timestamp_start) * 1000) if resp else None,
            "method": req.method,
            "url": req.pretty_url[:2000],
            "host": req.pretty_host,
            "first_party": first_party,
            "dest": req.headers.get("Sec-Fetch-Dest", ""),
            "status": resp.status_code if resp else None,
            "type": (resp.headers.get("Content-Type", "") if resp else "").split(";")[0],
            "size": len(resp.raw_content or b"") if resp is not None and resp.raw_content is not None else 0,
            "error": str(flow.error)[:200] if flow.error else None,
        }
        self._append("requests.jsonl", rec)

    def response(self, flow: http.HTTPFlow):
        if flow.metadata.get("weblab_internal"):
            return
        related, first = self._related(flow)
        if not related:
            return
        if self.writer:
            self.writer.add(flow)  # serialized now = original response
            self.fh.flush()
            self.n_flows += 1
        self._log(flow, first)
        resp = flow.response
        if not (first and ctx.options.weblab_inject and self.inject and resp is not None):
            return
        ctype = resp.headers.get("Content-Type", "").lower()
        if flow.request.method != "GET" or "text/html" not in ctype or resp.status_code != 200:
            return
        try:
            html = resp.get_text(strict=False) or ""
        except Exception:
            return
        lower = html.lower()
        if "<html" not in lower[:5000] and "<body" not in lower and "<head" not in lower:
            return
        tag = "<script>/*weblab*/" + self.inject + "</script>"
        i = lower.find("<head")
        if i >= 0:
            j = html.find(">", i)
            html = html[: j + 1] + tag + html[j + 1 :]
        else:
            html = tag + html
        resp.set_text(html)
        for h in ("Content-Security-Policy", "Content-Security-Policy-Report-Only"):
            if h in resp.headers:
                del resp.headers[h]
        flow.metadata["weblab_injected"] = True

    def error(self, flow: http.HTTPFlow):
        if flow.metadata.get("weblab_internal"):
            return
        related, first = self._related(flow)
        if related:
            self._log(flow, first)

    def done(self):
        if self.fh:
            self.fh.close()
            self.fh = None


addons = [SessionRecorder()]
