"""Command line entry point.

  python3 -m syllabus build [--config DIR] [--out FILE]   write the HTML schedule
  python3 -m syllabus check [--config DIR]                print a text summary of every mode
  --solver dp|cvxpy   override day.json "solver" (cvxpy: the shortest path as an LP)
  python3 -m syllabus edit  [--config DIR]                curses editor for the config files
"""
import argparse
import os
import sys

from . import config, pack, render
from .report import report_lines, summary_lines  # noqa: F401  (summary_lines used by tui)
from .safeio import safe_write

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build(config_dir, out_path, solver=None):
    """Load, pack, render, write. Returns (cfg, schedules). Raises ConfigError."""
    cfg = config.load(config_dir)
    schedules = pack.all_schedules(cfg, solver)
    text = render.render(cfg, schedules, source=os.path.relpath(config_dir))
    safe_write(out_path, text, make_backup=False)
    return cfg, schedules


def main(argv=None):
    ap = argparse.ArgumentParser(prog="syllabus")
    ap.add_argument("command", choices=["build", "check", "edit"])
    ap.add_argument("--config", default=os.path.join(HERE, "config"))
    ap.add_argument("--out", default=os.path.join(HERE, "out", "schedule.html"))
    ap.add_argument("--solver", choices=["dp", "cvxpy"], default=None)
    a = ap.parse_args(argv)
    if a.command == "edit":
        from . import tui
        return tui.main(a.config, a.out)
    try:
        if a.command == "build":
            cfg, schedules = build(a.config, a.out, a.solver)
            print(f"wrote {a.out}")
        else:
            cfg = config.load(a.config)
            schedules = pack.all_schedules(cfg, a.solver)
    except config.ConfigError as e:
        print("Config errors:", file=sys.stderr)
        for err in e.errors:
            print("  " + err, file=sys.stderr)
        return 2
    lines = report_lines(cfg, schedules)
    if a.command == "build":
        lines = summary_lines(cfg, schedules)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
