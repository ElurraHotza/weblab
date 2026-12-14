import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from weblab.coverage import coverage_markdown, element_coverage, report_coverage
from weblab.dissect import query_summary, related_apis, trigger_api_list


class CoverageTests(unittest.TestCase):
    def test_visible_counts_use_fragments_and_require_alignment(self):
        state = {
            "screenshot_rect": {"x": 10, "y": 60, "w": 90, "h": 30},
            "screenshot_aligned": True,
            "elements": [
                {"rect": None},
                {"rect": [0, 30, 120, 80], "fragments": [[0, 30, 120, 20], [0, 90, 120, 20]]},
                {"rect": [0, 50, 50, 30], "text_fragments": [
                    {"rect": [0, 50, 20, 10]}, {"rect": [0, 60, 20, 10]}],
                 "decorations": [{"rect": [99, 89, 4, 6]}]},
                {"rect": [30, 60, 50, 50], "frame_unavailable": True},
            ],
        }
        self.assertEqual(element_coverage(state), {
            "positioned": 3, "selectable": 2, "text": 1, "decorations": 1, "unavailable_frames": 1,
        })
        state["screenshot_aligned"] = False
        self.assertEqual(element_coverage(state), {
            "positioned": 3, "selectable": 0, "text": 0, "decorations": 0, "unavailable_frames": 0,
        })

    def test_versions_steps_and_network_are_counted_independently(self):
        docs = [{"url": "https://example.test/account", "flow_index": i} for i in (1, 3)]
        states = [{"n": 1, "document_index": 1, "step": 1, "screenshot_aligned": True},
                  {"n": 2, "document_index": 1, "step": 2, "screenshot_aligned": False}]
        steps = [dict(step=i, type="click", replayed_miss=0, status=status)
                 for i, status in enumerate(["ok", "ok", "fail", "skipped", "ok"], start=1)]
        steps[0]["how"] = "goto_recorded(click)"
        steps[4]["capture_error"] = True
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            for phase in ("_replay", "_pages_replay"):
                (out / phase).mkdir()
                lines = [json.dumps(r) for r in [
                    {"result": "hit", "match": "cache_params" if phase == "_replay" else "exact"},
                    {"result": "miss", "url": "https://example.test/data?token=private", "method": "GET"},
                    {"result": "stubbed_noise"},
                ]]
                (out / phase / "replay_requests.jsonl").write_text("\n".join(lines), encoding="utf-8")
            result = report_coverage(out, docs, states, steps, {3: "已达到补解析页数上限"})
        self.assertEqual(result["documents"][0]["states"], [1, 2])
        self.assertEqual(result["documents"][1]["states"], [])
        self.assertEqual(result["steps"][1]["states"], [2])
        self.assertEqual([result[k] for k in ("aligned", "direct", "failed", "skipped")], [1, 1, 1, 1])
        self.assertEqual(result["requests"], {
            "hit": 2, "miss": 2, "relaxed": 1,
            "missing": [{"method": "GET", "path": "example.test/data", "count": 2}],
        })
        md = "\n".join(coverage_markdown(result, len(states)))
        for note in ("文档版本 1/2", "截图对齐 1/2", "状态采集失败", "已达到补解析页数上限"):
            self.assertIn(note, md)
        self.assertNotIn("private", md)


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.apis = [
            dict(id=i, flow_index=i + 3, method="GET", host="example.test", path="/search",
                 adlike=False, url="https://example.test/search?q=" + q)
            for i, q in enumerate(["alpha", "beta"])
        ]
        self.corpus = SimpleNamespace(apis=self.apis, api_callers=lambda _: [])

    def test_observed_search_wins_over_shared_titles(self):
        block = {"kind": "cards", "api_hits": {
            "0": {"hits": 4, "example": "Shared title"}, "1": {"hits": 2, "example": "Shared title"},
        }}
        recent = trigger_api_list(self.corpus, [{"flow_index": 4, "result": "hit"}])
        links = related_apis(block, {"action": True}, self.corpus, recent, {4: "cache_params"})
        self.assertEqual([link["id"] for link in links], [1])
        self.assertEqual(links[0]["basis"], "request_and_content")
        self.assertIn("忽略缓存参数", links[0]["evidence"][0])
        self.assertIn("Shared title", links[0]["evidence"][1])

    def test_content_and_timing_are_not_proof_of_an_action(self):
        block = {"kind": "search", "input_selector": "#term",
                 "api_hits": {"0": {"hits": 2, "example": "Other result"}}}
        state = {"action": True, "action_selectors": ["#other"]}
        links = related_apis(block, state, self.corpus, [], {})
        self.assertEqual(links[0]["basis"], "content")
        self.assertFalse(links[0]["after_action"])
        recent = [self.apis[1]]
        self.assertEqual(related_apis(block, state, self.corpus, recent, {}), [])
        state["action_selectors"] = ["#term"]
        link, = related_apis(block, state, self.corpus, recent, {4: "exact"})
        self.assertEqual(link["basis"], "timing")
        self.assertEqual(link["hits"], 0)
        state["action"] = False
        self.assertEqual(related_apis(block, state, self.corpus, recent, {}), [])

    def test_query_display_preserves_blank_and_repeated_fields(self):
        self.assertEqual(query_summary("https://example.test/?q=one&q=two&lang=&token=private"),
                         {"q": ["one", "two"], "lang": "", "token": "[已隐去]"})


if __name__ == "__main__":
    unittest.main()
