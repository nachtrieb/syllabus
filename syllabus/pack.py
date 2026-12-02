"""Pack a topic sequence into the class days.

Modes
  strict     breaks at their published times and lengths; topics placed back to back.
  flexible   each break may move, and be shortened or stretched, within day.json `flex`
             limits; the arrangement with the least badness wins.
  timetable  R. supplies exact times in timetable.csv; the tool checks and scores them,
             conflicts and all. No solver.

The search space is a directed acyclic graph. A node is (day, k, content position,
clock time): "window k of this day starts at this clock time with this much content
already taught" (k = -1: the day has not started). An arc chooses when the day starts,
where break k starts and how long it lasts, or when the day ends; it teaches the
content that fits and carries the badness of that window and that choice. The best schedule is the shortest path.
  solver="dp"     dynamic programming over the graph (exact; standard library only)
  solver="cvxpy"  the same shortest path as a linear program (min-cost unit flow);
                  the incidence matrix is totally unimodular, so the LP optimum is 0/1.

Badness (weights in day.json `weights`):
  pause_short_break / pause_lunch / pause_overnight
      a topic stops at a break and resumes after it
  short_piece_per_5min
      a piece of a split topic shorter than short_piece_threshold_min, per 5 min short
  short.* / lunch.*: shift_per_5min, cut_per_5min, stretch_per_5min
      break moved, made shorter, made longer: convex, piecewise linear
  early_start_per_5min / late_end_per_5min
      the day starts before day_start (severe) or runs past day_end (moderate),
      within flex.max_early_start_min / flex.max_late_end_min
  time_conflict_per_5min / instructor_conflict_per_5min
      timetable mode only: two topics at once; an instructor booked twice
Content that does not fit by the end of the last day is overflow; it is minimised
first (OVERFLOW_PER_MIN dominates every other term).
"""
from dataclasses import dataclass, field

from .config import Break, break_cost, fmt_hhmm

