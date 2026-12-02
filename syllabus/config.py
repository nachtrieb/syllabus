"""Load and validate the configuration files in a config directory.

Files:
  day.json       day times, breaks, instructors, flexibility limits, badness weights
  topics.csv     id,name,hours,instructors,in  (instructors: keys joined by ';', e.g. A;B;
                                                in: x = taught in this class; row order is
                                                the teaching order)
  sequence.csv   topic_id                      (legacy, read only when topics.csv has no
                                                'in' column)
  timetable.csv  day,start,end,what            (optional; strict-timetable mode;
                                                what = topic id, BREAK or LUNCH)

All times are handled internally as integer minutes since midnight.
"""
import re
import csv
import io
import json
import os
from dataclasses import dataclass, field

# Limits on how far each break may move or change length (minutes; "up to": only
# multiples of resolution_min are tried). Per break kind.
DEFAULT_FLEX = {
    "min_session_min": 30,
    "max_early_start_min": 30,
    "max_late_end_min": 15,
    "short": {"max_shift_min": 15, "max_cut_min": 5, "max_stretch_min": 10},
    "lunch": {"max_shift_min": 15, "max_cut_min": 30, "max_stretch_min": 15},
}
# Badness weights. Break costs are piecewise linear (convex) in start s and length d:
#   shift_per_5min * |s - s0|/5 + cut_per_5min * max(0, d0 - d)/5 + stretch_per_5min * max(0, d - d0)/5
DEFAULT_WEIGHTS = {
    "pause_short_break": 1.0,
    "pause_lunch": 2.0,
    "pause_overnight": 3.0,
    "short_piece_threshold_min": 30,
    "short_piece_per_5min": 1.5,
    "time_conflict_per_5min": 10.0,
    "instructor_conflict_per_5min": 10.0,
    "early_start_per_5min": 10.0,
    "late_end_per_5min": 1.0,
    "short": {"shift_per_5min": 0.25, "cut_per_5min": 5.0, "stretch_per_5min": 0.5},
    "lunch": {"shift_per_5min": 0.25, "cut_per_5min": 0.5, "stretch_per_5min": 0.5},
}


def _deep_merge(base, over):
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    for k, v in (over or {}).items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def migrate_flex_weights(flex, weights):
    """Translate pre-2026-12-02 flat flex/weights keys to the per-break-kind form.
    Returns (flex, weights, notes); unknown keys are kept."""
    flex, weights, notes = dict(flex or {}), dict(weights or {}), []
    old = {k: flex.pop(k) for k in ("short_break_shift_min", "lunch_shift_min", "lunch_resize_min", "lunch_min_minutes") if k in flex}
    if old:
        notes.append("flex: old keys translated (" + ", ".join(sorted(old)) + ")")
        sh = flex.setdefault("short", {})
        lu = flex.setdefault("lunch", {})
        if "short_break_shift_min" in old:
            sh.setdefault("max_shift_min", old["short_break_shift_min"])
            sh.setdefault("max_cut_min", 0)
            sh.setdefault("max_stretch_min", 0)
        if "lunch_shift_min" in old:
            lu.setdefault("max_shift_min", old["lunch_shift_min"])
        if "lunch_resize_min" in old:
            lu.setdefault("max_cut_min", old["lunch_resize_min"])
            lu.setdefault("max_stretch_min", old["lunch_resize_min"])
    oldw = {k: weights.pop(k) for k in ("shift_per_15min", "resize_per_15min", "short_piece_per_15min") if k in weights}
    if oldw:
        notes.append("weights: old per-15-min keys translated to per 5 min (" + ", ".join(sorted(oldw)) + ")")
        if "short_piece_per_15min" in oldw:
            weights.setdefault("short_piece_per_5min", oldw["short_piece_per_15min"] / 3)
        for kind in ("short", "lunch"):
            w = weights.setdefault(kind, {})
            if "shift_per_15min" in oldw:
                w.setdefault("shift_per_5min", oldw["shift_per_15min"] / 3)
            if "resize_per_15min" in oldw:
                w.setdefault("cut_per_5min", oldw["resize_per_15min"] / 3)
                w.setdefault("stretch_per_5min", oldw["resize_per_15min"] / 3)
    return flex, weights, notes


