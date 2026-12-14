"""replay-actions: replay a recorded action timeline on top of the offline
site replay, screenshot every step and compare the requests each step
triggers (recorded vs replayed). Failed selectors are reported, never faked."""
from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlsplit

from .addons.replay_index import normalized_url
from .browser import replay_browser
from .flowsutil import resolve_source
from .paths import ensure_dirs
from .replay import ReplayProxy
from .report_output import report_output
from .util import log, write_json

FIND_JS = r"""
const [sel, alt, href, text] = arguments;
function vis(e){const r=e.getBoundingClientRect(); return r.width>0 && r.height>0;}
function norm(s){return (s||'').replace(/\s+/g,' ').trim();}
let el=null, how=null;
try { if (sel) { el=document.querySelector(sel); if (el) how='selector'; } } catch(e) {}
if (el && text && !vis(el)) { el=null; how=null; }
if (!el && alt) { try { el=document.querySelector(alt); if (el) how='selector_alt'; } catch(e) {} }
if (!el && href) { el=[...document.querySelectorAll('a[href]')].find(a=>a.getAttribute('href')===href && vis(a)) || null; if (el) how='href'; }
if (!el && text) {
  const c=[...document.querySelectorAll('a,button,input[type=button],input[type=submit],[role=button],li,span,div')]
    .filter(e=>vis(e) && norm(e.innerText||e.value).slice(0,40)===text);
  c.sort((a,b)=>a.getElementsByTagName('*').length-b.getElementsByTagName('*').length);
  if (c.length) { el=c[0]; how='text'; }
}
if (!el) return null;
el.scrollIntoView({block:'center'});
return {el: el, how: how, visible: vis(el), text: norm(el.innerText||el.value).slice(0,40)};
"""

API_DESTS = ("empty", "document", "")


def last_navigation(requests: list[dict]) -> dict | None:
    return next((r for r in reversed(requests) if r.get("dest") == "document"), None)


def frame_pages(actions: list[dict], requests: list[dict] | None = None) -> set:
    """Pages (recorder page ids) that ran inside an iframe: flagged by the recorder, or (older
    sessions) whose URL was only ever requested with Sec-Fetch-Dest: iframe."""
    frame_urls = {r["url"] for r in (requests or []) if r.get("dest") in ("iframe", "frame")}
    doc_urls = {r["url"] for r in (requests or []) if r.get("dest") == "document"}
    out = set()
    for a in actions:
        if a.get("frame") or (a.get("type") == "nav" and a.get("url") in frame_urls and a.get("url") not in doc_urls):
            out.add(a.get("page"))
    return out


def _attach_nav_expect(steps: list[dict], nav: dict) -> None:
    """Attach a recorded navigation to the step that caused it.

    Also stamp the same expect onto recent click/key/check in the same burst
    (e.g. Enter then Search button), so replay can goto the recorded page
    instead of re-submitting a live search/navigation.
    """
    steps[-1].setdefault("expect", []).append(nav)
    kind = nav.get("kind") or "load"
    if kind not in ("load", "pushState", "replaceState"):
        return
    for prev in reversed(steps[:-1]):
        pt = prev["type"]
        if prev.get("expect"):
            break
        if pt in ("click", "key", "check"):
            if nav["ts"] - prev["rec"][-1]["ts"] < 8000:
                if nav not in prev.setdefault("expect", []):
                    prev["expect"].append(nav)
            else:
                break
        elif pt in ("input", "scroll"):
            continue
        else:
            break


def prepare_steps(actions: list[dict], requests: list[dict] | None = None) -> list[dict]:
    skip = frame_pages(actions, requests)
    actions = [a for a in actions if a.get("page") not in skip]
    steps: list[dict] = []
    last_trigger = -10**15
    for a in actions:
        t = a.get("type")
        if t == "nav":
            follows = steps and (a["ts"] - last_trigger < 8000 or a.get("kind") in ("pushState", "replaceState", "hashchange", "popstate"))
            if follows:
                _attach_nav_expect(steps, a)
            else:
                steps.append({"type": "nav", "url": a["url"], "rec": [a]})
        elif t in ("click", "key", "check"):
            steps.append({"type": t, "rec": [a]})
            last_trigger = a["ts"]
        elif t == "input":
            if steps and steps[-1]["type"] == "input" and steps[-1]["rec"][-1].get("selector") == a.get("selector"):
                steps[-1]["rec"].append(a)
            else:
                steps.append({"type": "input", "rec": [a]})
        elif t == "scroll":
            if steps and steps[-1]["type"] == "scroll":
                steps[-1]["rec"].append(a)
            else:
                steps.append({"type": "scroll", "rec": [a]})
    _suppress_duplicate_nav_triggers(steps)
    return steps


