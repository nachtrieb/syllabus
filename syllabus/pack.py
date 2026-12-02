"""Pack a topic sequence into the class days.

Modes
  strict     breaks at their nominal times; topics placed back to back.
  flexible   each break may shift, and lunch may be trimmed or extended, within the
             limits in day.json `flex`; the layout with the least badness wins.
             Exhaustive over layouts, dynamic programming over days (exact).
  timetable  R. supplies exact times in timetable.csv; the tool checks and scores them.

Badness (weights in day.json `weights`; costs "per 15 min" scale with minutes):
  pause_short_break / pause_lunch / pause_overnight
      a topic stops at a break and resumes after it
  short_piece_per_15min
      a piece of a split topic shorter than short_piece_threshold_min,
      charged per 15 min below the threshold
  shift_per_15min      a break or lunch moved from its nominal start
  resize_per_15min     lunch made shorter or longer
Hard limits: the day ends at day_end; lunch >= lunch_min_minutes; sessions >=
min_session_min (or their nominal length if that is shorter); content that does
not fit in the last day is reported as overflow (and minimised first).
"""
from dataclasses import dataclass, field
from itertools import product

from .config import Break, fmt_hhmm


@dataclass
class Piece:
    day: int
    start: int
    end: int
    topic_id: str
    part: int = 1
    nparts: int = 1

    @property
    def minutes(self):
        return self.end - self.start


@dataclass
class Item:
    cost: float
    text: str


@dataclass
class Schedule:
    mode: str
    title: str
    day_breaks: list  # per day: list of Break (actual times)
    pieces: list  # list of Piece
    items: list = field(default_factory=list)  # badness items
    problems: list = field(default_factory=list)  # (severity, text); severity error|warning|info
    overflow: list = field(default_factory=list)  # (topic_id, minutes not placed)
    idle_minutes: int = 0

    @property
    def badness(self):
        return round(sum(i.cost for i in self.items), 3)


def _offsets(limit, res):
    """0 first, then -res, +res, -2res, ... so that ties favour the nominal layout."""
    out = [0]
    k = res
    while k <= limit:
        out += [-k, k]
        k += res
    return out


def layouts(cfg, flexible):
    """Yield (breaks, cost, items) for every admissible arrangement of a day's breaks."""
    res, fl, w = cfg.resolution, cfg.flex, cfg.weights
    choices = []
    for b in cfg.breaks:
        if not flexible:
            choices.append([(0, 0)])
        elif b.kind == "lunch":
            opts = []
            for s in _offsets(fl["lunch_shift_min"], res):
                for r in _offsets(fl["lunch_resize_min"], res):
                    m = b.minutes + r
                    if m >= min(fl["lunch_min_minutes"], b.minutes) and m > 0:
                        opts.append((s, r))
            choices.append(opts)
        else:
            choices.append([(s, 0) for s in _offsets(fl["short_break_shift_min"], res)])

    nominal_gaps = _gaps(cfg.day_start, cfg.day_end, cfg.breaks)
    for combo in product(*choices):
        brs = [Break(b.name, b.start + s, b.minutes + r, b.kind) for b, (s, r) in zip(cfg.breaks, combo)]
        gaps = _gaps(cfg.day_start, cfg.day_end, brs)
        if any(g < min(fl["min_session_min"], ng) for g, ng in zip(gaps, nominal_gaps)):
            continue
        cost, items = 0.0, []
        for b, (s, r) in zip(brs, combo):
            if s:
                c = w["shift_per_15min"] * abs(s) / 15
                cost += c
                items.append(Item(c, f"{b.name} {'later' if s > 0 else 'earlier'} by {abs(s)} min (starts {fmt_hhmm(b.start)})"))
            if r:
                c = w["resize_per_15min"] * abs(r) / 15
                cost += c
                items.append(Item(c, f"{b.name} {'longer' if r > 0 else 'shorter'} by {abs(r)} min ({b.minutes} min)"))
        yield brs, cost, items


def _gaps(day_start, day_end, breaks):
    edges = [day_start]
    for b in breaks:
        edges += [b.start, b.end]
    edges.append(day_end)
    return [edges[i + 1] - edges[i] for i in range(0, len(edges), 2)]


def _windows(cfg, breaks):
    """Teaching windows of a day: list of (start, end, kind of the break after or None)."""
    out, t = [], cfg.day_start
    for b in breaks:
        out.append((t, b.start, b.kind))
        t = b.end
    out.append((t, cfg.day_end, None))
    return [w for w in out if w[1] > w[0]]


