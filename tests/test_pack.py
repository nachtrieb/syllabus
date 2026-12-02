import itertools
import random
import unittest

from syllabus import config, pack
from syllabus.config import parse_hhmm as T
from tests.helpers import make_config


def invariants(tc, cfg, s):
    """Checks every packed schedule must pass."""
    for d in range(cfg.days):
        spans = [(b.start, b.end) for b in s.day_breaks[d]] + [(p.start, p.end) for p in s.pieces if p.day == d]
        spans.sort()
        for a, b in zip(spans, spans[1:]):
            tc.assertLessEqual(a[1], b[0], f"overlap on day {d}: {a} {b}")
        for a, b in spans:
            tc.assertGreaterEqual(a, cfg.day_start)
            tc.assertLessEqual(b, cfg.day_end)
        lunch = [b for b in s.day_breaks[d] if b.kind == "lunch"]
        for b in lunch:
            tc.assertGreaterEqual(b.minutes, min(cfg.flex["lunch_min_minutes"], [x for x in cfg.breaks if x.kind == "lunch"][0].minutes))
    placed = {}
    for p in s.pieces:
        tc.assertGreater(p.minutes, 0)
        tc.assertEqual(p.start % cfg.resolution, 0)
        placed[p.topic_id] = placed.get(p.topic_id, 0) + p.minutes
    over = dict()
    for tid, m in s.overflow:
        over[tid] = over.get(tid, 0) + m
    for tid in cfg.sequence:
        tc.assertEqual(placed.get(tid, 0) + over.get(tid, 0), cfg.topics[tid].minutes, tid)
    # pieces follow the sequence order
    order = [p.topic_id for p in sorted(s.pieces, key=lambda p: (p.day, p.start))]
    dedup = [t for i, t in enumerate(order) if i == 0 or order[i - 1] != t]
    tc.assertEqual(dedup, [t for t in cfg.sequence if t in placed])


class TestConfig(unittest.TestCase):
    def test_hours_exact(self):
        self.assertEqual(config.hours_to_minutes("0.1"), 6)
        self.assertEqual(config.hours_to_minutes("1.25"), 75)
        self.assertEqual(config.hours_to_minutes("3"), 180)
        with self.assertRaises(ValueError):
            config.hours_to_minutes("0.33")

    def test_resolution_enforced(self):
        d = make_config(topics=[("X", "Odd", "0.1", "A")])
        with self.assertRaises(config.ConfigError) as e:
            config.load(d)
        self.assertIn("multiple of resolution_min", str(e.exception))

    def test_resolution_6_minutes(self):
        d = make_config(topics=[("X", "Tenth", "0.1", "A"), ("Y", "Rest", "2.9", "B")],
                        day_overrides={"resolution_min": 6, "flex": {"short_break_shift_min": 12, "lunch_shift_min": 12,
                                                                     "lunch_resize_min": 12, "lunch_min_minutes": 60,
                                                                     "min_session_min": 30}})
        # 15-minute breaks are not multiples of 6
        with self.assertRaises(config.ConfigError):
            config.load(d)
        d = make_config(topics=[("X", "Tenth", "0.1", "A"), ("Y", "Rest", "2.9", "B")],
                        day_overrides={"resolution_min": 6,
                                       "breaks": [{"name": "Break", "start": "09:30", "minutes": 12},
                                                  {"name": "Lunch", "start": "11:12", "minutes": 90, "kind": "lunch"},
                                                  {"name": "Break", "start": "14:18", "minutes": 12}],
                                       "flex": {"short_break_shift_min": 12, "lunch_shift_min": 12,
                                                "lunch_resize_min": 12, "lunch_min_minutes": 60, "min_session_min": 30}})
        cfg = config.load(d)
        for s in pack.all_schedules(cfg):
            invariants(self, cfg, s)

    def test_bad_instructor_and_unknown_topic(self):
        d = make_config(topics=[("X", "A topic", "1", "Z")], sequence=["X", "NOPE"])
        with self.assertRaises(config.ConfigError) as e:
            config.load(d)
        msg = str(e.exception)
        self.assertIn("instructor(s) Z not in day.json", msg)
        self.assertIn("unknown topic 'NOPE'", msg)