def expected_document_url(step: dict) -> str | None:
    """Final recorded document URL this step is known to have led to, if any."""
    urls = []
    for e in step.get("expect", []):
        if e.get("type") != "nav":
            continue
        kind = e.get("kind") or "load"
        url = e.get("url") or ""
        if not url:
            continue
        if kind in ("load", "pushState", "replaceState", "popstate", "hashchange"):
            urls.append(url)
    return urls[-1] if urls else None


def _suppress_duplicate_nav_triggers(steps: list[dict]) -> None:
    """After the first click/key that leads to a recorded document load, mark the
    rest of that submit burst (trailing inputs, duplicate Enter/Search) so replay
    does not re-fire them once we already goto'd the recorded page.
    """
    i = 0
    while i < len(steps):
        dest = expected_document_url(steps[i])
        loadish = any((e.get("kind") or "load") in ("load", "pushState", "replaceState")
                      for e in steps[i].get("expect", []))
        if steps[i]["type"] in ("click", "key", "check") and dest and loadish:
            j = i + 1
            while j < len(steps):
                st = steps[j]
                if st["type"] == "input" and st["rec"][-1]["ts"] <= steps[i]["expect"][-1]["ts"]:
                    st["skip_as"] = "pre_nav_trailing_input"
                    j += 1
                    continue
                if st["type"] in ("click", "key", "check"):
                    d2 = expected_document_url(st)
                    if d2 and st["expect"][-1] is steps[i]["expect"][-1]:
                        st["skip_as"] = "duplicate_nav_trigger"
                        j += 1
                        continue
                break
            i = j
        else:
            i += 1


def _key(r: dict) -> tuple[str, str]:
    return r["method"], normalized_url(r["url"])


def _request_labels(keys: set[tuple[str, str]]) -> list[str]:
    # Use the complete query for comparison only, not in the shareable summary.
    labels = []
    for method, url in sorted(keys):
        parts = urlsplit(url)
        labels.append(f"{method} {parts.netloc}{parts.path}")
    return labels


def recorded_requests(step: dict) -> list[dict]:
    out = []
    for a in step["rec"] + step.get("expect", []):
        out += a.get("requests", [])
    return out


