import os
import tempfile
import unittest

from syllabus import tui
from tests.helpers import make_config


class TestTuiHelpers(unittest.TestCase):
    def test_flatten_set_convert_roundtrip(self):
        data = {"a": 1, "b": {"c": "x", "d": [1.5, True]}}
        flat = dict(tui.flatten(data))
        self.assertEqual(flat, {"a": 1, "b.c": "x", "b.d[0]": 1.5, "b.d[1]": True})
        tui.set_path(data, "b.d[0]", tui.convert("2.5", 1.5))
        tui.set_path(data, "b.c", tui.convert("y", "x"))
        self.assertEqual(data, {"a": 1, "b": {"c": "y", "d": [2.5, True]}})
        with self.assertRaises(ValueError):
            tui.convert("abc", 1)

    def test_picker_order_and_gap(self):
        labels = [l for l, _ in tui.ITEMS]
        self.assertEqual(labels[:2], ["Topics and sequence", "Build HTML"])
        self.assertEqual(tui.N_REAL, 5)
        build = labels.index("Build HTML")
        day = labels.index("Day settings")
        self.assertEqual(tui.step(build, +1), day)      # skips the blank rows
        self.assertEqual(tui.step(day, -1), build)
        self.assertEqual(tui.step(0, -1), 0)            # stays at the ends
        last = len(tui.ITEMS) - 1
        self.assertEqual(tui.step(last, +1), last)

    def test_table_roundtrip(self):
        d = make_config()
        cols, rows = tui.read_table(os.path.join(d, "topics.csv"), tui.TABLES["topics.csv"])
        self.assertEqual(cols, ["id", "name", "hours", "instructors"])  # fixture is the older format
        with open(os.path.join(d, "topics.csv"), encoding="utf-8") as f:
            self.assertEqual(tui.table_text(cols, rows), f.read())

    def test_topics_view_roundtrip(self):
        d = make_config()  # legacy fixture: no 'in' column, sequence.csv present
        cols, rows = tui.read_table(os.path.join(d, "topics.csv"), tui.TABLES["topics.csv"])
        with open(os.path.join(d, "sequence.csv"), "w") as f:
            f.write("topic_id\nT2\nT1\n")  # T2 first; T3..T8 not in the class
        vcols, kinds, vrows = tui.topics_to_view(cols, rows, ["A", "B"], tui.read_sequence_ids(d))
        self.assertEqual(vcols, ["id", "name", "A", "B", "hours", "in"])
        self.assertEqual(kinds, ["text", "text", "mark", "mark", "num", "mark"])
        self.assertEqual([r.values[0] for r in vrows][:3], ["T2", "T1", "T3"])
        self.assertEqual([r.values[-1] for r in vrows][:3], ["x", "x", ""])
        self.assertEqual(vrows[1].values[2:4], ["x", "x"])  # Introduction: both
        _, _, cum = tui.topics_computed(vcols, vrows)
        self.assertEqual([c[0] for c in cum][:3], ["3:00", "4:00", ""])
        self.assertIn("2 in this class: 4:00 h", tui.topics_count_line(vcols, vrows, d))
        ocols, orows = tui.topics_from_view(vcols, vrows, ["A", "B"])
        self.assertEqual(ocols, ["id", "name", "hours", "instructors", "in"])
        self.assertEqual(orows[0].values, ["T2", "Foundations", "3.0", "A", "x"])
        self.assertEqual(orows[2].values, ["T3", "Methods", "2.0", "B", ""])
        # written file loads with the same sequence
        from syllabus import config
        with open(os.path.join(d, "topics.csv"), "w") as f:
            f.write(tui.table_text(ocols, orows))
        os.remove(os.path.join(d, "sequence.csv"))
        self.assertEqual(config.load(d).sequence, ["T2", "T1"])

    def test_add_instructor(self):
        data = {"instructors": {"A": {"name": "a", "color": "#0072B2"}, "B": {"name": "b", "color": "#E69F00"},
                                "both": {"name": "Both", "color": "#123456"}}}
        key = tui.add_instructor(data)
        self.assertEqual(key, "C")
        self.assertNotIn("both", data["instructors"])
        self.assertEqual(data["instructors"]["C"], {"name": "Instructor C"})
        with self.assertRaises(ValueError):
            tui.add_instructor(data, "A")

    def test_heading_wrap_and_layout(self):
        self.assertEqual(tui.wrap_heading("Jane Smith", 5), ["Jane", "Smith"])
        self.assertEqual(tui.wrap_heading("Bartholomew", 4), ["Bart", "holo", "mew"])
        self.assertEqual(tui.wrap_heading("JS", 8), ["JS"])
        heads = ["id", "name", "hours", "Jane Smith", "Henry Roberts", "RN"]
        kinds = ["text", "text", "text", "mark", "mark", "mark"]
        widths, lines = tui.column_layout(heads, [6, 16, 7, 0, 0, 0], kinds, 200)
        self.assertEqual(lines[3], ["Jane Smith"])  # room: one line
        widths, lines = tui.column_layout(heads, [6, 16, 7, 0, 0, 0], kinds, 45)
        self.assertLessEqual(sum(widths), 45)
        self.assertGreater(len(lines[4]), 1)  # narrow: wraps
        self.assertTrue(all(len(x) <= widths[i] - 1 for i, hl in enumerate(lines) for x in hl))

    def test_add_day(self):
        data = {"days": 2, "day_labels": ["Wed Jan 6", "Thu Jan 7"]}
        self.assertEqual(tui.add_day(data), 2)
        self.assertEqual(data, {"day_labels": ["Wed Jan 6", "Thu Jan 7", "Day 3"]})
        self.assertEqual(tui.add_day(data, after=0), 1)
        self.assertEqual(data["day_labels"][1], "Day 4")

    def test_parse_style_block(self):
        text = '"style": {\n  "saturation": 0.39,\n  "hue": 0,\n  "brightness": 1.15,\n  "palette": ["#FBB4AE", "#B3CDE3"]\n}'
        self.assertEqual(tui.parse_style_block(text),
                         {"saturation": 0.39, "hue": 0, "brightness": 1.15, "palette": ["#FBB4AE", "#B3CDE3"]})
        self.assertEqual(tui.parse_style_block('{"hue": 30}'), {"hue": 30})
        for bad in ('"style": {"hue": "x"}', '"style": {"palette": ["red"]}', '"style": {"oops": 1}', '"style": {'):
            with self.assertRaises(ValueError):
                tui.parse_style_block(bad)

    def test_wrap_status(self):
        text = "a move | Enter next line | e edit | n new | x delete | Ctrl-T save | Ctrl-X quit"
        lines = tui.wrap_status(text, 30)
        self.assertTrue(all(len(line) + 2 <= 30 for line in lines))
        self.assertEqual(" | ".join(lines), text)

    def test_read_key_without_get_wch(self):
        """Some macOS Pythons have curses without get_wch: R.'s crash on 2026-12-02."""
        class Win:
            def __init__(self, keys):
                self.keys = list(keys)

            def getch(self):
                return self.keys.pop(0)
        self.assertEqual(tui.read_key(Win([ord("a")])), "a")
        self.assertEqual(tui.read_key(Win(list("é".encode())) ), "é")
        self.assertEqual(tui.read_key(Win([260])), 260)

    def test_missing_timetable_is_empty(self):
        cols, rows = tui.read_table(os.path.join(tempfile.mkdtemp(), "timetable.csv"), tui.TABLES["timetable.csv"])
        self.assertEqual((cols, rows), (["day", "start", "end", "what"], []))

    def test_iexten_cleared(self):
        """The flag, not the key: Linux does not show the macOS Ctrl-V/Ctrl-O bug."""
        import pty
        import termios
        master, slave = pty.openpty()
        saved = os.dup(0)
        try:
            os.dup2(slave, 0)
            a = termios.tcgetattr(0)
            a[3] |= termios.IEXTEN
            termios.tcsetattr(0, termios.TCSANOW, a)
            tui.clear_iexten()
            self.assertFalse(termios.tcgetattr(0)[3] & termios.IEXTEN)
        finally:
            os.dup2(saved, 0)
            os.close(saved)
            os.close(master)
            os.close(slave)


if __name__ == "__main__":
    unittest.main()
