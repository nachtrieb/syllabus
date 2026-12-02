import itertools
import random
import unittest

from syllabus import config, pack
from syllabus.config import parse_hhmm as T
from tests.helpers import make_config


def invariants(tc, cfg, s):
    """Checks every packed schedule must pass."""
    lo_ok = cfg.day_start - cfg.flex["max_early_start_min"]
    hi_ok = cfg.day_end + cfg.flex["max_late_end_min"]
    for d in range(cfg.days):
        spans = [(b.start, b.end) for b in s.day_breaks[d]] + [(p.start, p.end) for p in s.pieces if p.day == d]
        spans.sort()
        for a, b in zip(spans, spans[1:]):
            tc.assertLessEqual(a[1], b[0], f"overlap on day {d}: {a} {b}")
        a0, b0 = s.day_spans[d]
        tc.assertGreaterEqual(a0, lo_ok)
        tc.assertLessEqual(b0, hi_ok)
        for a, b in spans:
            tc.assertGreaterEqual(a, a0)
            tc.assertLessEqual(b, b0)
        for b, nom in zip(s.day_breaks[d], cfg.breaks):
            lim = cfg.flex[nom.kind]
            tc.assertLessEqual(abs(b.start - nom.start), lim["max_shift_min"])
            tc.assertGreaterEqual(b.minutes, nom.minutes - lim["max_cut_min"])
            tc.assertLessEqual(b.minutes, nom.minutes + lim["max_stretch_min"])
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
    # the itemised badness adds up
    tc.assertAlmostEqual(s.badness, sum(i.cost for i in s.items), places=6)


def brute_force(cfg):
    """Independent optimiser: enumerate every day layout (start, each break's start and
    length, end), fill it, cost it from scratch. Day 2 results are memoised by content
    position, which is exact because a day's cost depends only on where it starts."""
    stream = pack._Stream(cfg)
    w, nb = cfg.weights, len(cfg.breaks)
    res = cfg.resolution
    starts = [cfg.day_start - e for e in range(0, cfg.flex["max_early_start_min"] + 1, res)]
    ends = [cfg.day_end + e for e in range(0, cfg.flex["max_late_end_min"] + 1, res)]
    opts = [pack.break_options(cfg, b, True) for b in cfg.breaks]
    layouts = []
    for t0 in starts:
        for brs in itertools.product(*opts):
            for t1 in ends:
                edges = [t0] + [x for s_, d_ in brs for x in (s_, s_ + d_)] + [t1]
                wins = list(zip(edges[0::2], edges[1::2]))
                if all(b_ - a_ >= pack._min_gap(cfg, k) for k, (a_, b_) in enumerate(wins)):
                    layouts.append((t0, brs, t1, wins))

    def day_cost(day, pos, lay):
        t0, brs, t1, wins = lay
        c = w["early_start_per_5min"] * (cfg.day_start - t0) / 5 + w["late_end_per_5min"] * (t1 - cfg.day_end) / 5
        for k, (a_, b_) in enumerate(wins):
            pos, _, _, fc = pack._fill(cfg, stream, day, a_, b_, pos)
            c += fc
            mid = pos < stream.total and pos not in stream.boundaries
            if k < nb:
                nom = cfg.breaks[k]
                c += config.break_cost(w[nom.kind], brs[k][0], nom.start, brs[k][1], nom.minutes)
                if mid:
                    c += w["pause_lunch" if nom.kind == "lunch" else "pause_short_break"]
            elif mid and day < cfg.days - 1:
                c += w["pause_overnight"]
        return pos, c

    memo = {}

    def best_from(day, pos):
        if day == cfg.days:
            return (stream.total - pos, 0.0)
        if (day, pos) not in memo:
            cands = []
            for lay in layouts:
                p2, c = day_cost(day, pos, lay)
                o, c2 = best_from(day + 1, p2)
                cands.append((o, round(c + c2, 6)))
            memo[(day, pos)] = min(cands)
        return memo[(day, pos)]

    return best_from(0, 0)


