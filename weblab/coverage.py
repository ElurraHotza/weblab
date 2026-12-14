"""Counts derived from recorded documents, layout boxes and actual replay requests."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit


def element_coverage(state: dict) -> dict:
    area = state["screenshot_rect"]
    left, top = area["x"], area["y"]
    right, bottom = left + area["w"], top + area["h"]

    def in_image(rect):
        if not rect or not state["screenshot_aligned"]:
            return False
        x, y, w, h = rect
        return x < right and x + w > left and y < bottom and y + h > top

    positioned = selectable = text = decorations = frames = 0
    for node in state["elements"]:
        boxes = node.get("fragments") or ([node["rect"]] if node.get("rect") else [])
        if boxes:
            positioned += 1
            if any(in_image(box) for box in boxes):
                selectable += 1
        text += sum(in_image(item["rect"]) for item in node.get("text_fragments", []))
        decorations += sum(in_image(item["rect"]) for item in node.get("decorations", []))
        if node.get("frame_unavailable") and in_image(node.get("rect")):
            frames += 1
    return {"positioned": positioned, "selectable": selectable, "text": text,
            "decorations": decorations, "unavailable_frames": frames}


def request_coverage(out: Path) -> dict:
    counts = Counter()
    misses = Counter()
    for phase in ("_replay", "_pages_replay"):
        path = out / phase / "replay_requests.jsonl"
        if not path.is_file():
            continue
        with path.open(encoding="utf-8") as log:
            for line in log:
                try:
                    request = json.loads(line)
                except ValueError:
                    continue
                if request.get("result") == "hit":
                    counts["hit"] += 1
                    if request.get("match") == "cache_params":
                        counts["relaxed"] += 1
                elif request.get("result") == "miss":
                    counts["miss"] += 1
                    url = urlsplit(request["url"])
                    misses[(request["method"], url.netloc + url.path)] += 1
    return {
        "hit": counts["hit"], "miss": counts["miss"], "relaxed": counts["relaxed"],
        "missing": [{"method": method, "path": path, "count": count}
                    for (method, path), count in misses.most_common()],
    }


def report_coverage(out: Path, docs: list[dict], states: list[dict], steps: list[dict],
                    omissions: dict[int, str]) -> dict:
    documents = []
    for doc in docs:
        index = doc["flow_index"]
        numbers = [s["n"] for s in states if s.get("document_index") == index]
        documents.append({
            "flow_index": index, "url": doc["url"], "states": numbers,
            "reason": "" if numbers else omissions.get(index, "回放未匹配到这个文档版本"),
        })
    actions = []
    for step in steps:
        direct = step.get("how", "").startswith("goto_recorded")
        actions.append({
            "step": step["step"], "type": step["type"], "status": step["status"],
            "direct": direct, "miss": step["replayed_miss"],
            "reason": step.get("reason", ""), "capture_error": step.get("capture_error", False),
            "states": [s["n"] for s in states if s.get("step") == step["step"]],
        })
    return {
        "documents": documents, "aligned": sum(s["screenshot_aligned"] for s in states),
        "requests": request_coverage(out), "steps": actions,
        "failed": sum(a["status"] == "fail" for a in actions),
        "skipped": sum(a["status"] == "skipped" for a in actions),
        "direct": sum(a["direct"] for a in actions),
    }


def coverage_markdown(coverage: dict, state_count: int) -> list[str]:
    docs = coverage["documents"]
    captured = sum(bool(doc["states"]) for doc in docs)
    requests = coverage["requests"]
    lines = [
        "## 解析覆盖", "",
        f"- 站内文档版本 {captured}/{len(docs)}，截图对齐 {coverage['aligned']}/{state_count}。",
        f"- 回放代理命中 {requests['hit']} 次，其中 {requests['relaxed']} 次忽略缓存参数。未命中 {requests['miss']} 次。",
    ]
    for doc in docs:
        if not doc["states"]:
            lines.append(f"- 文档 #{doc['flow_index'] + 1} `{doc['url']}`，{doc['reason']}。")
    if coverage["steps"]:
        lines.append(f"- 操作 {len(coverage['steps'])} 步，失败 {coverage['failed']} 步，跳过 {coverage['skipped']} 步，"
                     f"直接打开录制页 {coverage['direct']} 步。")
        for step in coverage["steps"]:
            notes = []
            if step["status"] != "ok":
                notes.append("失败" if step["status"] == "fail" else "跳过")
            if step["direct"]:
                notes.append("直接打开录制页")
            if step["capture_error"]:
                notes.append("状态采集失败")
            if step["miss"]:
                notes.append(f"{step['miss']} 次请求未命中")
            if notes:
                lines.append(f"  - 第 {step['step']} 步 {step['type']}，{'，'.join(notes)}。")
    if requests["missing"]:
        lines += ["", "### 未命中的请求", ""]
        for item in requests["missing"]:
            lines.append(f"- `{item['method']} {item['path']}` × {item['count']}")
    return lines + [""]
