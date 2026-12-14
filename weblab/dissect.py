"""Analyze page regions and capture the element tree from recorded pages."""
from __future__ import annotations

import html as htmlmod
import json
import re
import time
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from .actions import ActionRunner, last_navigation, run_session
from .addons.replay_index import normalized_url, request_destination
from .browser import replay_browser
from .coverage import coverage_markdown, element_coverage, report_coverage
from .flowsutil import read_flows, resolve_source
from .paths import PKG, THEME_CSS, ensure_dirs
from .bodies import decode_body
from .replay import ReplayProxy
from .report_output import ReportError, report_output
from .util import host_matches_site, log, write_json

KIND_CN = {"nav": "导航", "search": "搜索框", "ad": "广告/运营位", "list": "内容列表",
           "cards": "卡片列表", "dialog": "弹窗", "results": "搜索结果列表",
           "detail": "详情正文", "footer": "页脚", "toolbar": "工具栏", "tabs": "选项卡",
           "table": "表格", "table-head": "表头", "panel": "内容面板",
           "image": "图片", "background": "背景图", "caption": "图文说明"}
NOISE = ("mozilla", "aliyuncs.com", "baidu.com", "bdstatic.com", "userlogs.", "google")
SENS_KEY = re.compile(r"token|cookie|passw|pwd|secret|session|signature|ticket|authoriz|apikey|api_key|access_key|"
                      r"(^|_)(sign|auth|uid|userid|user_id|phone|mobile|email|ip)($|_)", re.I)
TOKENLIKE = re.compile(r"^[A-Za-z0-9+/=_\-.]{32,}$")
CJK = re.compile(r"[\u4e00-\u9fff]")


def redact_value(k: str, v):
    if SENS_KEY.search(k or ""):
        return "[已隐去]"
    if isinstance(v, str):
        if TOKENLIKE.match(v):
            return "[疑似令牌，已隐去]"
        return v[:40] + ("…" if len(v) > 40 else "")
    return v


def query_summary(url: str) -> dict:
    fields = {}
    for key, value in parse_qsl(urlparse(url).query, keep_blank_values=True)[:20]:
        value = redact_value(key, value)
        if key not in fields:
            fields[key] = value
        elif isinstance(fields[key], list):
            fields[key].append(value)
        else:
            fields[key] = [fields[key], value]
    return fields


def schema(obj, key="", depth=0):
    """Structure of a JSON value with short, redacted examples."""
    if depth > 5:
        return "…"
    if isinstance(obj, dict):
        return {k: schema(v, k, depth + 1) for k, v in list(obj.items())[:25]}
    if isinstance(obj, list):
        if not obj:
            return []
        return [schema(obj[0], key, depth + 1), f"…共 {len(obj)} 项"]
    if isinstance(obj, str):
        return f"str: {redact_value(key, obj)!s}"
    if obj is None:
        return "null"
    return f"{type(obj).__name__}: {redact_value(key, obj)}"


def dtext(msg) -> str:
    """Decode a mitmproxy message body; prefer UTF-8 (many CN sites omit charset)."""
    raw, _ = decode_body(msg)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return msg.get_text(strict=False) or ""
        except Exception:
            return raw.decode("utf-8", "replace")


def strip_tags(s: str) -> str:
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", htmlmod.unescape(s))