class TestConfig(unittest.TestCase):
    def test_hours_exact(self):
        self.assertEqual(config.hours_to_minutes("0.1"), 6)
        self.assertEqual(config.hours_to_minutes("1.25"), 75)
        self.assertEqual(config.hours_to_minutes("3"), 180)
        with self.assertRaises(ValueError):
            config.hours_to_minutes("0.33")

    def test_hmm_durations(self):
        self.assertEqual(config.hours_to_minutes("1:05"), 65)
        self.assertEqual(config.hours_to_minutes("0:45"), 45)
        self.assertEqual(config.hours_to_minutes(" 12:00 "), 720)
        for bad in ("1:5", "1:60", "1:05:00", ":30"):
            with self.assertRaises(ValueError):
                config.hours_to_minutes(bad)
        self.assertEqual([config.fmt_dur(m) for m in (65, 45, 720, 0)], ["1:05", "0:45", "12:00", "0:00"])
        d = make_config(topics=[("X", "Odd", "1:05", "A"), ("Y", "Even", "1.25", "B")], day_overrides={"resolution_min": 5})
        cfg = config.load(d)
        self.assertEqual([cfg.topics["X"].minutes, cfg.topics["Y"].minutes], [65, 75])

    def test_resolution_enforced(self):
        d = make_config(topics=[("X", "Odd", "0.1", "A")])
        with self.assertRaises(config.ConfigError) as e:
            config.load(d)
        self.assertIn("multiple of resolution_min", str(e.exception))

    def test_resolution_6_minutes(self):
        d = make_config(topics=[("X", "Tenth", "0.1", "A"), ("Y", "Rest", "2.9", "B")],
                        day_overrides={"resolution_min": 6})
        # 15-minute breaks are not multiples of 6
        with self.assertRaises(config.ConfigError):
            config.load(d)
        d = make_config(topics=[("X", "Tenth", "0.1", "A"), ("Y", "Rest", "2.9", "B")],
                        day_overrides={"resolution_min": 6,
                                       "breaks": [{"name": "Break", "start": "09:30", "minutes": 12},
                                                  {"name": "Lunch", "start": "11:12", "minutes": 90, "kind": "lunch"},
                                                  {"name": "Break", "start": "14:18", "minutes": 12}],
                                       "flex": {"max_early_start_min": 12, "max_late_end_min": 12,
                                                "short": {"max_shift_min": 12, "max_cut_min": 6, "max_stretch_min": 6},
                                                "lunch": {"max_shift_min": 12, "max_cut_min": 30, "max_stretch_min": 12}}})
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
        zero = {"max_shift_min": 0, "max_cut_min": 0, "max_stretch_min": 0}
        d = make_config(day_overrides={"flex": {"short": zero, "lunch": zero}})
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
        """Independent check of the graph and the DP: enumerate every layout of every day."""
        rng = random.Random(7)
        flex = {"max_early_start_min": 30, "max_late_end_min": 15,
                "short": {"max_shift_min": 15, "max_cut_min": 15, "max_stretch_min": 15}}
        for trial in range(6):
            n = rng.randint(3, 9)
            topics = [(f"T{i}", f"Topic {i}", f"{rng.randint(1, 12) * 0.25:g}", "A") for i in range(n)]
            cfg = config.load(make_config(topics=topics, day_overrides={"flex": flex}))
            f = pack.pack(cfg, True)
            invariants(self, cfg, f)
            got = (sum(m for _, m in f.overflow), round(f.badness, 6))
            self.assertEqual(got, brute_force(cfg), topics)

    def test_late_end_beats_overflow_and_early_start_is_last_resort(self):
        # 12 h of content + 15 min: late end (1 per 5 min) is cheaper than an early start (10 per 5 min)
        zero = {"max_shift_min": 0, "max_cut_min": 0, "max_stretch_min": 0}
        topics = [(f"T{i}", f"Topic {i}", "1.5", "A") for i in range(8)] + [("Z", "Extra", "0.25", "A")]
        over = {"flex": {"max_early_start_min": 30, "max_late_end_min": 15, "short": zero, "lunch": zero}}
        cfg = config.load(make_config(topics=topics, day_overrides=over))
        f = pack.pack(cfg, True)
        invariants(self, cfg, f)
        self.assertEqual(f.overflow, [])
        self.assertEqual(f.day_spans[1], (T("08:00"), T("16:15")))
        self.assertTrue(any("late end" in i.text for i in f.items))
        self.assertFalse(any("early start" in i.text for i in f.items))
        # 45 min extra: 15 late is not enough, so the day starts 30 min early as well
        topics[-1] = ("Z", "Extra", "0.75", "A")
        cfg = config.load(make_config(topics=topics, day_overrides=over))
        f = pack.pack(cfg, True)
        invariants(self, cfg, f)
        self.assertEqual(f.overflow, [])
        self.assertTrue(any("early start" in i.text for i in f.items))
        # strict modes never move the day
        s = pack.pack(cfg, False)
        self.assertEqual(sum(m for _, m in s.overflow), 45)
        self.assertEqual(s.day_spans, [(T("08:00"), T("16:00"))] * 2)

    def test_break_cut_is_steep_stretch_is_mild(self):
        w = {"shift_per_5min": 0.25, "cut_per_5min": 5.0, "stretch_per_5min": 0.5}
        self.assertEqual(config.break_cost(w, 100, 100, 15, 15), 0)
        self.assertEqual(config.break_cost(w, 110, 100, 15, 15), 0.5)
        self.assertEqual(config.break_cost(w, 90, 100, 10, 15), 0.5 + 5.0)
        self.assertEqual(config.break_cost(w, 100, 100, 20, 15), 0.5)