class ActionRunner:
    def __init__(self, wd, proxy: ReplayProxy, out: Path):
        self.wd, self.proxy, self.out = wd, proxy, out

    def settle(self, t0: float, min_s=1.5, max_s=10.0, quiet_s=1.2):
        start = time.time()
        while True:
            el = time.time() - start
            reqs = self.proxy.requests_since(int(t0 * 1000))
            last = max([r["ts"] for r in reqs], default=int(t0 * 1000)) / 1000
            try:
                ready = self.wd.js("return document.readyState") == "complete"
            except Exception:
                ready = False
            if el >= min_s and ready and time.time() - last >= quiet_s:
                return
            if el >= max_s:
                return
            time.sleep(0.25)

    def find(self, a: dict):
        try:
            return self.wd.js(FIND_JS, [a.get("selector"), a.get("selector_alt"), a.get("href"), a.get("text")])
        except Exception as e:
            return {"error": str(e)[:200]}

    def _goto_recorded(self, dest: str, res: dict, note: str) -> dict:
        self.wd.get(dest)
        res["status"] = "ok"
        res["how"] = note
        res["goto"] = dest
        return res

    def do(self, step: dict) -> dict:
        wd, a = self.wd, step["rec"][-1]
        res: dict = {"status": "ok"}
        t = step["type"]
        dest = expected_document_url(step)
        try:
            here = wd.url()
        except Exception:
            here = ""

        if step.get("skip_as"):
            if dest and normalized_url(dest) != normalized_url(here):
                return self._goto_recorded(dest, res, f"goto_recorded({step['skip_as']})")
            res.update(status="skipped", how=step["skip_as"], reason="已合并到同一次页面跳转")
            if dest:
                res["goto"] = dest
            return res

        # Keep the step type (click/key/…), but if recording shows it navigated
        # to another document, load that exact recorded URL from the offline proxy
        # instead of re-firing a live search/submit that often misses.
        if t in ("click", "key", "check") and dest:
            loaded = any(e.get("kind", "load") == "load" for e in step["expect"])
            if loaded or normalized_url(dest) != normalized_url(here):
                return self._goto_recorded(dest, res, f"goto_recorded({t})")
            res.update(status="skipped", how=f"already_at_recorded({t})", reason="已在录制的目标页面")
            res["goto"] = dest
            return res

        if t == "nav":
            wd.get(step["url"])
            res["how"] = "goto"
        elif t == "scroll":
            wd.js("window.scrollTo(arguments[0], arguments[1]);", [a.get("x", 0), a.get("y", 0)])
            res["how"] = f"scrollTo y={a.get('y')}"
        elif t == "input":
            if a.get("masked"):
                return {"status": "skipped", "reason": "字段已打码（密码/隐藏/敏感），不回填"}
            f = self.find(a)
            if not f or "el" not in (f or {}):
                return {"status": "fail", "reason": "selector_not_found", "detail": f}
            res["how"] = f["how"]
            try:
                wd.clear(f["el"])
                wd.type(f["el"], a.get("value", ""))
            except Exception:
                wd.js("const e=arguments[0]; e.focus(); e.value=arguments[1]; e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true}));",
                      [f["el"], a.get("value", "")])
                res["how"] += "+js_value"
        elif t == "key":
            f = self.find(a)
            if not f or "el" not in (f or {}):
                return {"status": "fail", "reason": "selector_not_found", "detail": f}
            wd.type(f["el"], "\ue007")
            res["how"] = f["how"]
        elif t in ("click", "check"):
            f = self.find(a)
            if not f or "el" not in (f or {}):
                return {"status": "fail", "reason": "selector_not_found", "detail": f}
            res["how"] = f["how"]
            res["found_text"] = f.get("text")
            if a.get("text") and f.get("text") and f["text"] != a["text"]:
                res["text_mismatch"] = True
            try:
                wd.click(f["el"])
            except Exception as e:
                wd.js("arguments[0].click();", [f["el"]])
                res["how"] += "+js_click"
                res["native_click_error"] = str(e)[:120]
        return res

    def run(self, steps: list[dict], hook=None) -> list[dict]:
        results = []
        for i, step in enumerate(steps, 1):
            a = step["rec"][-1]
            before = set(self.wd.handles())
            t0 = time.time()
            try:
                url_before = self.wd.url()
            except Exception:
                url_before = ""
            try:
                res = self.do(step)
            except Exception as e:
                res = {"status": "fail", "reason": "exception", "detail": str(e)[:300]}
            if res["status"] == "ok":
                time.sleep(0.6)
                new = [h for h in self.wd.handles() if h not in before]
                if new:
                    self.wd.switch(new[-1])
                    res["switched_tab"] = True
                self.settle(t0)
            shot = self.out / f"step_{i:02d}_{step['type']}.png"
            try:
                self.wd.shot(shot)
            except Exception:
                shot = None
            rep = [r for r in self.proxy.requests_since(int(t0 * 1000)) if r["result"] != "stubbed_noise"]
            navigation = last_navigation(rep)
            if res["status"] == "ok" and navigation and navigation["result"] == "miss":
                res.update(status="fail", reason="页面请求未命中录制响应")
            rec = recorded_requests(step)
            rec_keys = {_key(r) for r in rec if r.get("dest") in API_DESTS or r["method"] != "GET"}
            rep_keys = {_key(r) for r in rep if r["result"] == "hit"
                        and (r.get("dest") in API_DESTS or r["method"] != "GET")}
            try:
                url_after, title_after = self.wd.url(), self.wd.title()
            except Exception:
                url_after, title_after = "", ""
            expect = [e["url"] for e in step.get("expect", [])]
            entry = {
                "step": i, "type": step["type"],
                "recorded": {k: a.get(k) for k in ("selector", "selector_alt", "text", "href", "value", "masked", "url", "y", "key") if a.get(k) is not None},
                **res, "url_before": url_before, "url_after": url_after, "title_after": title_after,
                "expected_urls": expect,
                "url_match": (url_after.split("#")[0] in [u.split("#")[0] for u in expect]) if expect else None,
                "screenshot": shot.name if shot else None,
                "replayed_requests": [{k: r[k] for k in ("method", "url", "result", "status", "dest", "flow_index", "match")
                                       if k in r} for r in rep],
                "replayed_count": len(rep), "replayed_miss": sum(r["result"] == "miss" for r in rep),
                "recorded_api_doc": _request_labels(rec_keys),
                "replayed_api_doc": _request_labels(rep_keys),
                "api_doc_overlap": round(len(rec_keys & rep_keys) / len(rec_keys), 2) if rec_keys else None,
            }
            results.append(entry)
            log(f"  step {i:02d} {step['type']:<6} {entry['status']:<7} {entry.get('how', entry.get('reason', ''))} "
                f"→ {title_after[:30]} 请求 {len(rep)}(miss {entry['replayed_miss']}) 接口吻合 {entry['api_doc_overlap']}")
            if hook:
                try:
                    hook(self.wd, entry, step)
                except Exception as e:
                    entry["capture_error"] = True
                    log(f"  hook 出错: {e}")
        return results