def tokens_from(body: str, ctype: str) -> list[str]:
    toks: list[str] = []
    if "json" in ctype or body[:1] in "[{":
        try:
            data = json.loads(body)
        except Exception:
            data = None
        if data is not None:
            def walk(o, k=""):
                if isinstance(o, dict):
                    for kk, vv in o.items():
                        walk(vv, kk)
                elif isinstance(o, list):
                    for vv in o[:200]:
                        walk(vv, k)
                elif isinstance(o, str):
                    v = o.strip()
                    if SENS_KEY.search(k):
                        return
                    if re.search(r"\.(png|jpe?g|gif|webp|svg)(\?|$)", v, re.I):
                        base = v.split("?")[0].rstrip("/").split("/")[-1]
                        if len(base) >= 6:
                            toks.append(base)
                    elif "<" in v and ">" in v:
                        toks.extend(tokens_from(v, "text/html"))
                    elif 6 <= len(v) <= 60 and (CJK.search(v) or re.search(r"[a-zA-Z]{3,}\s+[a-zA-Z]{3,}", v)):
                        toks.append(v)
            walk(data)
            return list(dict.fromkeys(toks))[:250]
    for m in re.finditer(r"""src=["']([^"']+\.(?:png|jpe?g|gif|webp))""", body, re.I):
        base = m.group(1).split("/")[-1]
        if len(base) >= 6:
            toks.append(base)
    for seg in re.split(r"\s{2,}|\n", strip_tags(body)):
        seg = seg.strip()
        if 6 <= len(seg) <= 60 and CJK.search(seg):
            toks.append(seg[:30])
    return list(dict.fromkeys(toks))[:250]


def body_summary(req) -> dict | None:
    if req.method == "GET":
        return None
    ctype = req.headers.get("Content-Type", "")
    text = dtext(req)
    if "json" in ctype:
        try:
            return {"type": "json", "structure": schema(json.loads(text))}
        except Exception:
            pass
    if "x-www-form-urlencoded" in ctype or ("=" in text and "{" not in text[:2]):
        pairs = parse_qsl(text, keep_blank_values=True)
        return {"type": "form", "fields": {k: redact_value(k, v) for k, v in pairs[:40]}, "field_count": len(pairs)}
    return {"type": ctype or "raw", "length": len(text)}