def break_cost(w, s, s0, d, d0):
    """Convex, piecewise-linear cost of a break at start s, length d (nominal s0, d0)."""
    return (w["shift_per_5min"] * abs(s - s0) / 5
            + w["cut_per_5min"] * max(0, d0 - d) / 5
            + w["stretch_per_5min"] * max(0, d - d0) / 5)





# Okabe-Ito colour-blind-safe palette, ordered so the first few are far apart.
# The N instructors who teach take the first N colours (roster order); the
# "everyone teaches" colour is colour N+1. Override with day.json style.palette.
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#56B4E9", "#CC79A7", "#F0E442", "#000000"]

DEFAULT_STYLE = {"saturation": 0.6, "hue": 0, "brightness": 1.0, "palette": PALETTE}


def truthy(text):
    return str(text).strip().lower() in ("x", "y", "yes", "1", "true", "in")


def parse_instructors(text, known):
    """'A;B' -> ('A', 'B') in day.json order; 'both' or 'all' -> every instructor."""
    text = (text or "").strip()
    if text.lower() in ("both", "all"):
        return tuple(known)
    keys = [k.strip() for k in text.replace(",", ";").replace("+", ";").split(";") if k.strip()]
    order = list(known)
    return tuple(sorted(set(keys), key=lambda k: (order.index(k) if k in order else len(order), k)))




class ConfigError(Exception):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("\n".join(self.errors))


def parse_hhmm(s, where=""):
    s = str(s).strip()
    try:
        h, m = s.split(":")
        h, m = int(h), int(m)
    except ValueError:
        raise ValueError(f"{where}: bad time {s!r}, expected HH:MM")
    if not (0 <= h <= 24 and 0 <= m < 60):
        raise ValueError(f"{where}: bad time {s!r}")
    return h * 60 + m


def fmt_hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def hours_to_minutes(text, where=""):
    """Duration to integer minutes, exactly: h:mm ('1:05' = 65) or decimal hours ('1.5', '0.1')."""
    from decimal import Decimal, InvalidOperation
    t = str(text).strip()
    m = re.fullmatch(r"(\d+):(\d\d)", t)
    if m:
        if int(m.group(2)) > 59:
            raise ValueError(f"{where}: bad duration {text!r} (minutes must be 00-59)")
        return int(m.group(1)) * 60 + int(m.group(2))
    try:
        mins = Decimal(t) * 60
    except InvalidOperation:
        raise ValueError(f"{where}: bad duration {text!r} (use h:mm, e.g. 1:05, or hours, e.g. 1.25)")
    if mins != mins.to_integral_value():
        raise ValueError(f"{where}: {text} h is not a whole number of minutes")
    return int(mins)


def fmt_dur(minutes):
    """Duration as h:mm, e.g. 65 -> '1:05'."""
    sign = "-" if minutes < 0 else ""
    minutes = abs(int(minutes))
    return f"{sign}{minutes // 60}:{minutes % 60:02d}"


@dataclass
class Break:
    name: str
    start: int
    minutes: int
    kind: str  # "short" or "lunch"

    @property
    def end(self):
        return self.start + self.minutes


@dataclass
class Topic:
    id: str
    name: str
    minutes: int
    instructors: tuple  # instructor keys, in day.json order


@dataclass
class TimetableRow:
    day: int  # 0-based
    start: int
    end: int
    what: str  # topic id, or "BREAK"/"LUNCH"
    line: int


