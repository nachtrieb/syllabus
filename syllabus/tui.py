"""Curses editor for the syllabus config files.

Invocation:
  python3 -m syllabus edit [--config DIR] [--out FILE]

Picker screen (pick a file or an action)
  Up/Down   move              Enter   select
  Ctrl-V    build the HTML and open it in the browser
  Ctrl-X    quit

Table screen (topics.csv, sequence.csv, timetable.csv)
  Up/Down Left/Right  move           Enter   next line
  e         edit the cell (Left/Right, Home/End, Backspace, Delete; Enter keeps, Esc cancels)
  n         new row below            x       delete row (asks y/n)
  [ / ]     move row up / down
  Ctrl-T    save and stay            b       back to picker
  Ctrl-X    quit

Form screen (day.json: every scalar setting, one per line)
  Up/Down   move                     Enter   next line
  e         edit the value
  Ctrl-T    save and stay            b       back to picker
  Ctrl-X    quit

Edited values show green until saved. Leaving with unsaved edits asks y/n.
Saving keeps a timestamped UTC backup in <config>/.backups/, writes a temp file
and replaces the original; then the whole config is re-checked.
Structural changes to day.json (adding a break, an instructor) are made in a text editor.
"""
import csv
import io
import json
import os
import webbrowser

os.environ.setdefault("ESCDELAY", "25")
import curses  # noqa: E402

from . import config as cfgmod  # noqa: E402
from .safeio import safe_write  # noqa: E402

C_HEADER, C_LABEL, C_FIELD, C_FOCUS, C_PRIOR, C_STATUS, C_CHANGED, C_DIM, C_CAT = range(1, 10)
CTRL_T, CTRL_V, CTRL_X = 20, 22, 24
ESC = 27
QUIT = "quit"

TABLES = {
    "topics.csv": ["id", "name", "hours", "instructor"],
    "sequence.csv": ["topic_id"],
    "timetable.csv": ["day", "start", "end", "what"],
}


# ---------------------------------------------------------------- helpers

def clear_iexten():
    """macOS leaves IEXTEN on in cbreak mode, which eats Ctrl-V and Ctrl-O. Turn it off."""
    try:
        import termios
        a = termios.tcgetattr(0)
        a[3] &= ~termios.IEXTEN
        termios.tcsetattr(0, termios.TCSANOW, a)
    except Exception:
        pass


def init_colors():
    try:
        curses.start_color()
        curses.use_default_colors()
    except curses.error:
        return
    pairs = {
        C_HEADER: (curses.COLOR_CYAN, -1), C_LABEL: (curses.COLOR_WHITE, -1),
        C_FIELD: (curses.COLOR_WHITE, -1), C_FOCUS: (curses.COLOR_BLACK, curses.COLOR_CYAN),
        C_PRIOR: (curses.COLOR_YELLOW, -1), C_STATUS: (curses.COLOR_BLACK, curses.COLOR_WHITE),
        C_CHANGED: (curses.COLOR_GREEN, -1), C_DIM: (curses.COLOR_BLACK, -1),
        C_CAT: (curses.COLOR_CYAN, -1),
    }
    for k, (fg, bg) in pairs.items():
        try:
            curses.init_pair(k, fg, bg)
        except curses.error:
            pass


def cp(n):
    try:
        return curses.color_pair(n)
    except curses.error:
        return 0


def safe_addstr(win, y, x, text, attr=0):
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x >= w:
        return
    text = str(text)[: max(0, w - x - (1 if y == h - 1 else 0))]
    try:
        win.addstr(y, x, text, attr)
    except curses.error:
        pass


def draw_title(win, title, fname):
    h, w = win.getmaxyx()
    safe_addstr(win, 0, 0, f" {title}  [{fname}]".ljust(w), cp(C_HEADER) | curses.A_BOLD)


def draw_status(win, text, msg=""):
    h, w = win.getmaxyx()
    if msg:
        safe_addstr(win, h - 2, 0, (" " + msg)[:w].ljust(w), cp(C_PRIOR))
    safe_addstr(win, h - 1, 0, ("  " + text).ljust(w), cp(C_STATUS))