class TestSolvers(unittest.TestCase):
    def test_cvxpy_matches_dp(self):
        if not pack.cvxpy_available():
            self.skipTest("cvxpy not installed")
        rng = random.Random(11)
        for trial in range(5):
            n = rng.randint(3, 10)
            topics = [(f"T{i}", f"Topic {i}", f"{rng.randint(1, 12) * 0.25:g}", rng.choice("AB")) for i in range(n)]
            cfg = config.load(make_config(topics=topics, day_overrides={"flex": {"max_early_start_min": 15, "max_late_end_min": 15}}))
            for flexible in (False, True):
                a, b = pack.pack(cfg, flexible, "dp"), pack.pack(cfg, flexible, "cvxpy")
                self.assertAlmostEqual(a.badness, b.badness, places=6)
                self.assertEqual(a.overflow and sum(m for _, m in a.overflow), b.overflow and sum(m for _, m in b.overflow))
                self.assertIn("largest fractional part", b.solver_note)

    def test_cvxpy_missing_falls_back(self):
        if pack.cvxpy_available():
            self.skipTest("cvxpy installed")
        s = pack.pack(config.load(make_config()), True, "cvxpy")
        self.assertEqual(s.solver, "dp")
        self.assertIn("not installed", s.solver_note)


class TestMigration(unittest.TestCase):
    def test_old_keys_translate(self):
        import os
        import shutil
        from tests.helpers import SAMPLE
        d = make_config()
        shutil.copy(os.path.join(SAMPLE, "day_old_keys.json"), os.path.join(d, "day.json"))
        old = config.load(d)
        new = config.load(make_config())
        self.assertTrue(any("old keys translated" in x for x in old.warnings))
        for kind in ("short", "lunch"):
            self.assertEqual(old.flex[kind], new.flex[kind])
            for k, v in new.weights[kind].items():
                self.assertAlmostEqual(old.weights[kind][k], v)
        self.assertAlmostEqual(old.weights["short_piece_per_5min"], new.weights["short_piece_per_5min"])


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


class TestTimetableConflicts(unittest.TestCase):
    def test_time_and_instructor_conflicts_all_pairs(self):
        # X and Z overlap although Y sits between them in start order: all pairs are checked.
        d = make_config(topics=[("X", "Alpha", "2", "A"), ("Y", "Beta", "0.5", "B"), ("Z", "Gamma", "1", "A;B")],
                        timetable=[("1", "08:00", "09:30", "X"), ("1", "08:15", "08:45", "Y"),
                                   ("1", "09:00", "10:00", "Z")])
        s = pack.check_timetable(config.load(d))
        texts = [i.text for i in s.items]
        self.assertTrue(any("time conflict, 'Alpha' and 'Gamma'" in t for t in texts))
        self.assertTrue(any("instructor conflict, Instructor A in 'Alpha' and 'Gamma'" in t for t in texts))
        self.assertTrue(any("time conflict, 'Alpha' and 'Beta'" in t for t in texts))
        self.assertFalse(any("instructor conflict" in t and "Beta" in t and "Alpha" in t for t in texts))
        self.assertTrue(any("taught into a break" in t for t in texts))  # Z runs into the 09:30 break
        # Alpha/Gamma: 30 min -> time 60 + instructor A 60
        self.assertGreaterEqual(s.badness, 120)

    def test_early_and_late_within_limits_are_penalties(self):
        d = make_config(topics=[("X", "Alpha", "1", "A"), ("Y", "Beta", "1", "B")],
                        day_overrides={"flex": {"max_early_start_min": 30, "max_late_end_min": 15}},
                        timetable=[("1", "07:30", "08:30", "X"), ("1", "15:15", "16:15", "Y")])
        s = pack.check_timetable(config.load(d))
        self.assertFalse([p for p in s.problems if p[0] == "error"])
        texts = [i.text for i in s.items]
        self.assertTrue(any("early start 07:30" in t for t in texts))
        self.assertTrue(any("late end 16:15" in t for t in texts))
        self.assertEqual(s.day_spans[0], (T("07:30"), T("16:15")))
        d = make_config(topics=[("X", "Alpha", "1", "A")],
                        timetable=[("1", "07:00", "08:00", "X")])
        s = pack.check_timetable(config.load(d))
        self.assertTrue(any(p[0] == "error" and "outside the day" in p[1] for p in s.problems))


if __name__ == "__main__":
    unittest.main()