@dataclass
class Config:
    title: str
    resolution: int
    days: int
    day_labels: list
    day_start: int
    day_end: int
    breaks: list
    instructors: dict  # the standing roster: key -> {"name"}, in day.json order
    development: bool  # page shows the style controls
    solver: str  # "dp" (standard library) or "cvxpy" (LP; needs pip install cvxpy)
    style: dict  # {"saturation": 0..1, "hue": degrees, "brightness": 0.5..1.5, "palette": [colours]}
    flex: dict
    weights: dict
    topics: dict  # id -> Topic
    sequence: list  # list of topic ids
    timetable: list = None  # list of TimetableRow, or None
    warnings: list = field(default_factory=list)

    @property
    def teaching(self):
        """Roster keys (day.json order) of instructors who teach at least one topic in the sequence."""
        used = {k for t in self.sequence for k in self.topics[t].instructors}
        return [k for k in self.instructors if k in used]

    @property
    def palette(self):
        pal = [c for c in self.style.get("palette") or PALETTE if isinstance(c, str)]
        return pal or PALETTE

    def slot_of(self, key):
        """Palette slot of an instructor: i for the i-th teaching instructor (roster order)."""
        order = self.teaching or list(self.instructors)
        return order.index(key) if key in order else len(order)

    @property
    def team_slot(self):
        """Slot for topics taught by everyone teaching: the next one after the instructors."""
        return len(self.teaching)

    def color_of(self, key):
        return self.palette[self.slot_of(key) % len(self.palette)]

    @property
    def team_color(self):
        return self.palette[self.team_slot % len(self.palette)]

    @property
    def seq_topics(self):
        return [self.topics[t] for t in self.sequence]


def read_csv_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        text = f.read()
    rows = list(csv.DictReader(io.StringIO(text)))
    clean = []
    for r in rows:
        r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
        if not any(r.values()):
            continue
        clean.append(r)
    return clean


def _read_sequence_csv(path, topics, errors, warnings):
    """Legacy sequence.csv (topic_id per row)."""
    sequence = []
    try:
        for n, r in enumerate(read_csv_rows(path), start=2):
            tid = r.get("topic_id", "")
            if tid not in topics:
                errors.append(f"sequence.csv line {n}: unknown topic {tid!r}")
                continue
            if tid in sequence:
                warnings.append(f"sequence.csv line {n}: topic {tid} appears more than once")
            sequence.append(tid)
    except OSError as e:
        errors.append(f"sequence.csv: {e}")
    return sequence


