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

    def test_table_roundtrip(self):
        d = make_config()
        cols, rows = tui.read_table(os.path.join(d, "topics.csv"), tui.TABLES["topics.csv"])
        self.assertEqual(cols, ["id", "name", "hours", "instructor"])
        with open(os.path.join(d, "topics.csv"), encoding="utf-8") as f:
            self.assertEqual(tui.table_text(cols, rows), f.read())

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
