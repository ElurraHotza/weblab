import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mitmproxy import connection, http, io

from weblab.actions import ActionRunner, _key, prepare_steps
from weblab.addons.replay_index import ReplayIndex
from weblab.dissect import Corpus, StateCollector, trigger_api_list
from weblab.flowsutil import read_flows, resolve_source
from weblab.report_output import ReportError, report_output


def response(path, content, *, method="GET", payload=b"", dest="document"):
    client = connection.Client(peername=("127.0.0.1", 50000), sockname=("127.0.0.1", 8081))
    server = connection.Server(address=("example.test", 443))
    flow = http.HTTPFlow(client, server)
    flow.request = http.Request.make(method, "https://example.test" + path, payload,
                                     {"Sec-Fetch-Dest": dest})
    mime = "text/html" if dest == "document" else "application/json"
    flow.response = http.Response.make(200, content, {"Content-Type": mime})
    return flow


class ReplayTests(unittest.TestCase):
    def test_existing_session_rebuilds_and_replays_both_documents(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = Path(tmp)
            (session / "meta.json").write_text('{"site":"example.test"}')
            signed_out = response("/account", b"<p>Log in to your account</p>")
            signed_in = response("/account", b"<p>Welcome</p>")
            signed_out.request.timestamp_start = 1
            signed_in.request.timestamp_start = 2
            with (session / "traffic.flows").open("wb") as output:
                writer = io.FlowWriter(output)
                writer.add(signed_in)
                writer.add(signed_out)
            archive = session / "archive"
            archive.mkdir()
            (archive / "site.flows").touch()
            (archive / "meta.json").write_text('{"dedupe_get":true}')
            src = resolve_source(session)
            flows = list(read_flows(src["flows"]))
            self.assertEqual(len(flows), 2)
            corpus = Corpus(src["flows"], src["site"])
            url = signed_in.request.pretty_url
            self.assertIsNone(corpus.doc_for(url))
            self.assertIn("Welcome", corpus.doc_for(url, 1)["text"])
            index = ReplayIndex(flows)
            self.assertEqual([index.take(signed_in.request)[0] for _ in range(3)], [0, 1, 1])
            pending = ReplayIndex(flows, documents=[1])
            self.assertEqual(pending.take(signed_in.request)[0], 1)

    def test_two_visits_to_same_document_are_not_a_duplicate_click(self):
        url = "https://example.test/account"
        timeline = [
            {"type": "nav", "ts": 0, "kind": "load", "url": url},
            {"type": "click", "ts": 1},
            {"type": "nav", "ts": 2, "kind": "load", "url": url},
            {"type": "click", "ts": 3},
            {"type": "nav", "ts": 4, "kind": "load", "url": url},
        ]
        wd = Mock()
        wd.url.return_value = url
        runner = ActionRunner(wd, Mock(), Path("."))
        for step in prepare_steps(timeline):
            runner.do(step)
        self.assertEqual(wd.get.call_count, 3)

    def test_request_parameters_and_repeated_values(self):
        urls = ["https://example.test/search?q=first", "https://example.test/search?q=second"]
        apis = [{"method": "GET", "id": i, "path": "/search", "url": url} for i, url in enumerate(urls)]
        corpus = SimpleNamespace(apis=apis)
        self.assertEqual(trigger_api_list(corpus, [apis[1]]), [apis[1]])
        self.assertNotEqual(_key(apis[0]), _key(apis[1]))
        self.assertEqual(trigger_api_list(corpus, [dict(apis[1], result="miss")]), [])
        corpus.apis.append(dict(apis[1], id=2))
        self.assertEqual(trigger_api_list(corpus, [apis[1]]), [])
        self.assertEqual(_key({"method": "GET", "url": urls[0] + "&page=2"}),
                         _key({"method": "GET", "url": "https://example.test/search?page=2&q=first"}))
        self.assertNotEqual(_key({"method": "GET", "url": urls[0] + "&q=second"}),
                            _key({"method": "GET", "url": urls[1] + "&q=first"}))

    def test_missing_fetch_headers_keep_navigation_and_json_associations(self):
        docs = [response("/login", body) for body in (b"Guest", b"Dashboard")]
        data = response("/items", b'{"title": "First project"}', dest="empty")
        for flow in [*docs, data]:
            del flow.request.headers["Sec-Fetch-Dest"]
        for flow in docs:
            flow.request.headers["Accept"] = "text/html,application/xhtml+xml,*/*"
        self.assertEqual(ReplayIndex(docs, documents=[1]).take(docs[0].request)[0], 1)
        with patch("weblab.dissect.read_flows", return_value=[*docs, data]):
            corpus = Corpus(Path("example.flows"), "example.test")
        self.assertEqual(list(corpus.docs), [0, 1])
        self.assertEqual(corpus.apis[0]["tokens"], ["First project"])
        self.assertEqual(corpus.apis[0]["flow_index"], 2)

    @patch("weblab.actions.time.sleep")
    def test_unmatched_navigation_is_a_failed_step_not_a_blank_state(self, _sleep):
        with tempfile.TemporaryDirectory() as tmp:
            wd, proxy = Mock(), Mock()
            wd.url.return_value = "https://example.test/missing"
            wd.title.return_value = ""
            wd.handles.return_value = ["tab"]
            wd.js.return_value = ["blank"]
            proxy.requests_since.side_effect = [
                [{"method": "GET", "url": wd.url(), "dest": "document", "result": "miss"}], [],
            ]
            runner = ActionRunner(wd, proxy, Path(tmp))
            runner.settle = Mock()
            collector = StateCollector(Path(tmp), SimpleNamespace(apis=[]), "")
            collector.capture = Mock()
            entries = runner.run([{"type": "nav", "url": wd.url(), "rec": [{}]},
                                  {"type": "scroll", "rec": [{"y": 20}]}], hook=collector.hook)
            self.assertEqual(entries[0]["status"], "fail")
            self.assertEqual(entries[0]["replayed_miss"], 1)
            collector.capture.assert_not_called()

    def test_replay_request_body_and_cache_fallback(self):
        first = response("/find", b"one", method="POST", payload=b"page=1", dest="empty")
        second = response("/find", b"two", method="POST", payload=b"page=2", dest="empty")
        index = ReplayIndex([first, second])
        self.assertEqual(index.take(second.request)[0], 1)
        first = response("/data?q=abc&ts=1", b"abc")
        changed = response("/data?ts=2&q=abc", b"abc")
        self.assertEqual(ReplayIndex([first]).take(changed.request)[2], "cache_params")
        self.assertIsNone(ReplayIndex([first], strict=True).take(changed.request))
        self.assertIsNone(ReplayIndex([first]).take(response("/data?q=def&ts=1", b"").request))
        self.assertIsNone(ReplayIndex([first, changed]).take(response("/data?q=abc&ts=3", b"").request))


class ReportOutputTests(unittest.TestCase):
    def test_files_survive_errors_and_mixed_destinations(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report"
            with report_output(out, analysis=True) as staging:
                (staging / "dissect.json").write_text(json.dumps({"states": [{"n": 1}]}))
                (staging / "report.md").write_text("original")
            with self.assertRaises(RuntimeError):
                with report_output(out, analysis=True) as staging:
                    (staging / "report.md").write_text("partial")
                    raise RuntimeError("render interrupted")
            self.assertEqual((out / "report.md").read_text(), "original")
            (out / "notes.txt").write_text("keep me")
            with self.assertRaises(ReportError):
                with report_output(out, analysis=True):
                    self.fail("mixed directory was accepted")
            self.assertEqual((out / "notes.txt").read_text(), "keep me")
            self.assertEqual((out / "report.md").read_text(), "original")

    def test_unrelated_directory_or_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text("keep")
            with self.assertRaises(ReportError):
                with report_output(root, analysis=True):
                    self.fail("unrelated directory was accepted")
            self.assertEqual((root / "index.html").read_text(), "keep")
            target = root / "target"
            target.mkdir()
            link = root / "link"
            try:
                link.symlink_to(target, target_is_directory=True)
            except OSError:
                return
            with self.assertRaises(ReportError):
                with report_output(link, analysis=True):
                    self.fail("link was accepted")