def load(config_dir):
    """Load and validate everything; raise ConfigError listing every problem found."""
    errors, warnings = [], []
    p = lambda name: os.path.join(config_dir, name)

    try:
        with open(p("day.json"), encoding="utf-8") as f:
            day = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise ConfigError([f"day.json: {e}"])

    res = day.get("resolution_min", 15)
    if not isinstance(res, int) or res <= 0:
        errors.append("day.json: resolution_min must be a positive integer")
        res = 15

    def need_multiple(value, where):
        if value % res:
            errors.append(f"{where}: {value} min is not a multiple of resolution_min={res}")

    def t(key, where="day.json"):
        try:
            v = parse_hhmm(day[key], f"{where} {key}")
        except KeyError:
            errors.append(f"{where}: missing {key}")
            return 0
        except ValueError as e:
            errors.append(str(e))
            return 0
        need_multiple(v, f"{where} {key}")
        return v

    day_start, day_end = t("day_start"), t("day_end")
    if day_end <= day_start:
        errors.append("day.json: day_end must be after day_start")
    # The number of days is len(day_labels). An older 'days' entry is honoured only
    # when there are no labels.
    labels = list(day.get("day_labels") or [f"Day {i + 1}" for i in range(day.get("days", 2))])
    ndays = len(labels)
    if ndays < 1:
        errors.append("day.json: day_labels must name at least one day")

    breaks = []
    for i, b in enumerate(day.get("breaks", [])):
        where = f"day.json breaks[{i}]"
        try:
            st = parse_hhmm(b["start"], where)
            mins = int(b["minutes"])
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"{where}: {e}")
            continue
        kind = b.get("kind", "short")
        if kind not in ("short", "lunch"):
            errors.append(f"{where}: kind must be 'short' or 'lunch'")
        need_multiple(st, where + " start")
        need_multiple(mins, where + " minutes")
        breaks.append(Break(b.get("name", "Break"), st, mins, kind))
    breaks.sort(key=lambda b: b.start)
    if sum(b.kind == "lunch" for b in breaks) > 1:
        errors.append("day.json: at most one break may have kind 'lunch'")
    prev = day_start
    for b in breaks:
        if b.start < prev:
            errors.append(f"day.json: break {b.name} at {fmt_hhmm(b.start)} overlaps the previous break or day start")
        prev = b.end
    if prev > day_end:
        errors.append("day.json: breaks run past day_end")

    if day.get("solver", "dp") not in ("dp", "cvxpy"):
        errors.append("day.json solver: must be \"dp\" or \"cvxpy\"")
    mflex, mweights, notes = migrate_flex_weights(day.get("flex"), day.get("weights"))
    warnings += notes
    flex = _deep_merge(DEFAULT_FLEX, mflex)
    weights = _deep_merge(DEFAULT_WEIGHTS, mweights)
    lim = [(k, flex[k]) for k in ("min_session_min", "max_early_start_min", "max_late_end_min")]
    lim += [(f"{kind}.{k}", v) for kind in ("short", "lunch") for k, v in flex[kind].items()]
    for k, v in lim:
        if not isinstance(v, int) or v < 0:
            errors.append(f"day.json flex.{k}: must be a non-negative integer (minutes)")

    instructors = dict(day.get("instructors", {}))
    instructors.pop("both", None)  # pre-v2 files had a 'both' entry; colours now come from the palette
    if not instructors:
        errors.append("day.json: define at least one instructor")
    style = dict(DEFAULT_STYLE, **day.get("style", {}))

    # topics
    topics = {}
    in_column, in_order = False, []
    try:
        for n, r in enumerate(read_csv_rows(p("topics.csv")), start=2):
            if "in" in r:
                in_column = True
            where = f"topics.csv line {n}"
            tid = r.get("id", "")
            if not tid:
                errors.append(f"{where}: empty id")
                continue
            if tid in topics:
                errors.append(f"{where}: duplicate id {tid}")
            try:
                mins = hours_to_minutes(r.get("hours", ""), where)
            except ValueError as e:
                errors.append(str(e))
                continue
            if mins <= 0:
                errors.append(f"{where}: hours must be positive")
            need_multiple(mins, f"{where} ({tid})")
            ins = parse_instructors(r.get("instructors", r.get("instructor", "")), instructors)
            bad = [k for k in ins if k not in instructors]
            if bad:
                errors.append(f"{where}: instructor(s) {', '.join(bad)} not in day.json instructors {list(instructors)}")
            if not ins:
                errors.append(f"{where}: no instructor given")
            topics[tid] = Topic(tid, r.get("name", tid) or tid, mins, ins)
            if truthy(r.get("in", "")):
                in_order.append(tid)
    except OSError as e:
        errors.append(f"topics.csv: {e}")

    # sequence: the topics marked 'in', in row order; older configs use sequence.csv
    sequence = []
    if in_column:
        sequence = in_order
    elif not os.path.exists(p("sequence.csv")):
        sequence = list(topics)
    else:
        sequence = _read_sequence_csv(p("sequence.csv"), topics, errors, warnings)
    unused = [t for t in topics if t not in sequence]
    if unused:
        warnings.append("Topics not in this class: " + ", ".join(unused))

    # timetable (optional)
    timetable = None
    if os.path.exists(p("timetable.csv")):
        timetable = []
        for n, r in enumerate(read_csv_rows(p("timetable.csv")), start=2):
            where = f"timetable.csv line {n}"
            try:
                d = int(r.get("day", "")) - 1
                st = parse_hhmm(r.get("start", ""), where)
                en = parse_hhmm(r.get("end", ""), where)
            except ValueError as e:
                errors.append(f"{where}: {e}")
                continue
            what = r.get("what", "")
            if what.upper() in ("BREAK", "LUNCH"):
                what = what.upper()
            elif what not in topics:
                errors.append(f"{where}: unknown topic {what!r}")
                continue
            if not (0 <= d < ndays):
                errors.append(f"{where}: day must be 1..{ndays}")
                continue
            if en <= st:
                errors.append(f"{where}: end must be after start")
                continue
            need_multiple(st, where + " start")
            need_multiple(en, where + " end")
            timetable.append(TimetableRow(d, st, en, what, n))

    if errors:
        raise ConfigError(errors)
    return Config(
        title=day.get("title", "Syllabus"),
        resolution=res, days=ndays, day_labels=labels,
        day_start=day_start, day_end=day_end, breaks=breaks,
        instructors=instructors, development=bool(day.get("development", True)), solver=str(day.get("solver", "dp")), style=style, flex=flex, weights=weights,
        topics=topics, sequence=sequence, timetable=timetable, warnings=warnings,
    )