class Corpus:
    """Everything dissect needs from the recorded flows."""

    def __init__(self, flows_path: Path, site: str | None):
        self.docs, self.css, self.js, self.apis = {}, [], [], []
        site = site or ""
        for flow_index, f in enumerate(read_flows(flows_path)):
            req, resp = f.request, f.response
            if resp is None or resp.status_code >= 400:
                continue
            ct = resp.headers.get("Content-Type", "").lower()
            dest = request_destination(req)
            text = dtext(resp)
            url = req.pretty_url
            host = req.pretty_host
            first_party = host_matches_site(host, site) if site else True
            if (not first_party and any(n in host for n in NOISE)) or "/__weblab__/" in req.path:
                continue
            if "text/html" in ct and req.method == "GET" and dest in ("document", "iframe", ""):
                self.docs[flow_index] = {
                    "url": url, "text": text, "plain_text": strip_tags(text),
                    "size": len(resp.raw_content or b""), "dest": dest,
                    "status": resp.status_code, "flow_index": flow_index,
                    "first_party": first_party,
                }
            elif "css" in ct:
                self.css.append({"url": url, "text": text})
            elif "javascript" in ct or "ecmascript" in ct:
                self.js.append({"url": url, "text": text})
            if dest == "empty" or (not dest and "json" in ct) or (req.method != "GET" and dest != "document"):
                adlike = bool(re.search(r"(^|/)(ad|ads|advert|banner|promo|poster)(/|list|$)|/ad/|adlist|banner", req.path, re.I))
                self.apis.append({"id": len(self.apis), "method": req.method, "url": url[:400],
                                  "flow_index": flow_index, "_url": normalized_url(url),
                                  "host": host, "path": urlparse(url).path,
                                  "query": query_summary(url),
                                  "request_body": body_summary(req), "status": resp.status_code,
                                  "content_type": ct.split(";")[0], "size": len(resp.raw_content or b""),
                                  "adlike": adlike, "_text": text, "_ctype": ct})
        for a in self.apis:
            a["tokens"] = tokens_from(a["_text"], a["_ctype"])
            a["response"] = self._resp_summary(a)
        self.css_rules = []
        for c in self.css:
            body = re.sub(r"(?s)/\*.*?\*/", "", c["text"])
            for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", body):
                selector = m.group(1).strip()
                if selector.startswith("@") or not selector:
                    continue
                classes = set(re.findall(r"\.([A-Za-z_][\w-]*)", selector))
                if classes:
                    self.css_rules.append((c["url"], selector[:160], m.group(2).strip()[:220], classes, selector))
        log(f"素材：HTML 文档 {len(self.docs)}、CSS {len(self.css)}（{len(self.css_rules)} 条规则）、JS {len(self.js)}、接口 {len(self.apis)}")

    @staticmethod
    def _resp_summary(a):
        t, ct = a["_text"], a["_ctype"]
        if "json" in ct or t[:1] in "[{":
            try:
                return {"kind": "json", "structure": schema(json.loads(t))}
            except Exception:
                pass
        if "html" in ct or "<" in t[:200]:
            tags = Counter(re.findall(r"<([a-zA-Z][a-zA-Z0-9]*)", t))
            return {"kind": "html 片段", "top_tags": dict(tags.most_common(6)), "text_start": strip_tags(t)[:80]}
        return {"kind": ct or "unknown", "length": len(t)}

    def doc_for(self, url: str, flow_index: int | None = None):
        if flow_index is not None:
            return self.docs.get(flow_index)
        key = normalized_url(url)
        matches = [d for d in self.docs.values() if normalized_url(d["url"]) == key]
        return matches[0] if len(matches) == 1 else None

    def css_for(self, classes: list[str], own: list[str] | None = None, limit=10):
        cs = set(classes)
        own = set(own or [])
        hits = []
        for url, sel_short, body, sel_classes, sel_full in self.css_rules:
            inter = sel_classes & cs
            if not inter:
                continue
            last = re.findall(r"\.([A-Za-z_][\w-]*)", sel_full.split(",")[0].split()[-1]) if sel_full.split() else []
            score = len(inter) + (2 if last and last[-1] in cs else 0) + (4 if last and last[-1] in own else 0)
            hits.append((score, url, sel_short, body))
        hits.sort(key=lambda x: -x[0])
        files = Counter(h[1] for h in hits)
        return {"total": len(hits), "by_file": files.most_common(4),
                "rules": [{"file": u, "selector": s, "body": b} for _, u, s, b in hits[:limit]]}

    def js_refs(self, ids: list[str], classes: list[str], extra_docs: list[str], limit=6):
        needles = []
        for i in ids[:6]:
            needles += [f"#{i}", f"getElementById(\"{i}\")", f"getElementById('{i}')"]
        for c in classes[:8]:
            if len(c) >= 4:
                needles.append(f".{c}")
        sources = [(j["url"], j["text"]) for j in self.js]
        for d in extra_docs:
            for m in re.finditer(r"(?is)<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", d or ""):
                sources.append(("（HTML 内联脚本）", m.group(1)))
        out, seen = [], set()
        for n in needles:
            for url, text in sources:
                i = text.find(n)
                if i < 0 or (url, n) in seen:
                    continue
                if n.startswith(".") and text[i + len(n):i + len(n) + 1].isalnum():
                    continue
                seen.add((url, n))
                snip = re.sub(r"\s+", " ", text[max(0, i - 60): i + 80])
                out.append({"file": url, "needle": n, "snippet": snip})
                break
            if len(out) >= limit:
                break
        return out

    def api_callers(self, api: dict, limit=2):
        segs = [s for s in api["path"].split("/") if s]
        cands = ["/".join(segs[-k:]) for k in (3, 2) if len(segs) >= k]
        if segs and len(segs[-1]) >= 6:
            cands.append(segs[-1])
        for needle in cands:
            out = []
            for j in self.js:
                i = j["text"].find(needle)
                if i >= 0:
                    out.append({"file": j["url"], "needle": needle,
                                "snippet": re.sub(r"\s+", " ", j["text"][max(0, i - 70): i + 70])})
                    if len(out) >= limit:
                        break
            if out:
                return out
        return []