class TestInstructors(unittest.TestCase):
    def test_parse(self):
        known = {"A": {}, "B": {}, "C": {}}
        self.assertEqual(config.parse_instructors("B;A", known), ("A", "B"))
        self.assertEqual(config.parse_instructors("both", known), ("A", "B", "C"))
        self.assertEqual(config.parse_instructors("A+C", known), ("A", "C"))

    def test_legacy_both_entry_and_column(self):
        d = make_config(day_overrides={"instructors": {"A": {"name": "a", "color": "#111111"},
                                                       "B": {"name": "b", "color": "#222222"},
                                                       "both": {"name": "Both", "color": "#333333"}}})
        with open(d + "/topics.csv", "w") as f:
            f.write("id,name,hours,instructor\nX,One,1,both\nY,Two,1,A\n")
        with open(d + "/sequence.csv", "w") as f:
            f.write("topic_id\nX\nY\n")
        import json
        with open(d + "/day.json") as f:
            day = json.load(f)
        day.pop("team_color", None)
        with open(d + "/day.json", "w") as f:
            json.dump(day, f)
        cfg = config.load(d)
        self.assertEqual(list(cfg.instructors), ["A", "B"])
        self.assertEqual(cfg.team_color, config.PALETTE[2])  # colours now come from the palette
        self.assertEqual(cfg.topics["X"].instructors, ("A", "B"))

    def test_three_instructors(self):
        d = make_config(topics=[("X", "One", "1", "A;C"), ("Y", "Two", "1", "A;B;C"), ("Z", "Three", "1", "C")],
                        day_overrides={"instructors": {"A": {"name": "a", "color": "#0072B2"},
                                                       "B": {"name": "b", "color": "#E69F00"},
                                                       "C": {"name": "c", "color": "#56B4E9"}}})
        cfg = config.load(d)
        from syllabus import render
        html = render.render(cfg, pack.all_schedules(cfg))
        self.assertIn("repeating-linear-gradient(135deg,var(--c0) 0px 14px,var(--c2)", html)  # A+C striped
        self.assertIn('class="blk  team"', html.replace("small", "").replace("tiny", ""))  # all three -> team colour


    def test_first_n_palette_colours(self):
        # Roster A, B, C; only B and C teach -> B gets colour 1, C colour 2, "Both" colour 3.
        d = make_config(topics=[("X", "One", "1", "B"), ("Y", "Two", "1", "C"), ("Z", "Three", "1", "B;C")],
                        day_overrides={"instructors": {"A": {"name": "a"}, "B": {"name": "b"}, "C": {"name": "c"}}})
        cfg = config.load(d)
        self.assertEqual([cfg.color_of("B"), cfg.color_of("C"), cfg.team_color], config.PALETTE[:3])
        d = make_config(day_overrides={"style": {"palette": ["#111111", "#222222", "#333333"]}})
        cfg = config.load(d)
        self.assertEqual([cfg.color_of("A"), cfg.color_of("B"), cfg.team_color], ["#111111", "#222222", "#333333"])

    def test_roster_three_teaching_two(self):
        # R.'s setup: three on the roster, A and C teach; A;C is "Both", B is not on the page.
        d = make_config(topics=[("X", "One", "1", "A;C"), ("Y", "Two", "1", "A"), ("Z", "Three", "1", "C")],
                        day_overrides={"instructors": {"A": {"name": "JS", "color": "#0072B2"},
                                                       "B": {"name": "HR", "color": "#E69F00"},
                                                       "C": {"name": "RN", "color": "#56B4E9"}}})
        cfg = config.load(d)
        self.assertEqual(cfg.teaching, ["A", "C"])
        from syllabus import render
        html = render.render(cfg, pack.all_schedules(cfg))
        self.assertNotIn("HR", html)
        self.assertIn("JS", html)
        self.assertIn("RN", html)
        self.assertIn("Both", html)
        self.assertNotIn("repeating-linear-gradient(135deg", html)  # A;C uses the team colour, not stripes
        self.assertIn(cfg.team_color, html)


    def test_in_column_sets_sequence(self):
        d = make_config(topics=[("X", "One", "1", "A"), ("Y", "Two", "1", "B"), ("Z", "Three", "1", "A")])
        with open(d + "/topics.csv", "w") as f:
            f.write("id,name,hours,instructors,in\nZ,Three,1,A,x\nX,One,1,A,\nY,Two,1,B,x\n")
        with open(d + "/sequence.csv", "w") as f:
            f.write("topic_id\nX\n")  # ignored once topics.csv has 'in'
        cfg = config.load(d)
        self.assertEqual(cfg.sequence, ["Z", "Y"])
        self.assertTrue(any("not in this class" in w for w in cfg.warnings))

    def test_days_from_labels(self):
        d = make_config(day_overrides={"days": 2, "day_labels": ["Mon", "Tue", "Wed"]})
        cfg = config.load(d)
        self.assertEqual(cfg.days, 3)
        self.assertEqual(len(pack.pack(cfg, True).day_breaks), 3)


