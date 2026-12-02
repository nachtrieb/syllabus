"""Command line entry point.

  python3 -m syllabus build [--config DIR] [--out FILE]   write the HTML schedule
  python3 -m syllabus check [--config DIR]                print a text summary of every mode
  python3 -m syllabus edit  [--config DIR]                curses editor for the config files
"""
import argparse
import os
import sys

from . import config, pack, render
from .safeio import safe_write

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build(config_dir, out_path):
    """Load, pack, render, write. Returns (schedules, out_path). Raises ConfigError."""
    cfg = config.load(config_dir)
    schedules = pack.all_schedules(cfg)
    text = render.render(cfg, schedules, source=os.path.relpath(config_dir))
    safe_write(out_path, text, make_backup=False)
    return cfg, schedules


def summary_lines(cfg, schedules):
    lines = []
    for s in schedules:
        fit = f"OVERFLOW {sum(m for _, m in s.overflow)} min" if s.overflow else "fits"
        errs = sum(p[0] == "error" for p in s.problems)
        lines.append(f"{s.title}: {fit}, badness {s.badness:g}, free {s.idle_minutes} min"
                     + (f", {errs} error(s)" if errs else ""))
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser(prog="syllabus")
    ap.add_argument("command", choices=["build", "check", "edit"])
    ap.add_argument("--config", default=os.path.join(HERE, "config"))
    ap.add_argument("--out", default=os.path.join(HERE, "out", "schedule.html"))
    a = ap.parse_args(argv)
    if a.command == "edit":
        from . import tui
        return tui.main(a.config, a.out)
    try:
        if a.command == "build":
            cfg, schedules = build(a.config, a.out)
            print(f"wrote {a.out}")
        else:
            cfg = config.load(a.config)
            schedules = pack.all_schedules(cfg)
    except config.ConfigError as e:
        print("Config errors:", file=sys.stderr)
        for err in e.errors:
            print("  " + err, file=sys.stderr)
        return 2
    for line in summary_lines(cfg, schedules):
        print(line)
    for w in cfg.warnings:
        print("warning: " + w)
    if a.command == "check":
        for s in schedules:
            print(f"\n== {s.title}")
            for p in s.problems:
                print(f"  [{p[0]}] {p[1]}")
            for i in s.items:
                print(f"  {i.cost:5g}  {i.text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