def redact_html(s: str) -> str:
    s = re.sub(r'(?is)(<input\b[^>]*type=["\']?(?:hidden|password)[^>]*?\bvalue=)(["\'])(.*?)\2', r"\1\2[已隐去]\2", s)
    s = re.sub(r'(\b[\w-]+=)(["\'])([A-Za-z0-9+/=_\-.]{32,})\2', r'\1\2[疑似令牌]\2', s)
    return s


def api_public(a: dict) -> dict:
    return {k: v for k, v in a.items() if not k.startswith("_") and k != "tokens"}


def trigger_api_list(corpus: Corpus, trigger: list[dict]) -> list[dict]:
    """Prefer the response actually served. Older logs need an unambiguous full URL."""
    indexed = {a["flow_index"]: a for a in corpus.apis if "flow_index" in a}
    seen, out = set(), []
    for t in trigger or []:
        if t.get("result", "hit") != "hit":
            continue
        if t.get("flow_index") is not None:
            m = indexed.get(t["flow_index"])
        else:
            url = normalized_url(t["url"])
            matches = [a for a in corpus.apis if a["method"] == t["method"]
                       and (a.get("_url") or normalized_url(a["url"])) == url]
            m = matches[0] if len(matches) == 1 else None
        if m and m["id"] not in seen:
            seen.add(m["id"])
            out.append(m)
    return out


def related_apis(block, state, corpus, recent, recent_matches):
    """Associate response text separately from evidence about the request's timing."""
    current = {api["id"] for api in recent}
    endpoints = {(a["method"], a["host"], a["path"]) for a in recent}
    candidates = []
    for aid, match in block.get("api_hits", {}).items():
        api = corpus.apis[int(aid)]
        # Different searches and successive pages commonly share titles and thumbnails.
        if api["id"] not in current and (api["method"], api["host"], api["path"]) in endpoints:
            continue
        hits = match["hits"]
        if hits >= 2 or (hits and (api["adlike"] or api["id"] in current)):
            candidates.append((api, hits, match["example"]))
    if block["kind"] == "search" and state["action"]:
        selectors = {block.get("input_selector"), block.get("button_selector")}
        seen = {api["id"] for api, _, _ in candidates}
        if any(selector and selector in selectors for selector in state.get("action_selectors", [])):
            for api in recent:
                if api["id"] not in seen and re.search("search|query|find", api["path"], re.I):
                    candidates.append((api, 0, None))

    candidates.sort(key=lambda item: (item[0]["id"] not in current, -item[1]))
    attached = []
    for api, hits, example in candidates[:4]:
        observed = api["id"] in current
        after_action = observed and state["action"]
        evidence = []
        if observed:
            when = "操作后" if after_action else "采集此状态时"
            method = recent_matches.get(api.get("flow_index"))
            basis = {"exact": "请求参数匹配", "cache_params": "忽略缓存参数后匹配"}.get(method, "网址匹配")
            evidence.append(f"{when}命中录制响应，{basis}")
        if hits:
            evidence.append(f"区块与响应有 {hits} 处内容吻合，例如「{example}」")
        else:
            evidence.append("搜索控件与请求时间接近，未找到相同内容")
        attached.append({
            **api_public(api), "hits": hits, "example": example, "after_action": after_action,
            "basis": "request_and_content" if hits and observed else "content" if hits else "timing",
            "evidence": evidence, "callers": corpus.api_callers(api),
        })
    return attached


