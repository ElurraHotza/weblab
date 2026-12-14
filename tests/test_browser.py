"""Optional integration checks. Only local fixture files are opened."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from weblab.browser import Firefox, write_profile
from weblab.coverage import element_coverage, report_coverage
from weblab.dissect import FRAME_POSITION, StateCollector, render_html


@unittest.skipUnless(os.getenv("WEBLAB_BROWSER_TESTS") == "1", "requires Firefox and geckodriver")
class BrowserTests(unittest.TestCase):
    def test_frame_scaling_and_report_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            page = root / "page.html"
            page.write_text("""<!doctype html><title>Sample</title>
                <style>
                iframe { position:absolute; left:50px; top:40px; border:2px solid;
                  transform:scale(1.5); transform-origin:0 0; width:240px; height:96px }
                #icon { display:inline-block; width:10px; height:10px;
                  background:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg'/%3E") }
                </style>
                <input type="checkbox" id="enable"><span id="icon"></span>
                <input id="search" placeholder="Search">
                <svg width="12" height="12"><defs><rect id="unused" width="10" height="10"/></defs></svg>
                <iframe srcdoc="<div id='tile' style='position:absolute;left:20px;top:12px;
                  background:blue;width:16px;height:12px'></div>
                  <p id='caption' style='margin:0;position:absolute;top:40px;left:20px'>Frame label</p>">
                </iframe>""", encoding="utf-8")
            collector = StateCollector(root, SimpleNamespace(apis=[]), "")
            with Firefox(write_profile(root / "profile"), root / "firefox.log", accept_insecure=False) as wd:
                wd.get(page.as_uri())
                initial = wd.js(FRAME_POSITION)
                wd.js("document.querySelector('#enable').checked = true")
                self.assertNotEqual(initial, wd.js(FRAME_POSITION))
                data, area, aligned = collector.capture_frame(wd, root / "state_1.png", [])
                self.assertTrue(aligned)
                nodes = {n["id"]: n for n in data["elements"] if n["id"]}
                self.assertTrue(nodes["enable"]["checked"])
                self.assertIsNone(nodes["unused"]["rect"])
                self.assertEqual(nodes["icon"]["kind"], "图标")
                self.assertEqual(nodes["search"]["text_fragments"][0]["measurement"], "control")
                self.assertEqual(nodes["tile"]["rect"], [83, 61, 24, 18])
                line = nodes["caption"]["text_fragments"][0]
                self.assertEqual(line["measurement"], "range")
                self.assertEqual(line["rect"][0], 83)

                data.update(n=1, document_index=7, label="Test", screenshot="state_1.png",
                            screenshot_rect=area, screenshot_aligned=aligned, blocks=[])
                data["coverage"] = element_coverage(data)
                docs = [{"flow_index": 7, "url": page.as_uri()}]
                result = {"states": [data], "apis": [], "coverage": report_coverage(root, docs, [data], [], {})}
                report = root / "report.html"
                report.write_text(render_html(result), encoding="utf-8")
                wd.get(report.as_uri())
                wd.js("document.querySelector('#coverage-mode').click()")
                self.assertIn("文档版本", wd.js("return document.querySelector('#coverage').innerText"))
                wd.js("document.querySelector('#coverage .state-links button').click()")
                self.assertTrue(wd.url().endswith("#state-1"))
                selected = wd.js("""
                    const [x,y,w,h] = arguments[0];
                    const image = document.querySelector('#shot img');
                    const rect = image.getBoundingClientRect();
                    image.dispatchEvent(new MouseEvent('click', {
                        bubbles:true, clientX:rect.x + (x+w/2)*rect.width/arguments[1],
                        clientY:rect.y + (y+h/2)*rect.height/arguments[2]
                    }));
                    return document.querySelector('#selected-text')?.textContent;
                """, [line["rect"], area["w"], area["h"]])
                self.assertEqual(selected, "Frame label")


if __name__ == "__main__":
    unittest.main()