def confirm(win, question):
    """Centered y/n dialog. Returns True for y."""
    h, w = win.getmaxyx()
    lines = [question, "", "y = yes    n / Esc = no"]
    bw = min(w - 2, max(len(s) for s in lines) + 6)
    bh = len(lines) + 4
    y0, x0 = max(0, (h - bh) // 2), max(0, (w - bw) // 2)
    try:
        box = curses.newwin(bh, bw, y0, x0)
    except curses.error:
        return False
    box.bkgd(" ", cp(C_FOCUS))
    box.box()
    for i, s in enumerate(lines):
        safe_addstr(box, 2 + i, 3, s, cp(C_FOCUS) | (curses.A_BOLD if i == 0 else 0))
    box.refresh()
    while True:
        k = win.getch()
        if k in (ord("y"), ord("Y")):
            return True
        if k in (ord("n"), ord("N"), ESC):
            return False


def edit_line(win, y, x, width, initial):
    """Edit text in place. Returns the new text (Enter) or None (Esc)."""
    buf, pos, off = list(initial), len(initial), 0
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    try:
        while True:
            if pos < off:
                off = pos
            if pos >= off + width:
                off = pos - width + 1
            safe_addstr(win, y, x, "".join(buf[off:off + width]).ljust(width), cp(C_FOCUS))
            try:
                win.move(y, x + pos - off)
            except curses.error:
                pass
            k = win.get_wch()
            if k in ("\n", "\r") or k == curses.KEY_ENTER:
                return "".join(buf)
            if k == "\x1b":
                return None
            if k == curses.KEY_LEFT:
                pos = max(0, pos - 1)
            elif k == curses.KEY_RIGHT:
                pos = min(len(buf), pos + 1)
            elif k == curses.KEY_HOME:
                pos = 0
            elif k == curses.KEY_END:
                pos = len(buf)
            elif k in (curses.KEY_BACKSPACE, "\x7f", "\x08"):
                if pos > 0:
                    del buf[pos - 1]
                    pos -= 1
            elif k == curses.KEY_DC:
                if pos < len(buf):
                    del buf[pos]
            elif isinstance(k, str) and k.isprintable():
                buf.insert(pos, k)
                pos += 1
    finally:
        try:
            curses.curs_set(0)
        except curses.error:
            pass


def check_config(config_dir):
    try:
        c = cfgmod.load(config_dir)
        return "Config OK" + (f" ({len(c.warnings)} warning(s))" if c.warnings else "")
    except cfgmod.ConfigError as e:
        return f"{len(e.errors)} config error(s): {e.errors[0]}"


# ---------------------------------------------------------------- table screen

class Row:
    def __init__(self, values, orig):
        self.values = list(values)
        self.orig = list(orig) if orig is not None else None
        self.moved = False

    def dirty(self, i):
        return self.orig is None or self.moved or self.orig[i] != self.values[i]


def read_table(path, default_cols):
    if not os.path.exists(path):
        return list(default_cols), []
    with open(path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.reader(f)]
    if not rows:
        return list(default_cols), []
    cols = [c.strip() for c in rows[0]]
    body = []
    for r in rows[1:]:
        r = [c.strip() for c in r] + [""] * (len(cols) - len(r))
        if any(r):
            body.append(Row(r[:len(cols)], r[:len(cols)]))
    return cols, body


def table_text(cols, rows):
    s = io.StringIO()
    w = csv.writer(s, lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        w.writerow(r.values)
    return s.getvalue()


def table_info(config_dir, fname, rows, cols):
    """Read-only helper column: topic names, hours, cumulative hours."""
    try:
        _, trows = read_table(os.path.join(config_dir, "topics.csv"), TABLES["topics.csv"])
        topics = {r.values[0]: r.values for r in trows}
    except Exception:
        topics = {}
    out, acc = [], 0.0
    for r in rows:
        if fname == "sequence.csv":
            t = topics.get(r.values[0])
            if t is None:
                out.append("?? unknown topic")
                continue
            try:
                acc += float(t[2])
            except ValueError:
                pass
            out.append(f"{t[1]}  ({t[2]} h, {t[3]})  cum {acc:g} h")
        elif fname == "timetable.csv" and "what" in cols:
            what = r.values[cols.index("what")]
            out.append(topics[what][1] if what in topics else "")
        elif fname == "topics.csv":
            out.append("")
    return out


def table_screen(stdscr, config_dir, fname):
    clear_iexten()
    curses.curs_set(0)
    init_colors()
    path = os.path.join(config_dir, fname)
    cols, rows = read_table(path, TABLES[fname])
    struct_dirty = False
    cy, cx, top, msg = 0, 0, 0, ""
    status = "↑↓←→ move | Enter next line | e edit | n new | x delete | [ ] move row | Ctrl-T save | b back | Ctrl-X quit"

    def dirty():
        return struct_dirty or any(r.dirty(i) for r in rows for i in range(len(cols)))

    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus: " + fname.split(".")[0], fname)
        widths = [max([len(c)] + [len(r.values[i]) for r in rows]) + 2 for i, c in enumerate(cols)]
        widths = [min(max(wd, 6), 32) for wd in widths]
        x = 5
        safe_addstr(stdscr, 1, 0, f"{len(rows):>3} ", cp(C_PRIOR))
        for i, c in enumerate(cols):
            safe_addstr(stdscr, 1, x, c, cp(C_PRIOR) | curses.A_BOLD)
            x += widths[i]
        info_x = x + 1
        safe_addstr(stdscr, 1, info_x, "(info)" if fname != "topics.csv" else "", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        body_h = max(1, h - 5)
        if rows:
            cy = max(0, min(cy, len(rows) - 1))
        if cy < top:
            top = cy
        if cy >= top + body_h:
            top = cy - body_h + 1
        info = table_info(config_dir, fname, rows, cols)
        for k in range(body_h):
            ri = top + k
            if ri >= len(rows):
                break
            y, r = 3 + k, rows[ri]
            safe_addstr(stdscr, y, 0, f"{ri + 1:>3} ", cp(C_LABEL) | (curses.A_BOLD if ri == cy else 0))
            x = 5
            for i in range(len(cols)):
                v = r.values[i][: widths[i] - 1]
                if ri == cy and i == cx:
                    attr = cp(C_FOCUS)
                elif r.dirty(i):
                    attr = cp(C_CHANGED) | curses.A_BOLD
                else:
                    attr = cp(C_FIELD)
                safe_addstr(stdscr, y, x, v.ljust(widths[i] - 1), attr)
                x += widths[i]
            if ri < len(info):
                warn = info[ri].startswith("??")
                safe_addstr(stdscr, y, info_x, info[ri], cp(C_PRIOR) if warn else cp(C_CAT))
        if not rows:
            safe_addstr(stdscr, 3, 5, "(empty: press n to add a row)", cp(C_DIM) | curses.A_BOLD)
        draw_status(stdscr, status, msg)
        stdscr.refresh()
        msg = ""
        k = stdscr.getch()
        if k == curses.KEY_UP:
            cy = max(0, cy - 1)
        elif k in (curses.KEY_DOWN, 10, 13, curses.KEY_ENTER):
            cy = min(max(0, len(rows) - 1), cy + 1)
        elif k == curses.KEY_LEFT:
            cx = max(0, cx - 1)
        elif k == curses.KEY_RIGHT:
            cx = min(len(cols) - 1, cx + 1)
        elif k == curses.KEY_PPAGE:
            cy = max(0, cy - body_h)
        elif k == curses.KEY_NPAGE:
            cy = min(max(0, len(rows) - 1), cy + body_h)
        elif k == ord("e") and rows:
            xx = 5 + sum(widths[:cx])
            new = edit_line(stdscr, 3 + cy - top, xx, max(widths[cx] - 1, 20), rows[cy].values[cx])
            if new is not None:
                rows[cy].values[cx] = new.strip()
        elif k == ord("n"):
            at = cy + 1 if rows else 0
            rows.insert(at, Row([""] * len(cols), None))
            cy, cx = at, 0
            struct_dirty = True
        elif k == ord("x") and rows:
            if confirm(stdscr, f"Delete row {cy + 1} ({', '.join(rows[cy].values)})?"):
                del rows[cy]
                struct_dirty = True
        elif k in (ord("["), ord("]")) and rows:
            j = cy - 1 if k == ord("[") else cy + 1
            if 0 <= j < len(rows):
                rows[cy], rows[j] = rows[j], rows[cy]
                rows[cy].moved = rows[j].moved = True
                cy = j
                struct_dirty = True
        elif k == CTRL_T:
            bak = safe_write(path, table_text(cols, rows))
            for r in rows:
                r.orig, r.moved = list(r.values), False
            struct_dirty = False
            msg = "Saved" + (f" (backup {os.path.basename(bak)})" if bak else "") + ". " + check_config(config_dir)
        elif k == ord("b"):
            if not dirty() or confirm(stdscr, "Unsaved changes. Discard them?"):
                return None
        elif k == CTRL_X:
            if not dirty() or confirm(stdscr, "Unsaved changes. Discard them and quit?"):
                return QUIT
        elif k == curses.KEY_RESIZE:
            pass


# ---------------------------------------------------------------- form screen (day.json)

def flatten(obj, prefix=""):
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += flatten(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += flatten(v, f"{prefix}[{i}]")
    else:
        out.append((prefix, obj))
    return out


def set_path(obj, path, value):
    import re
    parts = re.findall(r"[^.\[\]]+|\[\d+\]", path)
    cur = obj
    for p in parts[:-1]:
        cur = cur[int(p[1:-1])] if p.startswith("[") else cur[p]
    last = parts[-1]
    if last.startswith("["):
        cur[int(last[1:-1])] = value
    else:
        cur[last] = value


def convert(text, like):
    """Parse text into the type of the original value. Raises ValueError."""
    if isinstance(like, bool):
        if text.lower() in ("true", "yes", "1"):
            return True
        if text.lower() in ("false", "no", "0"):
            return False
        raise ValueError("expected true or false")
    if isinstance(like, int):
        return int(text)
    if isinstance(like, float):
        return float(text)
    return text


def form_screen(stdscr, config_dir):
    clear_iexten()
    curses.curs_set(0)
    init_colors()
    path = os.path.join(config_dir, "day.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    fields = flatten(data)
    values = [str(v).lower() if isinstance(v, bool) else str(v) for _, v in fields]
    saved = list(values)
    cy, top, msg = 0, 0, ""
    status = "↑↓ move | Enter next line | e edit | Ctrl-T save | b back | Ctrl-X quit"
    lw = min(40, max(len(p) for p, _ in fields) + 2)

    def dirty():
        return values != saved

    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus: day settings", "day.json")
        safe_addstr(stdscr, 1, 0, f"{len(fields)} settings", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        body_h = max(1, h - 5)
        if cy < top:
            top = cy
        if cy >= top + body_h:
            top = cy - body_h + 1
        for k in range(body_h):
            i = top + k
            if i >= len(fields):
                break
            y = 3 + k
            p = fields[i][0]
            head = p.split(".")[0].split("[")[0]
            safe_addstr(stdscr, y, 1, p, (cp(C_CAT) if "." in p or "[" in p else cp(C_LABEL)) | (curses.A_BOLD if i == cy else 0))
            attr = cp(C_FOCUS) if i == cy else (cp(C_CHANGED) | curses.A_BOLD if values[i] != saved[i] else cp(C_FIELD))
            safe_addstr(stdscr, y, lw + 1, values[i].ljust(16), attr)
            del head
        draw_status(stdscr, status, msg)
        stdscr.refresh()
        msg = ""
        k = stdscr.getch()
        if k == curses.KEY_UP:
            cy = max(0, cy - 1)
        elif k in (curses.KEY_DOWN, 10, 13, curses.KEY_ENTER):
            cy = min(len(fields) - 1, cy + 1)
        elif k == curses.KEY_PPAGE:
            cy = max(0, cy - body_h)
        elif k == curses.KEY_NPAGE:
            cy = min(len(fields) - 1, cy + body_h)
        elif k == ord("e"):
            new = edit_line(stdscr, 3 + cy - top, lw + 1, max(16, w - lw - 3), values[cy])
            if new is not None:
                try:
                    convert(new.strip(), fields[cy][1])
                    values[cy] = new.strip()
                except ValueError as e:
                    msg = f"Not changed: {fields[cy][0]}: {e}"
        elif k == CTRL_T:
            for (p, like), v in zip(fields, values):
                set_path(data, p, convert(v, like))
            bak = safe_write(path, json.dumps(data, indent=2) + "\n")
            saved = list(values)
            msg = "Saved" + (f" (backup {os.path.basename(bak)})" if bak else "") + ". " + check_config(config_dir)
        elif k == ord("b"):
            if not dirty() or confirm(stdscr, "Unsaved changes. Discard them?"):
                return None
        elif k == CTRL_X:
            if not dirty() or confirm(stdscr, "Unsaved changes. Discard them and quit?"):
                return QUIT


# ---------------------------------------------------------------- picker

ITEMS = [
    ("Day settings", "day.json"),
    ("Topics", "topics.csv"),
    ("Sequence", "sequence.csv"),
    ("Timetable (strict-timetable mode)", "timetable.csv"),
    ("Build HTML", None),
]


def do_build(config_dir, out_path, view=False):
    from .__main__ import build, summary_lines
    try:
        cfg, schedules = build(config_dir, out_path)
    except cfgmod.ConfigError as e:
        return [f"{len(e.errors)} config error(s); HTML not written:"] + e.errors[:8]
    lines = [f"Wrote {out_path}"] + summary_lines(cfg, schedules)
    if view:
        try:
            webbrowser.open("file://" + os.path.abspath(out_path))
        except Exception as e:
            lines.append(f"Could not open a browser: {e}")
    return lines


def picker(stdscr, config_dir, out_path, state):
    clear_iexten()
    curses.curs_set(0)
    init_colors()
    cy = state.get("cy", 0)
    status = "↑↓ move | Enter select | Ctrl-V build & view | Ctrl-X quit"
    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus", os.path.basename(os.path.abspath(config_dir)))
        safe_addstr(stdscr, 1, 0, f"{len(ITEMS)} items", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        for i, (label, fname) in enumerate(ITEMS):
            exists = fname is None or os.path.exists(os.path.join(config_dir, fname))
            text = f"  {label:<36} {fname or ''}" + ("" if exists else "  (none yet)")
            safe_addstr(stdscr, 3 + i, 0, text.ljust(w), curses.A_REVERSE if i == cy else cp(C_LABEL))
        y = 4 + len(ITEMS)
        lines = state.get("result") or [check_config(config_dir)]
        for j, line in enumerate(lines):
            safe_addstr(stdscr, y + j, 2, line, cp(C_PRIOR) if j else cp(C_HEADER))
        draw_status(stdscr, status)
        stdscr.refresh()
        k = stdscr.getch()
        if k == curses.KEY_UP:
            cy = max(0, cy - 1)
        elif k == curses.KEY_DOWN:
            cy = min(len(ITEMS) - 1, cy + 1)
        elif k in (10, 13, curses.KEY_ENTER):
            state["cy"] = cy
            if ITEMS[cy][1] is None:
                state["result"] = do_build(config_dir, out_path)
            else:
                state["result"] = None
                return ITEMS[cy][1]
        elif k == CTRL_V:
            state["cy"] = cy
            state["result"] = do_build(config_dir, out_path, view=True)
        elif k == CTRL_X:
            return QUIT


def fallback(config_dir, out_path):
    """Plain input() picker for when curses cannot start."""
    print("curses is unavailable; plain menu. Edit files in config/ with a text editor.")
    while True:
        print("\n  1  build HTML\n  2  build HTML and open it\n  3  check config\n  q  quit")
        a = input("> ").strip().lower()
        if a == "q":
            return 0
        if a in ("1", "2"):
            print("\n".join(do_build(config_dir, out_path, view=a == "2")))
        elif a == "3":
            print(check_config(config_dir))


def main(config_dir, out_path):
    state = {}
    try:
        while True:
            choice = curses.wrapper(picker, config_dir, out_path, state)
            if choice == QUIT:
                return 0
            if choice == "day.json":
                r = curses.wrapper(form_screen, config_dir)
            else:
                r = curses.wrapper(table_screen, config_dir, choice)
            if r == QUIT:
                return 0
    except curses.error:
        return fallback(config_dir, out_path)