def explain(b: dict, state: dict, corpus: Corpus, recent: list[dict], recent_matches: dict) -> dict:
    doc = corpus.docs.get(state["document_index"])
    samples = [s for s in b.get("text_samples", []) if s]
    ssr = [s for s in samples if doc and s in doc["plain_text"]]
    attached = related_apis(b, state, corpus, recent, recent_matches)
    kind = b["kind"]
    if kind in ("list", "cards") and not state.get("has_detail") and (
            any(re.search(r"search|query", x["path"], re.I) and x["hits"] >= 2 for x in attached) or
            (state.get("term") and b.get("term_count", 0) >= 3) or
            (b.get("count_hint") and (b.get("item_count") or 0) >= 5)):
        kind = "results"
    css = corpus.css_for(b.get("classes", []), b.get("own_classes"))
    js = corpus.js_refs(b.get("ids", []), b.get("classes", []), [doc["text"]] if doc else [])
    rect = b["rect"]
    details = [f"{rect['w']} × {rect['h']} px", f"x {rect['x']} · y {rect['y']}"]
    for key, unit in (("links", "个链接"), ("img_count", "张图"), ("column_count", "列"),
                      ("item_count", "个条目"), ("control_count", "个导航控件"), ("text_len", "字")):
        if b.get(key):
            details.append(f"{b[key]} {unit}")
    notes = [" · ".join(details)]
    if kind == "search":
        notes.append(f"输入框 `{b.get('input_selector')}`" +
                     (f"，提交控件 `{b['button_selector']}`" if b.get("button_selector") else ""))
    if kind in ("background", "image"):
        notes.append("来自图片元素。" if b.get("asset") else "来自计算样式中的背景图。")
    if b.get("innertext_gap"):
        notes.append("浏览器返回的可见文字较少，已补充有布局框的文本节点。")
    if doc and samples:
        observation = f"抽查 {len(samples)} 段文字，原始 HTML 中找到 {len(ssr)} 段"
        if ssr:
            observation += f"，例如「{ssr[0]}」"
        notes.append(observation + "。")
    if css["total"]:
        notes.append(f"{css['total']} 条 CSS 规则引用了区块内的类名。实际样式可在元素视图查看。")
    if js:
        notes.append(f"在脚本文本中找到 {len(js)} 处 ID 或类名引用。")
    return {"kind": kind, "kind_cn": KIND_CN.get(kind, kind), "explain": notes, "css": css, "js": js,
            "apis": attached, "ssr_samples": ssr, "html": redact_html(b["html"])}


PREPARE_FRAME = """
return (async () => {
    const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
    const key = Symbol.for("weblab.capture.animations");
    const active = () => document.getAnimations().filter(animation => animation.playState === "running");
    const settling = active().filter(animation => Number.isFinite(animation.effect?.getComputedTiming().endTime));
    const fonts = document.fonts ? [document.fonts.ready] : [];
    await Promise.race([Promise.allSettled([...fonts, ...settling.map(animation => animation.finished)]), delay(1200)]);
    const paused = document[key] = active();
    for (const animation of paused) animation.pause();
    await Promise.race([Promise.allSettled(paused.map(animation => animation.ready)), delay(180)]);
})();
"""

FRAME_POSITION = """
const root = document.documentElement;
let hash = 2166136261;
function add(value) {
    hash = Math.imul(hash ^ value, 16777619);
}
function measure(container) {
    const markup = container.innerHTML;
    for (let i = 0; i < markup.length; i++) add(markup.charCodeAt(i));
    for (const element of container.querySelectorAll("*")) {
        const rect = element.getBoundingClientRect();
        if (!rect.width && !rect.height) continue;
        for (const edge of [rect.left, rect.top, rect.right, rect.bottom]) add(Math.round(edge * 4));
        if (element.localName === "select") add(element.selectedIndex);
        if (element.localName === "input") add(Number(element.checked));
        if (element.shadowRoot) measure(element.shadowRoot);
        if (element.localName === "iframe" && element.contentDocument?.body) measure(element.contentDocument.body);
    }
}
measure(document.body);
return [location.href, scrollX, scrollY, root.clientWidth, root.clientHeight,
    root.scrollWidth, root.scrollHeight, hash];
"""

RESUME_FRAME = """
const key = Symbol.for("weblab.capture.animations");
const paused = document[key] || [];
delete document[key];
for (const animation of paused) if (animation.playState === "paused") animation.play();
"""


