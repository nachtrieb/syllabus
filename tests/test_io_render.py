import os
import re
import tempfile
import unittest

from syllabus import config, pack, render
from syllabus.safeio import safe_write
from syllabus.__main__ import build
from tests.helpers import make_config


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


class TestSafeWrite(unittest.TestCase):
    def test_backup_then_replace(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "f.csv")
        self.assertIsNone(safe_write(p, "one\n"))
        bak = safe_write(p, "two\n")
        self.assertTrue(os.path.exists(bak))
        self.assertEqual(read(bak), "one\n")
        self.assertEqual(read(p), "two\n")
        self.assertEqual([f for f in os.listdir(d) if f.endswith(".tmp")], [])


class TestRender(unittest.TestCase):
    def test_self_contained_html(self):
        d = make_config()
        out = os.path.join(tempfile.mkdtemp(), "s.html")
        cfg, schedules = build(d, out)
        text = read(out)
        self.assertTrue(text.startswith("<!DOCTYPE html>"))
        self.assertNotRegex(text, r'(src|href)="(https?:)?//')  # nothing external
        for s in schedules:
            self.assertIn(f'id="mode-{s.mode}"', text)
        self.assertEqual(text.count('class="blk'), sum(len(s.pieces) for s in schedules))
        self.assertNotIn("Badness", text)  # badness and sequence live in the curses Results screen
        self.assertNotIn("cumulative", text)
        self.assertIn('id="sat"', text)
        self.assertIn('id="hue"', text)
        self.assertIn('id="pal"', text)
        self.assertIn('id="bri"', text)
        self.assertIn("var PALETTES=", text)
        self.assertIn("--c0:#0072B2", text)  # fixture palette = Okabe-Ito
        self.assertNotIn("mono", text)  # black and white = saturation 0

    def test_style_block_pastes_as_json(self):
        import json
        st = {"saturation": 0.39, "hue": 0, "brightness": 1.15, "palette": ["#FBB4AE", "#B3CDE3"]}
        self.assertEqual(json.loads("{" + render.style_block(st) + "}"), {"style": st})

    def test_development_off_hides_controls(self):
        d = make_config(day_overrides={"development": False})
        cfg = config.load(d)
        text = render.render(cfg, pack.all_schedules(cfg))
        for gone in ('id="sat"', 'id="hue"', 'id="bri"', 'id="pal"', 'id="copy"', 'id="stylejson"', "PALETTES"):
            self.assertNotIn(gone, text)
        self.assertNotIn('id="modes"', text)  # no mode picker either
        self.assertEqual(text.count("<section"), 1)  # one schedule: flexible
        self.assertIn('id="mode-flexible"', text)
        self.assertNotIn('class="summary"', text)
        self.assertNotIn('class="sub"', text)  # no "8 topics, ... grid step" line
        self.assertIn("--c0:", text)  # colours still applied from day.json

    def test_escaping(self):
        d = make_config(topics=[("X", "<b>bold</b> & co", "1", "A")])
        cfg = config.load(d)
        text = render.render(cfg, pack.all_schedules(cfg))
        self.assertNotIn("<b>bold</b>", text)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt; &amp; co", text)


if __name__ == "__main__":
    unittest.main()