class TestPack(unittest.TestCase):
    def test_sample_both_modes(self):
        cfg = config.load(make_config())
        for flexible in (False, True):
            s = pack.pack(cfg, flexible)
            invariants(self, cfg, s)
            self.assertEqual(s.overflow, [])

    def test_three_hour_topic_fills_sessions_1_and_2(self):
        # R.'s example: a 3 h topic starts in session 1, pauses for the break, finishes in session 2.
        cfg = config.load(make_config(topics=[("X", "Long", "3", "A"), ("Y", "Next", "1.5", "B")]))
        s = pack.pack(cfg, flexible=False)
        xs = [(p.start, p.end) for p in s.pieces if p.topic_id == "X"]
        self.assertEqual(xs, [(T("08:00"), T("09:30")), (T("09:45"), T("11:15"))])
        self.assertEqual(len(s.items), 1)
        self.assertIn("paused over a break", s.items[0].text)
        f = pack.pack(cfg, flexible=True)
        self.assertEqual(f.badness, s.badness)  # nothing to gain by moving breaks

    def test_flexible_delays_lunch_to_finish_topic(self):
        # Topic ends 15 min after nominal lunch start: strict splits it, flexible delays lunch.
        cfg = config.load(make_config(topics=[("X", "Morning", "3.25", "A"), ("Y", "Afternoon", "2", "B")]))
        s = pack.pack(cfg, flexible=False)
        f = pack.pack(cfg, flexible=True)
        self.assertTrue(any("short piece" in i.text for i in s.items))
        lunch = [b for b in f.day_breaks[0] if b.kind == "lunch"][0]
        self.assertEqual(lunch.start, T("11:30"))
        self.assertLess(f.badness, s.badness)
        self.assertEqual([p.end for p in f.pieces if p.topic_id == "X"][-1], T("11:30"))
        invariants(self, cfg, f)

    def test_zero_flex_equals_strict(self):
        d = make_config(day_overrides={"flex": {"short_break_shift_min": 0, "lunch_shift_min": 0, "lunch_resize_min": 0}})
        cfg = config.load(d)
        s, f = pack.pack(cfg, False), pack.pack(cfg, True)
        self.assertEqual(s.badness, f.badness)
        self.assertEqual([(p.day, p.start, p.end) for p in s.pieces], [(p.day, p.start, p.end) for p in f.pieces])

    def test_overflow(self):
        topics = [(f"T{i}", f"Topic {i}", "2", "A") for i in range(7)]  # 14 h > 12 h
        cfg = config.load(make_config(topics=topics))
        s = pack.pack(cfg, False)
        self.assertEqual(sum(m for _, m in s.overflow), 14 * 60 - 12 * 60)
        self.assertTrue(any(p[0] == "error" for p in s.problems))
        invariants(self, cfg, s)
        f = pack.pack(cfg, True)
        # trimming lunch by 15 min on each day buys 30 min
        self.assertEqual(sum(m for _, m in f.overflow), 14 * 60 - 12 * 60 - 30)
        invariants(self, cfg, f)

    def test_random_invariants_and_flexible_not_worse(self):
        rng = random.Random(20261202)
        for trial in range(60):
            n = rng.randint(1, 10)
            topics = [(f"T{i}", f"Topic {i}", f"{rng.randint(1, 12) * 0.25:g}", rng.choice(["A", "B", "both"])) for i in range(n)]
            cfg = config.load(make_config(topics=topics))
            s, f = pack.pack(cfg, False), pack.pack(cfg, True)
            invariants(self, cfg, s)
            invariants(self, cfg, f)
            if not s.overflow:
                self.assertFalse(f.overflow)
                self.assertLessEqual(f.badness, s.badness + 1e-9, topics)

    def test_dp_matches_brute_force(self):
        """Independent check of the optimiser: try every pair of day layouts directly."""
        rng = random.Random(7)
        for trial in range(8):
            n = rng.randint(3, 8)
            topics = [(f"T{i}", f"Topic {i}", f"{rng.randint(1, 10) * 0.25:g}", "A") for i in range(n)]
            cfg = config.load(make_config(topics=topics))
            f = pack.pack(cfg, True)
            lays = list(pack.layouts(cfg, True))
            stream = pack._Stream(cfg)
            best = None
            for l1, l2 in itertools.product(lays, repeat=2):
                p1, c1, _, _ = pack._fill_day(cfg, stream, 0, l1[0], 0, False)
                p2, c2, _, _ = pack._fill_day(cfg, stream, 1, l2[0], p1, True)
                key = (stream.total - min(p2, stream.total), round(l1[1] + l2[1] + c1 + c2, 6))
                best = key if best is None or key < best else best
            got = (sum(m for _, m in f.overflow), round(f.badness, 6))
            self.assertEqual(got, best, topics)


class TestTimetable(unittest.TestCase):
    def test_overlap_and_shortfall(self):
        d = make_config(topics=[("X", "Alpha", "2", "A"), ("Y", "Beta", "1", "B")],
                        timetable=[("1", "08:00", "09:30", "X"), ("1", "09:00", "10:00", "Y")])
        cfg = config.load(d)
        s = pack.check_timetable(cfg)
        texts = [t for sev, t in s.problems]
        self.assertTrue(any("overlaps" in t for t in texts))
        self.assertTrue(any("'Alpha': timetable gives 90 min, topic needs 120 min" in t for t in texts))

    def test_clean_timetable_with_own_breaks(self):
        d = make_config(topics=[("X", "Alpha", "3.5", "A")],
                        timetable=[("1", "08:00", "09:45", "X"), ("1", "09:45", "10:00", "BREAK"),
                                   ("1", "10:00", "11:45", "X"), ("1", "11:45", "13:00", "LUNCH")])
        cfg = config.load(d)
        s = pack.check_timetable(cfg)
        self.assertFalse([p for p in s.problems if p[0] in ("error", "warning")])
        self.assertEqual(s.badness, 1.0)  # one pause at a short break
        self.assertIsNotNone(pack.all_schedules(cfg)[0].mode == "timetable")


if __name__ == "__main__":
    unittest.main()