class _Stream:
    """The sequence as one continuous stream of content minutes."""

    def __init__(self, cfg):
        self.ids = list(cfg.sequence)
        self.mins = [cfg.topics[t].minutes for t in self.ids]
        self.starts = []
        acc = 0
        for m in self.mins:
            self.starts.append(acc)
            acc += m
        self.total = acc
        self.boundaries = set(self.starts) | {acc}

    def index_at(self, pos):
        """Index of the topic containing content position pos (pos < total)."""
        lo, hi = 0, len(self.starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo


def _fill_day(cfg, stream, day, breaks, pos, last_day):
    """Place content from stream position pos into one day. Return (pos, cost, items, pieces)."""
    w = cfg.weights
    pieces, items, cost = [], [], 0.0
    for ws, we, kind in _windows(cfg, breaks):
        if pos >= stream.total:
            break
        take = min(we - ws, stream.total - pos)
        t, p, end = ws, pos, pos + take
        while p < end:
            i = stream.index_at(p)
            stop = min(end, stream.starts[i] + stream.mins[i])
            pieces.append(Piece(day, t, t + (stop - p), stream.ids[i]))
            t += stop - p
            p = stop
        pos = end
        if pos < stream.total and pos not in stream.boundaries:
            tid = stream.ids[stream.index_at(pos)]
            name = cfg.topics[tid].name
            if kind is not None and t == we:
                key = "pause_lunch" if kind == "lunch" else "pause_short_break"
                c = w[key]
                cost += c
                items.append(Item(c, f"{cfg.day_labels[day]}: '{name}' paused over {'lunch' if kind == 'lunch' else 'a break'} at {fmt_hhmm(t)}"))
            elif kind is None and not last_day:
                c = w["pause_overnight"]
                cost += c
                items.append(Item(c, f"{cfg.day_labels[day]}: '{name}' paused overnight"))
    thr, per = w["short_piece_threshold_min"], w["short_piece_per_15min"]
    for pc in pieces:
        full = cfg.topics[pc.topic_id].minutes
        if pc.minutes < full and pc.minutes < thr:
            c = per * (thr - pc.minutes) / 15
            cost += c
            items.append(Item(c, f"{cfg.day_labels[day]}: short piece of '{cfg.topics[pc.topic_id].name}' ({pc.minutes} min at {fmt_hhmm(pc.start)})"))
    return pos, cost, items, pieces


def _number_parts(pieces):
    by = {}
    for pc in pieces:
        by.setdefault(pc.topic_id, []).append(pc)
    for lst in by.values():
        lst.sort(key=lambda p: (p.day, p.start))
        for k, pc in enumerate(lst, 1):
            pc.part, pc.nparts = k, len(lst)


def pack(cfg, flexible):
    """Best schedule for strict (flexible=False) or flexible (True) mode."""
    stream = _Stream(cfg)
    day_layouts = list(layouts(cfg, flexible))
    # states: content position at start of day -> (cost, history)
    states = {0: (0.0, [])}
    for d in range(cfg.days):
        last = d == cfg.days - 1
        new = {}
        for pos, (c0, hist) in states.items():
            for brs, lc, litems in day_layouts:
                np, fc, fitems, pieces = _fill_day(cfg, stream, d, brs, pos, last)
                c = c0 + lc + fc
                if np not in new or c < new[np][0] - 1e-9:
                    tagged = [Item(i.cost, f"{cfg.day_labels[d]}: {i.text}") for i in litems]
                    new[np] = (c, hist + [(brs, tagged + fitems, pieces)])
        states = new
    end_pos = max(states)  # minimise overflow first
    cost, hist = states[end_pos]
    sched = Schedule(
        mode="flexible" if flexible else "strict",
        title="Flexible schedule" if flexible else "Strict schedule",
        day_breaks=[h[0] for h in hist],
        pieces=[p for h in hist for p in h[2]],
        items=[i for h in hist for i in h[1]],
    )
    _number_parts(sched.pieces)
    if end_pos < stream.total:
        i = stream.index_at(end_pos)
        first_left = stream.starts[i] + stream.mins[i] - end_pos
        sched.overflow.append((stream.ids[i], first_left))
        for j in range(i + 1, len(stream.ids)):
            sched.overflow.append((stream.ids[j], stream.mins[j]))
        sched.problems.append(("error", f"Does not fit: {stream.total - end_pos} min of content left over after {cfg.day_labels[-1]}"))
    capacity = sum(sum(g[1] - g[0] for g in _windows(cfg, brs)) for brs in sched.day_breaks)
    sched.idle_minutes = capacity - min(end_pos, stream.total)
    return sched


def check_timetable(cfg):
    """Check and score the hand-made timetable in timetable.csv. Returns a Schedule."""
    w = cfg.weights
    sched = Schedule(mode="timetable", title="Strict timetable", day_breaks=[], pieces=[])
    rows = cfg.timetable or []
    for d in range(cfg.days):
        own = [r for r in rows if r.day == d and r.what in ("BREAK", "LUNCH")]
        if own:
            brs = [Break("Lunch" if r.what == "LUNCH" else "Break", r.start, r.end - r.start,
                         "lunch" if r.what == "LUNCH" else "short") for r in sorted(own, key=lambda r: r.start)]
        else:
            brs = [Break(b.name, b.start, b.minutes, b.kind) for b in cfg.breaks]
        sched.day_breaks.append(brs)
        for r in rows:
            if r.day == d and r.what not in ("BREAK", "LUNCH"):
                sched.pieces.append(Piece(d, r.start, r.end, r.what))
    _number_parts(sched.pieces)
    P = sched.problems
    lab = cfg.day_labels

    for d in range(cfg.days):
        spans = [(b.start, b.end, b.name) for b in sched.day_breaks[d]]
        spans += [(p.start, p.end, cfg.topics[p.topic_id].name) for p in sched.pieces if p.day == d]
        spans.sort()
        for s, e, n in spans:
            if s < cfg.day_start or e > cfg.day_end:
                P.append(("error", f"{lab[d]}: '{n}' {fmt_hhmm(s)}-{fmt_hhmm(e)} is outside the day"))
        for a, b in zip(spans, spans[1:]):
            if b[0] < a[1]:
                P.append(("error", f"{lab[d]}: '{a[2]}' ({fmt_hhmm(a[0])}-{fmt_hhmm(a[1])}) overlaps '{b[2]}' ({fmt_hhmm(b[0])}-{fmt_hhmm(b[1])})"))
        t, idle = cfg.day_start, 0
        for s, e, n in spans:
            if s > t:
                idle += s - t
                P.append(("info", f"{lab[d]}: unscheduled time {fmt_hhmm(t)}-{fmt_hhmm(s)}"))
            t = max(t, e)
        if t < cfg.day_end:
            idle += cfg.day_end - t
            P.append(("info", f"{lab[d]}: unscheduled time {fmt_hhmm(t)}-{fmt_hhmm(cfg.day_end)}"))
        sched.idle_minutes += idle

    by = {}
    for p in sched.pieces:
        by.setdefault(p.topic_id, []).append(p)
    for tid in cfg.sequence:
        if tid not in by:
            P.append(("warning", f"'{cfg.topics[tid].name}' is in the sequence but not in the timetable"))
    for tid, lst in by.items():
        got, want = sum(p.minutes for p in lst), cfg.topics[tid].minutes
        if got != want:
            P.append(("warning", f"'{cfg.topics[tid].name}': timetable gives {got} min, topic needs {want} min"))
        if tid not in cfg.sequence:
            P.append(("info", f"'{cfg.topics[tid].name}' is in the timetable but not in the sequence"))
        lst.sort(key=lambda p: (p.day, p.start))
        for a, b in zip(lst, lst[1:]):
            if b.day != a.day:
                key, what = "pause_overnight", "overnight"
            elif any(br.kind == "lunch" and a.end <= br.start and br.end <= b.start for br in sched.day_breaks[a.day]):
                key, what = "pause_lunch", "over lunch"
            else:
                key, what = "pause_short_break", f"at {fmt_hhmm(a.end)}"
            sched.items.append(Item(w[key], f"'{cfg.topics[tid].name}' paused {what}"))
        thr, per = w["short_piece_threshold_min"], w["short_piece_per_15min"]
        for p in lst:
            if len(lst) > 1 and p.minutes < thr:
                sched.items.append(Item(per * (thr - p.minutes) / 15,
                                        f"{lab[p.day]}: short piece of '{cfg.topics[tid].name}' ({p.minutes} min at {fmt_hhmm(p.start)})"))
    order = []
    for p in sorted(sched.pieces, key=lambda p: (p.day, p.start)):
        if p.topic_id not in order:
            order.append(p.topic_id)
    if [t for t in order if t in cfg.sequence] != [t for t in cfg.sequence if t in order]:
        P.append(("info", "Timetable order differs from sequence.csv"))
    # break shifts against nominal, when the breaks can be matched one to one
    for d in range(cfg.days):
        brs = sched.day_breaks[d]
        if [b.kind for b in brs] == [b.kind for b in cfg.breaks]:
            for b, nb in zip(brs, cfg.breaks):
                s, r = b.start - nb.start, b.minutes - nb.minutes
                if s:
                    sched.items.append(Item(w["shift_per_15min"] * abs(s) / 15, f"{lab[d]}: {b.name} moved {s:+d} min"))
                if r:
                    sched.items.append(Item(w["resize_per_15min"] * abs(r) / 15, f"{lab[d]}: {b.name} {r:+d} min long"))
        else:
            P.append(("info", f"{lab[d]}: breaks differ in number or kind from day.json; no shift cost computed"))
    return sched


def all_schedules(cfg):
    out = []
    if cfg.timetable is not None:
        out.append(check_timetable(cfg))
    out.append(pack(cfg, flexible=False))
    out.append(pack(cfg, flexible=True))
    return out
