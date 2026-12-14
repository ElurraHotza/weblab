"""Request identity and ordered response selection shared with the replay proxy."""
from __future__ import annotations

from collections import defaultdict, deque
from hashlib import sha256
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


_CACHE_KEYS = {"_", "_t", "ts", "timestamp", "nonce", "cachebust", "_cache",
               "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content"}


def normalized_url(url: str, *, relaxed: bool = False) -> str:
    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    if relaxed:
        pairs = [(k, v) for k, v in pairs if k not in _CACHE_KEYS]
    # Keep the order of repeated values, e.g. sort=price&sort=name.
    pairs.sort(key=lambda pair: pair[0])
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", urlencode(pairs), ""))


def _key(request):
    return request.method, normalized_url(request.pretty_url), sha256(request.raw_content or b"").digest()


def request_destination(request) -> str:
    """Firefox may omit Sec-Fetch-Dest on HTTP pages."""
    dest = request.headers.get("Sec-Fetch-Dest")
    if dest:
        return dest
    if request.headers.get("X-Requested-With", "").lower() == "xmlhttprequest":
        return "empty"
    accept = request.headers.get("Accept", "").lower()
    if "text/html" in accept and "application/xhtml+xml" in accept:
        return "document"
    return ""


class ReplayIndex:
    """Consume repeated responses in recording order, then reuse the last one."""

    def __init__(self, flows, *, strict=False, documents=()):
        self.responses = defaultdict(deque)
        self.documents = defaultdict(deque)
        self.aliases = {}
        requested = set(documents)
        for index, flow in enumerate(flows):
            if flow.response is None:
                continue
            key = _key(flow.request)
            self.responses[key].append((index, flow.response))
            if index in requested:
                self.documents[key].append((index, flow.response))
            if not strict:
                method, url, body = key
                alias = (method, normalized_url(url, relaxed=True), body)
                if self.aliases.setdefault(alias, key) != key:
                    self.aliases[alias] = None  # Ambiguous cache variants must not pick an arbitrary one.

    def take(self, request):
        key = _key(request)
        match = "exact"
        if key not in self.responses:
            method, url, body = key
            key = self.aliases.get((method, normalized_url(url, relaxed=True), body))
            if key is None:
                return None
            match = "cache_params"
        responses = self.responses[key]
        if self.documents.get(key) and request_destination(request) == "document":
            responses = self.documents[key]
        index, response = responses.popleft() if len(responses) > 1 else responses[0]
        return index, response, match