class StateCollector:
    def __init__(self, out: Path, corpus: Corpus, term: str):
        self.out, self.corpus, self.term = out, corpus, term
        self.states = []
        self.document_index = None
        self.last = None
        self.js = (PKG / "dissect_blocks.js").read_text(encoding="utf-8")
        self.api_payload = [{"id": a["id"], "tokens": a["tokens"], "adlike": a["adlike"]} for a in corpus.apis if a["tokens"]]

    def capture_frame(self, wd, png: Path, payload: list[dict]):
        for attempt in range(3):
            try:
                wd.js(PREPARE_FRAME, timeout=10)
                position = wd.js(FRAME_POSITION)
                data = wd.js("return (function(){" + self.js + "}).apply(null, arguments);", [payload, self.term], timeout=180)
                try:
                    wd.shot(png, full=True)
                    image_rect = {"x": 0, "y": 0, "w": data["page_w"], "h": data["page_h"]}
                except Exception:
                    wd.shot(png)
                    image_rect = {"x": position[1], "y": position[2], "w": data["viewport_w"], "h": data["viewport_h"]}
                if position == wd.js(FRAME_POSITION):
                    return data, image_rect, True
            finally:
                wd.js(RESUME_FRAME, timeout=10)
            if attempt < 2:
                log("  页面在截图期间移动，重新取帧")
        log("  页面持续移动，保留截图和 DOM")
        return data, image_rect, False

    def capture(self, wd, label: str, trigger: list[dict], *, entry: dict | None = None):
        navigation = last_navigation(trigger)
        if navigation:
            self.document_index = navigation.get("flow_index")
            if navigation.get("result") == "miss":
                raise ReportError("页面请求未命中录制响应")
        elif entry is None:
            self.document_index = None
        direct = bool(entry and entry.get("how", "").startswith("goto_recorded"))
        action = bool(entry and entry["type"] in ("click", "key", "check") and not direct)
        n = len(self.states) + 1
        time.sleep(0.4)
        doc = self.corpus.doc_for(wd.url(), self.document_index)
        doc_text = doc["plain_text"] if doc else ""
        recent = trigger_api_list(self.corpus, trigger)
        trig_ids = {a["id"] for a in recent}
        payload = [{**a, "tokens": a["tokens"] if a["id"] in trig_ids else [x for x in a["tokens"] if x not in doc_text]}
                   for a in self.api_payload]
        png = self.out / f"state_{n}.png"
        data, image_rect, aligned = self.capture_frame(wd, png, payload)
        dom = self.out / f"state_{n}-dom.html.txt"
        dom.write_text(redact_html(data["document_html"]), encoding="utf-8")
        elements = data["elements"]
        for node in elements:
            node["html"] = redact_html(node["html"])
        state = {"n": n, "label": label, "url": data["url"], "title": data["title"], "page_w": data["page_w"],
                 "document_index": doc["flow_index"] if doc else None,
                 "step": entry["step"] if entry else None, "direct": direct, "action": action,
                 "page_h": data["page_h"], "screenshot": png.name, "term": self.term,
                 "screenshot_rect": image_rect, "screenshot_aligned": aligned, "elements": elements, "dom_file": dom.name,
                 "has_detail": any(b["kind"] == "detail" for b in data["blocks"]),
                 "trigger_requests": [{"method": t["method"], "url": t["url"].split("?")[0][:200],
                                       "result": t.get("result"), "match": t.get("match")}
                                      for t in trigger if t.get("result") != "stubbed_noise"][:40]}
        state["coverage"] = element_coverage(state)
        if action:
            state["action_selectors"] = [entry["recorded"].get(key) for key in ("selector", "selector_alt")]
        recent_matches = {r["flow_index"]: r.get("match") for r in trigger if r.get("flow_index") is not None}
        blocks = []
        for b in data["blocks"]:
            info = explain(b, state, self.corpus, recent, recent_matches)
            details = {key: b[key] for key in ("item_count", "control_count", "column_count", "asset", "appearance", "element", "label") if key in b}
            blocks.append({"id": f"s{n}b{len(blocks) + 1}", "rect": b["rect"], "selector": b["selector"],
                           "text": b["text"][:300], **details, **info})
        state["blocks"] = blocks
        self.states.append(state)
        log(f"  状态 {n}「{data['title'][:30]}」拆出 {len(blocks)} 块：" + "、".join(x["kind_cn"] for x in blocks))

    def hook(self, wd, entry, step):
        navigation = last_navigation(entry["replayed_requests"])
        if navigation and navigation["result"] == "miss":
            # The proxy's empty 404 is not a recorded state, even after a subsequent scroll.
            self.document_index = None
            self.last = wd.js(FRAME_POSITION)
            return
        if entry["status"] != "ok":
            return
        signature = wd.js(FRAME_POSITION)
        if signature != self.last or navigation:
            self.capture(wd, f"步骤 {entry['step']} {step['type']} 之后", entry["replayed_requests"], entry=entry)
            self.last = signature