OVERFLOW_PER_MIN = 1000.0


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
    solver: str = ""
    solver_note: str = ""
    day_spans: list = None  # per day: (start, end) actually used; None = published

    @property
    def badness(self):
        return round(sum(i.cost for i in self.items), 3)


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
        lo, hi = 0, len(self.starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo


def _offsets(lo, hi, res):
    """Multiples of res in [lo, hi], 0 first (ties favour the published layout)."""
    vals = [v for v in range(-(-lo // res) * res, hi + 1, res)]
    return sorted(vals, key=lambda v: (abs(v), v))


def break_options(cfg, b, flexible):
    """(start, length) choices for break b, published one first."""
    if not flexible:
        return [(b.start, b.minutes)]
    lim = cfg.flex[b.kind if b.kind in ("short", "lunch") else "short"]
    res = cfg.resolution
    out = []
    for s in _offsets(-lim["max_shift_min"], lim["max_shift_min"], res):
        for r in _offsets(-lim["max_cut_min"], lim["max_stretch_min"], res):
            if b.minutes + r > 0:
                out.append((b.start + s, b.minutes + r))
    return out


def _fill(cfg, stream, day, t0, t1, pos):
    """Teach from content position pos in the window [t0, t1). Returns (pos, pieces, items, cost)
    with the short-piece penalties of this window."""
    w = cfg.weights
    take = max(0, min(t1 - t0, stream.total - pos))
    pieces, items, cost = [], [], 0.0
    t, p, end = t0, pos, pos + take
    while p < end:
        i = stream.index_at(p)
        stop = min(end, stream.starts[i] + stream.mins[i])
        pieces.append(Piece(day, t, t + (stop - p), stream.ids[i]))
        t += stop - p
        p = stop
    thr, per = w["short_piece_threshold_min"], w["short_piece_per_5min"]
    for pc in pieces:
        full = cfg.topics[pc.topic_id].minutes
        if pc.minutes < full and pc.minutes < thr:
            c = per * (thr - pc.minutes) / 5
            cost += c
            items.append(Item(c, f"{cfg.day_labels[day]}: short piece of '{cfg.topics[pc.topic_id].name}' ({pc.minutes} min at {fmt_hhmm(pc.start)})"))
    return end, pieces, items, cost


def _min_gap(cfg, k):
    """Shortest allowed teaching window k: min_session_min, or the published window if shorter."""
    edges = [cfg.day_start]
    for b in cfg.breaks:
        edges += [b.start, b.end]
    edges.append(cfg.day_end)
    nominal = edges[2 * k + 1] - edges[2 * k]
    return min(cfg.flex["min_session_min"], nominal)


def build_graph(cfg, flexible):
    """Forward-build the reachable graph. Returns (start, arcs) where arcs is a list of
    (tail, head, cost, info); info = (day, k, t0, t1, break or None). Terminal heads are
    ("end", pos)."""
    stream = _Stream(cfg)
    w = cfg.weights
    nb = len(cfg.breaks)
    opts = [break_options(cfg, b, flexible) for b in cfg.breaks]
    start = (0, -1, 0, cfg.day_start)
    res = cfg.resolution
    starts = [cfg.day_start] if not flexible else \
        [cfg.day_start - e for e in range(0, cfg.flex["max_early_start_min"] + 1, res)]
    ends = [cfg.day_end] if not flexible else \
        [cfg.day_end + e for e in range(0, cfg.flex["max_late_end_min"] + 1, res)]
    arcs, frontier, seen = [], [start], {start}
    while frontier:
        nxt = []
        for node in frontier:
            day, k, pos, t = node
            last_day = day == cfg.days - 1
            if k == -1:  # choose when this day starts
                for t0 in starts:
                    cost = w["early_start_per_5min"] * (cfg.day_start - t0) / 5
                    head = (day, 0, pos, t0)
                    arcs.append((node, head, cost, (day, -1, t0, t0, None)))
                    if head not in seen:
                        seen.add(head)
                        nxt.append(head)
                continue
            if k < nb:
                b = cfg.breaks[k]
                bw = w[b.kind if b.kind in ("short", "lunch") else "short"]
                rest_min = sum(_min_gap(cfg, j) for j in range(k + 1, nb + 1))
                for s, d in opts[k]:
                    if s - t < _min_gap(cfg, k) or s + d + rest_min > ends[-1]:
                        continue
                    if k + 1 < nb and s + d > cfg.breaks[k + 1].start + cfg.flex[cfg.breaks[k + 1].kind]["max_shift_min"]:
                        continue
                    p2, _, _, cost = _fill(cfg, stream, day, t, s, pos)
                    if p2 < stream.total and p2 not in stream.boundaries:
                        cost += w["pause_lunch" if b.kind == "lunch" else "pause_short_break"]
                    cost += break_cost(bw, s, b.start, d, b.minutes)
                    head = (day, k + 1, p2, s + d)
                    arcs.append((node, head, cost, (day, k, t, s, Break(b.name, s, d, b.kind))))
                    if head not in seen:
                        seen.add(head)
                        nxt.append(head)
            else:  # last window: choose when the day ends
                for t1 in ends:
                    if t1 - t < _min_gap(cfg, k):
                        continue
                    p2, _, _, cost = _fill(cfg, stream, day, t, t1, pos)
                    cost += w["late_end_per_5min"] * (t1 - cfg.day_end) / 5
                    mid = p2 < stream.total and p2 not in stream.boundaries
                    if last_day:
                        head = ("end", p2)
                        cost += OVERFLOW_PER_MIN * (stream.total - p2)
                    else:
                        if mid:
                            cost += w["pause_overnight"]
                        head = (day + 1, -1, p2, cfg.day_start)
                    arcs.append((node, head, cost, (day, k, t, t1, None)))
                    if head not in seen:
                        seen.add(head)
                        if head[0] != "end":
                            nxt.append(head)
        frontier = nxt
    return start, arcs


def _shortest_dp(start, arcs):
    """Arcs come out of build_graph in topological order of their tails (breadth-first by
    stage), so one relaxation pass is exact."""
    best = {start: (0.0, None)}
    for i, (tail, head, cost, _) in enumerate(arcs):
        if tail not in best:
            continue
        c = best[tail][0] + cost
        if head not in best or c < best[head][0] - 1e-9:
            best[head] = (c, i)
    ends = [n for n in best if n[0] == "end"]
    end = min(ends, key=lambda n: best[n][0])
    path, n = [], end
    while best[n][1] is not None:
        i = best[n][1]
        path.append(i)
        n = arcs[i][0]
    return list(reversed(path)), best[end][0], ""


class _quiet_stdout:
    """Silence file descriptor 1 (C-level output) for the duration of a block."""

    def __enter__(self):
        import os
        import sys
        sys.stdout.flush()
        self.saved = os.dup(1)
        self.null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(self.null, 1)

    def __exit__(self, *exc):
        import os
        os.dup2(self.saved, 1)
        os.close(self.saved)
        os.close(self.null)


def cvxpy_available():
    try:
        import cvxpy  # noqa: F401
        import scipy  # noqa: F401
        return True
    except ImportError:
        return False


def _shortest_lp(start, arcs):
    """Min-cost unit flow from start to a super sink, as an LP in cvxpy."""
    import numpy as np
    import scipy.sparse as sp
    import cvxpy as cp
    nodes = {start: 0}
    for tail, head, _, _ in arcs:
        for n in (tail, head):
            if n not in nodes:
                nodes[n] = len(nodes)
    ends = [n for n in nodes if n[0] == "end"]
    sink = len(nodes)
    m = len(arcs) + len(ends)
    rows, cols, vals = [], [], []
    for j, (tail, head, _, _) in enumerate(arcs):
        rows += [nodes[tail], nodes[head]]
        cols += [j, j]
        vals += [-1.0, 1.0]
    for j, n in enumerate(ends, start=len(arcs)):  # free arcs end -> sink
        rows += [nodes[n], sink]
        cols += [j, j]
        vals += [-1.0, 1.0]
    A = sp.csr_matrix((vals, (rows, cols)), shape=(sink + 1, m))
    b = np.zeros(sink + 1)
    b[nodes[start]], b[sink] = -1.0, 1.0
    c = np.array([a[2] for a in arcs] + [0.0] * len(ends))
    x = cp.Variable(m)
    prob = cp.Problem(cp.Minimize(c @ x), [A @ x == b, x >= 0, x <= 1])
    with _quiet_stdout():  # HiGHS prints a banner at C level; it would corrupt the curses screen
        prob.solve(solver=cp.HIGHS if "HIGHS" in cp.installed_solvers() else None)
    if prob.status not in ("optimal", "optimal_inaccurate"):
        raise RuntimeError(f"cvxpy: {prob.status}")
    xv = x.value[: len(arcs)]
    frac = abs(float(np.max(np.minimum(xv, 1 - xv))))
    out = {}
    for j, (tail, head, _, _) in enumerate(arcs):
        if xv[j] > 0.5:
            out[tail] = j
    path, n = [], start
    while n in out:
        path.append(out[n])
        n = arcs[out[n]][1]
    note = (f"cvxpy {cp.__version__} ({prob.solver_stats.solver_name}): {len(arcs)} arcs, "
            f"{len(nodes)} nodes, optimum {prob.value:.4g}, largest fractional part {frac:.1e}")
    return path, float(prob.value), note


def _replay(cfg, path, arcs, flexible, solver, note):
    """Turn a path into a Schedule with pieces and itemised badness."""
    stream = _Stream(cfg)
    w = cfg.weights
    day_breaks = [[] for _ in range(cfg.days)]
    day_spans = [[cfg.day_start, cfg.day_end] for _ in range(cfg.days)]
    pieces, items = [], []
    end_pos = 0
    for i in path:
        tail, head, _, (day, k, t0, t1, brk) = arcs[i]
        pos = tail[2]
        if k == -1:
            day_spans[day][0] = t0
            if t0 < cfg.day_start:
                items.append(Item(w["early_start_per_5min"] * (cfg.day_start - t0) / 5,
                                  f"{cfg.day_labels[day]}: early start {fmt_hhmm(t0)} ({cfg.day_start - t0} min early)"))
            continue
        if brk is None:
            day_spans[day][1] = t1
            if t1 > cfg.day_end:
                items.append(Item(w["late_end_per_5min"] * (t1 - cfg.day_end) / 5,
                                  f"{cfg.day_labels[day]}: late end {fmt_hhmm(t1)} ({t1 - cfg.day_end} min late)"))
        p2, pcs, its, _ = _fill(cfg, stream, day, t0, t1, pos)
        pieces += pcs
        items += its
        lab = cfg.day_labels[day]
        mid = p2 < stream.total and p2 not in stream.boundaries
        if brk is not None:
            nb = cfg.breaks[k]
            day_breaks[day].append(brk)
            if mid:
                key = "pause_lunch" if brk.kind == "lunch" else "pause_short_break"
                items.append(Item(w[key], f"{lab}: '{cfg.topics[stream.ids[stream.index_at(p2)]].name}' paused over {'lunch' if brk.kind == 'lunch' else 'a break'} at {fmt_hhmm(t1)}"))
            bw = w[brk.kind if brk.kind in ("short", "lunch") else "short"]
            ds, dd = brk.start - nb.start, brk.minutes - nb.minutes
            if ds:
                items.append(Item(bw["shift_per_5min"] * abs(ds) / 5, f"{lab}: {brk.name} {'later' if ds > 0 else 'earlier'} by {abs(ds)} min (starts {fmt_hhmm(brk.start)})"))
            if dd < 0:
                items.append(Item(bw["cut_per_5min"] * -dd / 5, f"{lab}: {brk.name} shorter by {-dd} min ({brk.minutes} min)"))
            if dd > 0:
                items.append(Item(bw["stretch_per_5min"] * dd / 5, f"{lab}: {brk.name} longer by {dd} min ({brk.minutes} min)"))
        elif day < cfg.days - 1 and mid:
            items.append(Item(w["pause_overnight"], f"{lab}: '{cfg.topics[stream.ids[stream.index_at(p2)]].name}' paused overnight"))
        end_pos = p2
    sched = Schedule(mode="flexible" if flexible else "strict",
                     title="Flexible schedule" if flexible else "Strict schedule",
                     day_breaks=day_breaks, pieces=pieces, items=items, solver=solver, solver_note=note,
                     day_spans=[tuple(x) for x in day_spans])
    _number_parts(sched.pieces)
    if end_pos < stream.total:
        i = stream.index_at(end_pos)
        sched.overflow.append((stream.ids[i], stream.starts[i] + stream.mins[i] - end_pos))
        for j in range(i + 1, len(stream.ids)):
            sched.overflow.append((stream.ids[j], stream.mins[j]))
        sched.problems.append(("error", f"Does not fit: {stream.total - end_pos} min of content left over after {cfg.day_labels[-1]}"))
    capacity = 0
    for d, brs in enumerate(day_breaks):
        capacity += (day_spans[d][1] - day_spans[d][0]) - sum(b.minutes for b in brs)
    sched.idle_minutes = capacity - min(end_pos, stream.total)
    return sched


def _number_parts(pieces):
    by = {}
    for pc in pieces:
        by.setdefault(pc.topic_id, []).append(pc)
    for lst in by.values():
        lst.sort(key=lambda p: (p.day, p.start))
        for k, pc in enumerate(lst, 1):
            pc.part, pc.nparts = k, len(lst)


def pack(cfg, flexible, solver=None):
    """Best schedule for strict (flexible=False) or flexible (True) mode.
    solver: "dp" or "cvxpy"; None uses day.json "solver" (default "dp")."""
    solver = solver or cfg.solver
    start, arcs = build_graph(cfg, flexible)
    fallback = ""
    if solver == "cvxpy" and not cvxpy_available():
        solver, fallback = "dp", "cvxpy is not installed (pip install cvxpy); used dynamic programming. "
    if solver == "cvxpy":
        path, _, note = _shortest_lp(start, arcs)
    else:
        path, _, note = _shortest_dp(start, arcs)
        note = fallback + f"dynamic programming: {len(arcs)} arcs"
    return _replay(cfg, path, arcs, flexible, solver, note)


def check_timetable(cfg):
    """Check and score the hand-made timetable in timetable.csv, warts and all."""
    w = cfg.weights
    sched = Schedule(mode="timetable", title="Strict timetable", day_breaks=[], pieces=[], solver="none",
                     day_spans=[(cfg.day_start, cfg.day_end) for _ in range(cfg.days)])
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
    P, lab, T = sched.problems, cfg.day_labels, cfg.topics

    for d in range(cfg.days):
        spans = [(b.start, b.end, b.name, None) for b in sched.day_breaks[d]]
        spans += [(p.start, p.end, T[p.topic_id].name, p) for p in sched.pieces if p.day == d]
        spans.sort(key=lambda x: (x[0], x[1]))
        lo_ok = cfg.day_start - cfg.flex["max_early_start_min"]
        hi_ok = cfg.day_end + cfg.flex["max_late_end_min"]
        for s, e, n, _ in spans:
            if s < lo_ok or e > hi_ok:
                P.append(("error", f"{lab[d]}: '{n}' {fmt_hhmm(s)}-{fmt_hhmm(e)} is outside the day "
                                   f"(allowed {fmt_hhmm(lo_ok)}-{fmt_hhmm(hi_ok)})"))
        if spans:
            first, last = min(x[0] for x in spans), max(x[1] for x in spans)
            sched.day_spans[d] = (min(first, cfg.day_start), max(last, cfg.day_end))
            if first < cfg.day_start:
                sched.items.append(Item(w["early_start_per_5min"] * (cfg.day_start - first) / 5,
                                        f"{lab[d]}: early start {fmt_hhmm(first)} ({cfg.day_start - first} min early)"))
            if last > cfg.day_end:
                sched.items.append(Item(w["late_end_per_5min"] * (last - cfg.day_end) / 5,
                                        f"{lab[d]}: late end {fmt_hhmm(last)} ({last - cfg.day_end} min late)"))
        # every pair, not only neighbours
        for i in range(len(spans)):
            for j in range(i + 1, len(spans)):
                a, b = spans[i], spans[j]
                ov = min(a[1], b[1]) - max(a[0], b[0])
                if ov <= 0:
                    continue
                when = f"{fmt_hhmm(max(a[0], b[0]))}-{fmt_hhmm(min(a[1], b[1]))}"
                P.append(("error", f"{lab[d]}: '{a[2]}' overlaps '{b[2]}' {when}"))
                if a[3] is not None and b[3] is not None:
                    sched.items.append(Item(w["time_conflict_per_5min"] * ov / 5,
                                            f"{lab[d]}: time conflict, '{a[2]}' and '{b[2]}' {when} ({ov} min)"))
                    shared = sorted(set(T[a[3].topic_id].instructors) & set(T[b[3].topic_id].instructors))
                    for k in shared:
                        who = cfg.instructors.get(k, {}).get("name", k)
                        P.append(("error", f"{lab[d]}: {who} is booked twice {when}"))
                        sched.items.append(Item(w["instructor_conflict_per_5min"] * ov / 5,
                                                f"{lab[d]}: instructor conflict, {who} in '{a[2]}' and '{b[2]}' {when} ({ov} min)"))
                else:
                    sched.items.append(Item(w["time_conflict_per_5min"] * ov / 5,
                                            f"{lab[d]}: taught into a break, '{a[2]}' and '{b[2]}' {when} ({ov} min)"))
        t, idle = cfg.day_start, 0
        for s, e, n, _ in spans:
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
            P.append(("warning", f"'{T[tid].name}' is in the class but not in the timetable"))
    for tid, lst in by.items():
        got, want = sum(p.minutes for p in lst), T[tid].minutes
        if got != want:
            P.append(("warning", f"'{T[tid].name}': timetable gives {got} min, topic needs {want} min"))
        if tid not in cfg.sequence:
            P.append(("info", f"'{T[tid].name}' is in the timetable but not in this class"))
        lst.sort(key=lambda p: (p.day, p.start))
        for a, b in zip(lst, lst[1:]):
            if b.day != a.day:
                key, what = "pause_overnight", "overnight"
            elif any(br.kind == "lunch" and a.end <= br.start and br.end <= b.start for br in sched.day_breaks[a.day]):
                key, what = "pause_lunch", "over lunch"
            else:
                key, what = "pause_short_break", f"at {fmt_hhmm(a.end)}"
            sched.items.append(Item(w[key], f"'{T[tid].name}' paused {what}"))
        thr, per = w["short_piece_threshold_min"], w["short_piece_per_5min"]
        for p in lst:
            if len(lst) > 1 and p.minutes < thr:
                sched.items.append(Item(per * (thr - p.minutes) / 5,
                                        f"{lab[p.day]}: short piece of '{T[tid].name}' ({p.minutes} min at {fmt_hhmm(p.start)})"))
    order = []
    for p in sorted(sched.pieces, key=lambda p: (p.day, p.start)):
        if p.topic_id not in order:
            order.append(p.topic_id)
    if [t for t in order if t in cfg.sequence] != [t for t in cfg.sequence if t in order]:
        P.append(("info", "Timetable order differs from the topics order"))
    for d in range(cfg.days):
        brs = sched.day_breaks[d]
        if [b.kind for b in brs] == [b.kind for b in cfg.breaks]:
            for b, nb in zip(brs, cfg.breaks):
                bw = w[b.kind if b.kind in ("short", "lunch") else "short"]
                c = break_cost(bw, b.start, nb.start, b.minutes, nb.minutes)
                if c:
                    sched.items.append(Item(c, f"{lab[d]}: {b.name} at {fmt_hhmm(b.start)} for {b.minutes} min (published {fmt_hhmm(nb.start)}, {nb.minutes} min)"))
        else:
            P.append(("info", f"{lab[d]}: breaks differ in number or kind from day.json; no break cost computed"))
    return sched


def all_schedules(cfg, solver=None):
    out = []
    if cfg.timetable is not None:
        out.append(check_timetable(cfg))
    out.append(pack(cfg, flexible=False, solver=solver))
    out.append(pack(cfg, flexible=True, solver=solver))
    return out