def write_report(out: Path, src: dict, steps: list[dict], results: list[dict]):
    ok = sum(r["status"] == "ok" for r in results)
    fail = [r for r in results if r["status"] == "fail"]
    lines = ["# 操作回放报告", "", f"- session: `{src['dir']}`", f"- 步骤 {len(results)}：成功 {ok}，失败 {len(fail)}，跳过 {sum(r['status']=='skipped' for r in results)}",
             "- 操作时间线完整保留；若某步在录制时导致跳转，回放会 `goto` 本地已录制的目标页（`goto_recorded`），避免重新提交搜索/表单踩空",
             "- 每步对比「录制时这一步触发的接口/文档请求」和「离线回放时触发的」", "",
             "| # | 类型 | 录制目标 | 结果 | 定位方式 | 回放后页面 | 回放请求(未命中) | 接口吻合 | 截图 |", "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        rec = r["recorded"]
        tgt = rec.get("text") or rec.get("value") or rec.get("url") or rec.get("selector") or ""
        lines.append(f"| {r['step']} | {r['type']} | {str(tgt)[:40].replace('|','/')} | {r['status']}{(' ' + r.get('reason','')) if r['status']!='ok' else ''} | "
                     f"{r.get('how','')} | {r['title_after'][:30]} | {r['replayed_count']}({r['replayed_miss']}) | {r['api_doc_overlap']} | {r['screenshot']} |")
    lines += ["", "## 每步接口明细", ""]
    for r in results:
        if r["recorded_api_doc"] or r["replayed_api_doc"]:
            lines.append(f"**步骤 {r['step']}（{r['type']}）**")
            lines.append(f"- 录制: {', '.join(r['recorded_api_doc'][:8]) or '—'}")
            lines.append(f"- 回放: {', '.join(r['replayed_api_doc'][:8]) or '—'}")
            lines.append("")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_session(path, out: Path | None = None, headless=True, hook=None, quiet_dir_name="replay_actions"):
    ensure_dirs()
    src = resolve_source(path)
    if src["kind"] != "session" or not src.get("actions"):
        raise SystemExit("replay-actions 需要 record 生成的 session（含 actions.json）")
    acts = json.loads(src["actions"].read_text(encoding="utf-8"))["actions"]
    reqs = []
    rq = src["dir"] / "requests.jsonl"
    if rq.exists():
        for line in rq.read_text(encoding="utf-8", errors="replace").split("\n"):
            if line.strip():
                try:
                    reqs.append(json.loads(line))
                except ValueError:
                    pass
    steps = prepare_steps(acts, reqs)
    skipped = len(frame_pages(acts, reqs))
    out = out or (src["dir"] / quiet_dir_name)
    log(f"{len(acts)} 个录制操作 → {len(steps)} 个回放步骤（跳过 {skipped} 个 iframe 内页面的事件）；输出 {out}")
    with report_output(out, analysis=False) as staging:
        with ReplayProxy(src["flows"], staging) as proxy:
            with replay_browser(proxy.port, staging / "geckodriver.log", headless=headless) as wd:
                results = ActionRunner(wd, proxy, staging).run(steps, hook=hook)
        write_json(staging / "steps.json", {"session": str(src["dir"]), "steps": results})
        write_report(staging, src, steps, results)
    return src, results, out


def cmd_replay_actions(args) -> int:
    src, results, out = run_session(args.session, headless=not args.show)
    ok = sum(r["status"] == "ok" for r in results)
    log(f"完成：{ok}/{len(results)} 步成功 → {out / 'report.md'}")
    return 0 if ok else 1