def guess_term(src: dict, corpus: Corpus) -> str:
    if src.get("actions"):
        acts = json.loads(src["actions"].read_text(encoding="utf-8"))["actions"]
        vals = [a.get("value") for a in acts if a.get("type") == "input" and not a.get("masked") and a.get("value")]
        if vals:
            return vals[-1][:30]
    for a in corpus.apis:
        rb = a.get("request_body") or {}
        for k, v in (rb.get("fields") or {}).items():
            if re.search(r"keyword|key|kw|query|q$", k, re.I) and isinstance(v, str) and CJK.search(v):
                return v[:30]
    return ""


def cmd_dissect(args) -> int:
    ensure_dirs()
    src = resolve_source(args.source)
    destination = Path(args.out).expanduser() if args.out else src["dir"] / "dissect"
    with report_output(destination, analysis=True) as out:
        _analyze(args, src, out)
    log(f"完成 → {destination / ('report.md' if args.md_only else 'index.html')}")
    return 0


def _analyze(args, src: dict, out: Path):
    corpus = Corpus(src["flows"], src.get("site"))
    term = args.term or guess_term(src, corpus)
    col = StateCollector(out, corpus, term)
    steps = []
    omissions = {}
    if src["kind"] == "session" and src.get("actions") and not args.pages_only:
        log("按操作时间线离线回放，并解析变化后的页面…")
        _, steps, _ = run_session(src["dir"], out=out / "_replay", hook=col.hook, quiet_dir_name="dissect_replay")
    docs = [d for d in corpus.docs.values() if d["first_party"] and d["dest"] != "iframe"
            and 200 <= d["status"] < 300 and d["text"].strip()]
    captured = {state["document_index"] for state in col.states}
    pending = [document for document in docs if document["flow_index"] not in captured]
    if args.max_pages is not None:
        limit = max(0, args.max_pages)
        omissions.update((doc["flow_index"], "已达到补解析页数上限") for doc in pending[limit:])
        pending = pending[:limit]
    if pending:
        log(f"逐页补解析 {len(pending)} 个录到的 HTML 文档")
        with ReplayProxy(src["flows"], out / "_pages_replay",
                         documents=[d["flow_index"] for d in pending]) as proxy:
            with replay_browser(proxy.port, out / "geckodriver.log") as wd:
                runner = ActionRunner(wd, proxy, out)
                for d in pending:
                    t0 = time.time()
                    try:
                        wd.get(d["url"])
                        runner.settle(t0)
                        col.capture(wd, f"打开 {urlparse(d['url']).path}", proxy.requests_since(int(t0 * 1000)))
                    except ReportError as e:
                        omissions[d["flow_index"]] = str(e)
                    except Exception as e:
                        omissions[d["flow_index"]] = "页面加载或状态采集失败"
                        log(f"  补解析失败 {d['url'][:80]}: {e}")
    if not col.states:
        raise ReportError("未解析到页面状态")
    captured = {state["document_index"] for state in col.states}
    result = {"source": str(src["dir"]), "kind": src["kind"], "site": src.get("site"), "term": term,
              "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
              "apis": [api_public(a) for a in corpus.apis], "states": col.states,
              "coverage": report_coverage(out, docs, col.states, steps, omissions),
              "recorded_pages": len(docs),
              "unparsed_pages": [d["url"] for d in docs if d["flow_index"] not in captured]}
    write_json(out / "dissect.json", result)
    write_markdown(out / "report.md", result)
    if not args.md_only:
        (out / "index.html").write_text(render_html(result), encoding="utf-8")


