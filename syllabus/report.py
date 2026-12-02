"""Text report of every mode: fit, badness breakdown, checks, and the sequence."""
from .config import fmt_dur, fmt_hhmm


def summary_lines(cfg, schedules):
    lines = []
    for s in schedules:
        fit = f"OVERFLOW {sum(m for _, m in s.overflow)} min" if s.overflow else "fits"
        errs = sum(p[0] == "error" for p in s.problems)
        lines.append(f"{s.title}: {fit}, badness {s.badness:g}, free {s.idle_minutes} min"
                     + (f", {errs} error(s)" if errs else ""))
    return lines


def who(cfg, keys):
    keys = list(keys)
    if len(keys) > 1 and set(keys) == set(cfg.teaching):
        return "both" if len(keys) == 2 else "all"
    return "+".join(keys)


def report_lines(cfg, schedules):
    out = summary_lines(cfg, schedules)
    for w in cfg.warnings:
        out.append("warning: " + w)
    idle = [cfg.instructors[k].get("name", k) for k in cfg.instructors if k not in cfg.teaching]
    out.append("Teaching: " + ", ".join(cfg.instructors[k].get("name", k) for k in cfg.teaching)
               + (f"   (on the roster, not teaching: {', '.join(idle)})" if idle else ""))
    for s in schedules:
        out += ["", f"== {s.title}  (badness {s.badness:g})"]
        if s.solver_note:
            out.append(f"  solver: {s.solver_note}")
        for sev, text in s.problems:
            out.append(f"  [{sev}] {text}")
        for tid, m in s.overflow:
            out.append(f"  [not placed] {cfg.topics[tid].name}: {m} min")
        for i in s.items:
            out.append(f"  {i.cost:6.2f}  {i.text}")
        if not s.items:
            out.append("  no badness")
        for d in range(cfg.days):
            brs = ", ".join(f"{b.name} {fmt_hhmm(b.start)}-{fmt_hhmm(b.end)}" for b in s.day_breaks[d])
            out.append(f"  {cfg.day_labels[d]} breaks: {brs}")
    out += ["", "== Sequence", f"  {'#':>2}  {'id':<6} {'topic':<28} {'h:mm':>5}  {'who':<8} {'cum':>6}"]
    acc = 0
    for n, t in enumerate(cfg.seq_topics, 1):
        acc += t.minutes
        out.append(f"  {n:>2}  {t.id:<6} {t.name[:28]:<28} {fmt_dur(t.minutes):>5}  {who(cfg, t.instructors):<8} {fmt_dur(acc):>6}")
    return out