def render_html(result: dict, *, workbench_url: str = "", nonce: str = "") -> str:
    tpl = (PKG / "dissect_template.html").read_text(encoding="utf-8")
    tpl = tpl.replace("/*__THEME__*/", THEME_CSS.read_text(encoding="utf-8"))
    back = ""
    if workbench_url:
        back = (f'<a class="back-workbench" href="{htmlmod.escape(workbench_url, quote=True)}">'
                '<span aria-hidden="true">←</span> 返回工作台</a>')
    tpl = tpl.replace("<!--__WORKBENCH_LINK__-->", back)
    if nonce:
        tpl = tpl.replace("<script>", f'<script nonce="{htmlmod.escape(nonce, quote=True)}">')
    payload = json.dumps(result, ensure_ascii=False).replace("<", "\\u003c")
    return tpl.replace("/*__DATA__*/null", payload)


def write_markdown(path: Path, res: dict):
    L = [f"# 解析页面报告 — {res.get('site') or ''}", "", f"- 来源：`{res['source']}`（{res['kind']}）",
         f"- 生成：{res['generated']}；搜索词：{res['term'] or '—'}", f"- 录到的接口：{len(res['apis'])} 个", ""]
    if res.get("coverage"):
        L += coverage_markdown(res["coverage"], len(res["states"]))
    for s in res["states"]:
        L += [f"## 状态 {s['n']}：{s['title']}", "", f"- {s['label']}；URL `{s['url'][:120]}`；截图 `{s['screenshot']}`（{s['page_w']}×{s['page_h']}px）", ""]
        if s.get("screenshot_aligned") is False:
            L += ["- 画面持续移动，请通过 DOM 查看这一状态的元素。", ""]
        if s.get("coverage"):
            c = s["coverage"]
            L += [f"- {len(s['elements'])} 个 DOM 元素，{c['positioned']} 个有布局框，其中 {c['selectable']} 个在截图中可点选。"
                  f"另标注 {c['text']} 处文字和 {c['decorations']} 处生成内容。 [DOM 源码]({s['dom_file']})", ""]
            if c["unavailable_frames"]:
                L += [f"- {c['unavailable_frames']} 个嵌入页仅能标注外框。", ""]
        for b in s["blocks"]:
            L += [f"### {b['kind_cn']}（`{b['selector'][:80]}`）", ""]
            L += [f"- {x}" for x in b["explain"]] + [""]
            if b.get("asset"):
                L += [f"- 图片来源 `{b['asset']}`", ""]
            if b.get("appearance"):
                L += ["```css", *[f"{key}: {value}" for key, value in b["appearance"].items()], "```", ""]
            if b["apis"]:
                L.append("**接口**")
                for a in b["apis"]:
                    L.append(f"- `{a['method']} {a['host']}{a['path']}` · {a['status']} · {a['content_type']} · {a['size']} B")
                    L.extend(f"  - {note}" for note in a.get("evidence", []))
                    if a.get("query"):
                        L.append(f"  - 查询参数 `{json.dumps(a['query'], ensure_ascii=False)}`")
                    if a.get("request_body"):
                        L.append(f"  - 请求体：`{json.dumps(a['request_body'], ensure_ascii=False)[:300]}`")
                    L.append(f"  - 响应结构：`{json.dumps(a['response'], ensure_ascii=False)[:400]}`")
                L.append("")
            if b["css"]["rules"]:
                L.append("**CSS（前 3 条）**")
                for r in b["css"]["rules"][:3]:
                    L.append(f"- `{r['selector'][:80]}` {{ {r['body'][:100]} }} — {urlparse(r['file']).path.split('/')[-1]}")
                L.append("")
            L += ["<details><summary>HTML 片段</summary>", "", "```html", b["html"][:1500], "```", "</details>", ""]
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
