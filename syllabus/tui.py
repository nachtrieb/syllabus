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
  Space     toggle an instructor column (topics; e does the same there)
  n         new row below            x       delete row (asks y/n)
  [ / ]     move row up / down
  Ctrl-T    save and stay            b       back to picker
  Ctrl-X    quit

Form screen (day.json: every scalar setting, one per line)
  Up/Down   move                     Enter   next line
  e         edit the value
  +         add a day (after the day label under the cursor, else at the end)
  -         remove the day under the cursor (asks y/n)
  n         add an instructor to the roster
  x         remove the instructor under the cursor (asks y/n)
  Ctrl-T    save and stay            b       back to picker
  Ctrl-X    quit

Results screen (badness, checks and the sequence for every mode)
  Up/Down PgUp/PgDn  scroll          b       back to picker
  Ctrl-X    quit

Edited values show green until saved. Leaving with unsaved edits asks y/n.
Saving keeps a timestamped UTC backup in <config>/.backups/, writes a temp file
and replaces the original; then the whole config is re-checked.
Adding or removing breaks in day.json is done in a text editor.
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
    "topics.csv": ["id", "name", "hours", "instructors"],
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


def wrap_status(text, width):
    """Split 'a | b | c' into lines no wider than width, breaking only between items."""
    lines, cur = [], ""
    for item in text.split(" | "):
        cand = item if not cur else cur + " | " + item
        if cur and len(cand) + 2 > width:
            lines.append(cur)
            cur = item
        else:
            cur = cand
    lines.append(cur)
    return lines


def status_height(win, text):
    return len(wrap_status(text, win.getmaxyx()[1])) + 1  # +1 for the message line


def draw_status(win, text, msg=""):
    """Status bar at the bottom, word-wrapped; message line above it."""
    h, w = win.getmaxyx()
    lines = wrap_status(text, w)
    y0 = h - len(lines)
    if msg:
        safe_addstr(win, y0 - 1, 0, (" " + msg)[:w].ljust(w), cp(C_PRIOR))
    for i, line in enumerate(lines):
        safe_addstr(win, y0 + i, 0, ("  " + line).ljust(w), cp(C_STATUS))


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


def read_key(win):
    """Like get_wch, but also works where curses was built without wide-char support
    (e.g. some pyenv builds on macOS): falls back to getch and decodes UTF-8 by hand."""
    if hasattr(win, "get_wch"):
        return win.get_wch()
    k = win.getch()
    if k < 0 or k > 255:
        return k  # special key (KEY_LEFT etc.)
    if k < 0x80:
        return chr(k)
    n = 1 if k >> 5 == 0b110 else 2 if k >> 4 == 0b1110 else 3 if k >> 3 == 0b11110 else 0
    data = bytes([k] + [win.getch() & 0xFF for _ in range(n)])
    return data.decode("utf-8", "replace")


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
            k = read_key(win)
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

TOGGLE_ON = "x"


class Row:
    def __init__(self, values, orig, extra=()):
        self.values = list(values)
        self.orig = list(orig) if orig is not None else None
        self.moved = False
        self.extra = list(extra)  # topics: instructor keys not defined in day.json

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


def instructor_keys(config_dir):
    try:
        with open(os.path.join(config_dir, "day.json"), encoding="utf-8") as f:
            ins = json.load(f).get("instructors", {})
        return [k for k in ins if k != "both"]
    except (OSError, ValueError):
        return []


def instructor_names(config_dir):
    """key -> display name from the day.json roster."""
    try:
        with open(os.path.join(config_dir, "day.json"), encoding="utf-8") as f:
            ins = json.load(f).get("instructors", {})
        return {k: (v.get("name") or k) for k, v in ins.items() if k != "both"}
    except (OSError, ValueError, AttributeError):
        return {}


def wrap_heading(text, width):
    """Word-wrap a column heading to width; split words longer than width."""
    width = max(1, width)
    lines, cur = [], ""
    for word in text.split():
        while len(word) > width:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:width])
            word = word[width:]
        cand = word if not cur else cur + " " + word
        if len(cand) > width:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur or not lines:
        lines.append(cur)
    return lines


def column_layout(headings, natural, kinds, avail):
    """Column widths (incl. 1-space gap) and wrapped heading lines.

    kinds[i] is "text", "num" or "mark". Text and number columns keep their natural
    width (<= 32). Mark columns (instructor toggles) are as wide as their heading up
    to 14, and shrink to 4 when the screen is narrow; headings that do not fit wrap."""
    widths = []
    for i, h in enumerate(headings):
        if kinds[i] == "mark":
            widths.append(max(4, min(len(h) + 2, 14)))
        else:
            widths.append(min(max(natural[i], 6), 32))
    marks = [i for i, k in enumerate(kinds) if k == "mark"]
    over = sum(widths) - avail
    while over > 0 and any(widths[i] > 4 for i in marks):
        for i in marks:
            if over > 0 and widths[i] > 4:
                widths[i] -= 1
                over -= 1
    lines = [wrap_heading(h, widths[i] - 1) for i, h in enumerate(headings)]
    return widths, lines


def computed_columns(config_dir, fname, rows):
    """Read-only columns shown after the editable ones: (headings, kinds, values per row).

    sequence.csv: topic, one mark column per instructor involved in the sequence,
    hours, cumulative hours (two decimals, so the points line up).
    timetable.csv: topic name."""
    if fname not in ("sequence.csv", "timetable.csv"):
        return [], [], [[] for _ in rows]
    try:
        tcols, trows = read_table(os.path.join(config_dir, "topics.csv"), TABLES["topics.csv"])
        topics = {r.values[0]: dict(zip(tcols, r.values)) for r in trows}
    except Exception:
        topics = {}
    if fname == "timetable.csv":
        return ["topic"], ["text"], [[topics.get(r.values[-1], {}).get("name", "")] for r in rows]
    roster = instructor_keys(config_dir)
    names = instructor_names(config_dir)
    # only instructors involved in this sequence (roster order); updates as rows change
    involved = set()
    for r in rows:
        t = topics.get(r.values[0])
        if t:
            involved.update(cfgmod.parse_instructors(t.get("instructors", t.get("instructor", "")), roster))
    keys = [k for k in roster if k in involved]
    heads = ["topic"] + [names.get(k, k) for k in keys] + ["hours", "cum h"]
    kinds = ["text"] + ["mark"] * len(keys) + ["num", "num"]
    out, acc = [], 0.0
    for r in rows:
        t = topics.get(r.values[0])
        if t is None:
            out.append(["?? unknown topic"] + [""] * len(keys) + ["", ""])
            continue
        try:
            hrs = float(t.get("hours", 0))
        except ValueError:
            hrs = 0.0
        acc += hrs
        who = cfgmod.parse_instructors(t.get("instructors", t.get("instructor", "")), keys)
        # two decimals so the decimal points line up when right-aligned
        out.append([t.get("name", "")] + [TOGGLE_ON if k in who else "" for k in keys] + [f"{hrs:.2f}", f"{acc:.2f}"])
    return heads, kinds, out


def topics_to_view(cols, rows, keys):
    """Storage (id,name,hours,instructors) -> view (id,name,hours,<one toggle column per instructor>)."""
    src = "instructors" if "instructors" in cols else ("instructor" if "instructor" in cols else None)
    base = [c for c in cols if c not in ("instructors", "instructor")]
    out = []
    for r in rows:
        d = dict(zip(cols, r.values))
        have = cfgmod.parse_instructors(d.get(src, "") if src else "", keys)
        vals = [d.get(c, "") for c in base] + [TOGGLE_ON if k in have else "" for k in keys]
        out.append(Row(vals, vals, extra=[k for k in have if k not in keys]))
    return base + list(keys), out


def topics_from_view(view_cols, rows, keys):
    base = view_cols[: len(view_cols) - len(keys)]
    cols = base + ["instructors"]
    out = []
    for r in rows:
        on = [k for k, v in zip(keys, r.values[len(base):]) if v == TOGGLE_ON] + r.extra
        out.append(Row(r.values[: len(base)] + [";".join(on)], None))
    return cols, out


def capacity_minutes(config_dir):
    """Nominal teaching minutes over all days, or None if day.json does not load."""
    try:
        with open(os.path.join(config_dir, "day.json"), encoding="utf-8") as f:
            day = json.load(f)
        length = cfgmod.parse_hhmm(day["day_end"]) - cfgmod.parse_hhmm(day["day_start"])
        brk = sum(int(b["minutes"]) for b in day.get("breaks", []))
        return day.get("days", 2) * (length - brk)
    except Exception:
        return None


def table_info(config_dir, fname, rows, cols):
    """Read-only helper column: topic names, hours, cumulative hours."""
    try:
        tcols, trows = read_table(os.path.join(config_dir, "topics.csv"), TABLES["topics.csv"])
        topics = {r.values[0]: dict(zip(tcols, r.values)) for r in trows}
    except Exception:
        topics = {}
    out, acc = [], 0.0
    for r in rows:
        if fname in ("sequence.csv", "timetable.csv"):
            out.append("")
            continue
        if fname == "sequence.csv":
            t = topics.get(r.values[0])
            if t is None:
                out.append("?? unknown topic")
                continue
            try:
                acc += float(t.get("hours", 0))
            except ValueError:
                pass
            who = t.get("instructors", t.get("instructor", ""))
            out.append(f"{t.get('name', '')}  ({t.get('hours', '')} h, {who})  cum {acc:g} h")
        elif fname == "timetable.csv" and "what" in cols:
            what = r.values[cols.index("what")]
            out.append(topics[what].get("name", "") if what in topics else "")
        elif fname == "topics.csv":
            out.append(("?? unknown instructor " + ",".join(r.extra)) if r.extra else
                       ("?? no instructor" if not any(v == TOGGLE_ON for v in r.values[3:]) else ""))
    return out


def topics_total_line(rows, config_dir):
    total = 0.0
    for r in rows:
        try:
            total += float(r.values[2])
        except (ValueError, IndexError):
            pass
    cap = capacity_minutes(config_dir)
    text = f"{len(rows)} topics, {total:g} h total"
    if cap:
        text += f"; room for {cap / 60:g} h at nominal breaks"
    return text


def table_screen(stdscr, config_dir, fname):
    clear_iexten()
    curses.curs_set(0)
    stdscr.clear()  # full repaint: a new wrapper does not know what the last screen left
    init_colors()
    path = os.path.join(config_dir, fname)
    cols, rows = read_table(path, TABLES[fname])
    keys = []
    if fname == "topics.csv":
        keys = instructor_keys(config_dir)
        cols, rows = topics_to_view(cols, rows, keys)
    names = instructor_names(config_dir)
    headings = [names.get(c, c) if i >= len(cols) - len(keys) else c for i, c in enumerate(cols)]
    ntoggle = len(keys)
    first_toggle = len(cols) - ntoggle
    struct_dirty = False
    cy, cx, top, msg = 0, 0, 0, ""
    status = ("↑↓←→ move | Enter next line | e edit" + (" | Space toggle instructor" if ntoggle else "")
              + " | n new | x delete | [ ] move row | Ctrl-T save | b back | Ctrl-X quit")

    def dirty():
        return struct_dirty or any(r.dirty(i) for r in rows for i in range(len(cols)))

    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus: " + fname.split(".")[0], fname)
        c_heads, c_kinds, c_vals = computed_columns(config_dir, fname, rows)
        all_heads = headings + c_heads
        kinds = ["mark" if i >= first_toggle else "text" for i in range(len(cols))] + c_kinds
        natural = [max([len(c)] + [len(r.values[i]) for r in rows]) + 2 for i, c in enumerate(cols)]
        natural += [max([len(c)] + [len(v[j]) for v in c_vals]) + 2 for j, c in enumerate(c_heads)]
        widths, head_lines = column_layout(all_heads, natural, kinds, w - 6)
        nhead = max(len(hl) for hl in head_lines)
        if fname == "topics.csv":
            count = topics_total_line(rows, config_dir)
        elif fname == "sequence.csv":
            cap = capacity_minutes(config_dir)
            total = c_vals[-1][-1] if c_vals and c_vals[-1] and c_vals[-1][-1] else "0"
            count = f"{len(rows)} topics in sequence, {float(total):g} h" + (f"; room for {cap / 60:g} h at nominal breaks" if cap else "")
        else:
            count = f"{len(rows)} rows"
        safe_addstr(stdscr, 1, 0, " " + count, cp(C_PRIOR))
        x = 5
        for i in range(len(all_heads)):
            hl = head_lines[i]
            for j, line in enumerate(hl):  # bottom-align so short headings sit on the rule
                if kinds[i] == "num":
                    line = line.rjust(widths[i] - 1)
                safe_addstr(stdscr, 2 + nhead - len(hl) + j, x, line,
                            cp(C_PRIOR) | (curses.A_BOLD if i < len(cols) else 0))
            if i == len(cols) - 1 and c_heads:
                x += 1  # small gap between editable and read-only columns
            x += widths[i]
        info_x = x + 1
        safe_addstr(stdscr, 2 + nhead, 0, "─" * w, cp(C_PRIOR))
        y0 = 3 + nhead
        body_h = max(1, h - y0 - status_height(stdscr, status))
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
            y, r = y0 + k, rows[ri]
            safe_addstr(stdscr, y, 0, f"{ri + 1:>3} ", cp(C_LABEL) | (curses.A_BOLD if ri == cy else 0))
            x = 5
            for i in range(len(cols)):
                v = r.values[i][: widths[i] - 1]
                if i >= first_toggle:
                    v = ("■" if r.values[i] == TOGGLE_ON else "·").center(widths[i] - 1)
                if ri == cy and i == cx:
                    attr = cp(C_FOCUS)
                elif r.dirty(i):
                    attr = cp(C_CHANGED) | curses.A_BOLD
                else:
                    attr = cp(C_FIELD)
                safe_addstr(stdscr, y, x, v.ljust(widths[i] - 1), attr)
                x += widths[i]
            if c_heads:
                x += 1
                for j, v in enumerate(c_vals[ri]):
                    i = len(cols) + j
                    wd = widths[i] - 1
                    if kinds[i] == "mark":
                        v = ("■" if v == TOGGLE_ON else "·").center(wd)
                    elif kinds[i] == "num":
                        v = v.rjust(wd)
                    attr = cp(C_PRIOR) if v.startswith("??") else cp(C_CAT)
                    safe_addstr(stdscr, y, x, v[:wd].ljust(wd), attr)
                    x += widths[i]
            if ri < len(info) and info[ri]:
                warn = info[ri].startswith("??")
                safe_addstr(stdscr, y, info_x, info[ri], cp(C_PRIOR) if warn else cp(C_CAT))
        if not rows:
            safe_addstr(stdscr, y0, 5, "(empty: press n to add a row)", cp(C_DIM) | curses.A_BOLD)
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
        elif k in (ord("e"), ord(" ")) and rows and cx >= first_toggle:
            rows[cy].values[cx] = "" if rows[cy].values[cx] == TOGGLE_ON else TOGGLE_ON
        elif k == ord("e") and rows:
            xx = 5 + sum(widths[:cx])
            new = edit_line(stdscr, y0 + cy - top, xx, max(widths[cx] - 1, 20), rows[cy].values[cx])
            if new is not None:
                rows[cy].values[cx] = new.strip()
        elif k == ord("n"):
            at = cy + 1 if rows else 0
            rows.insert(at, Row([""] * len(cols), None))
            cy, cx = at, 0
            struct_dirty = True
        elif k == ord("x") and rows:
            if confirm(stdscr, f"Delete row {cy + 1} ({', '.join(v for v in rows[cy].values[:first_toggle] if v)})?"):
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
            out_cols, out_rows = (topics_from_view(cols, rows, keys) if fname == "topics.csv" else (cols, rows))
            bak = safe_write(path, table_text(out_cols, out_rows))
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


def _parts(path):
    import re
    return re.findall(r"[^.\[\]]+|\[\d+\]", path)


def set_path(obj, path, value):
    parts = _parts(path)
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


def show(v):
    return str(v).lower() if isinstance(v, bool) else str(v)


def add_instructor(data, key=None):
    """Add an instructor to the day.json roster. Returns the key. (Colours come from the palette.)"""
    ins = data.setdefault("instructors", {})
    ins.pop("both", None)
    if not key:
        key = next(chr(c) for c in range(ord("A"), ord("Z") + 1) if chr(c) not in ins)
    if key in ins:
        raise ValueError(f"instructor {key} already exists")
    ins[key] = {"name": f"Instructor {key}"}
    return key


def add_day(data, after=None):
    """Insert a day label after index `after` (default: at the end). Returns its index."""
    labels = data.setdefault("day_labels", [])
    i = len(labels) if after is None else after + 1
    labels.insert(i, f"Day {len(labels) + 1}")
    data.pop("days", None)  # the number of days is len(day_labels)
    return i


def timetable_note(config_dir, day_index):
    """Warning text if timetable.csv uses this day (rows are numbered by day)."""
    try:
        _, rows = read_table(os.path.join(config_dir, "timetable.csv"), TABLES["timetable.csv"])
    except OSError:
        return ""
    n = sum(1 for r in rows if r.values and r.values[0] == str(day_index + 1))
    return f" timetable.csv has {n} row(s) on it; later days renumber." if n else ""


def topics_using(config_dir, key):
    try:
        cols, rows = read_table(os.path.join(config_dir, "topics.csv"), TABLES["topics.csv"])
    except OSError:
        return []
    keys = instructor_keys(config_dir)
    _, view = topics_to_view(cols, rows, keys)
    i = keys.index(key) + 3 if key in keys else None
    return [r.values[0] for r in view if i is not None and r.values[i] == TOGGLE_ON]


def form_screen(stdscr, config_dir):
    clear_iexten()
    curses.curs_set(0)
    stdscr.clear()  # full repaint: a new wrapper does not know what the last screen left
    init_colors()
    path = os.path.join(config_dir, "day.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    saved = {p: show(v) for p, v in flatten(data)}
    cy, top, msg = 0, 0, ""
    if "days" in data:  # older files: the day count is now len(day_labels)
        n = data.pop("days")
        labels = data.setdefault("day_labels", [])
        while isinstance(n, int) and len(labels) < n:
            labels.append(f"Day {len(labels) + 1}")
        msg = "'days' is now the number of day_labels; removed it (unsaved)."
    status = "↑↓ move | Enter next line | e edit | + add day | - remove day | n add instructor | x remove instructor | Ctrl-T save | b back | Ctrl-X quit"

    def dirty():
        return {p: show(v) for p, v in flatten(data)} != saved

    while True:
        fields = flatten(data)
        lw = min(40, max(len(p) for p, _ in fields) + 2)
        cy = max(0, min(cy, len(fields) - 1))
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus: day settings", "day.json")
        safe_addstr(stdscr, 1, 0, f" {len(fields)} settings, {len(data.get('day_labels', []))} days, {len([k for k in data.get('instructors', {}) if k != 'both'])} instructors", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        body_h = max(1, h - 3 - status_height(stdscr, status))
        if cy < top:
            top = cy
        if cy >= top + body_h:
            top = cy - body_h + 1
        for k in range(body_h):
            i = top + k
            if i >= len(fields):
                break
            y = 3 + k
            p, v = fields[i]
            safe_addstr(stdscr, y, 1, p, (cp(C_CAT) if "." in p or "[" in p else cp(C_LABEL)) | (curses.A_BOLD if i == cy else 0))
            changed = saved.get(p) != show(v)
            attr = cp(C_FOCUS) if i == cy else (cp(C_CHANGED) | curses.A_BOLD if changed else cp(C_FIELD))
            safe_addstr(stdscr, y, lw + 1, show(v).ljust(16), attr)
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
            p, v = fields[cy]
            new = edit_line(stdscr, 3 + cy - top, lw + 1, max(16, w - lw - 3), show(v))
            if new is not None:
                try:
                    set_path(data, p, convert(new.strip(), v))
                except ValueError as e:
                    msg = f"Not changed: {p}: {e}"
        elif k == ord("+"):
            parts = _parts(fields[cy][0])
            after = int(parts[1][1:-1]) if parts[0] == "day_labels" and len(parts) > 1 else None
            i = add_day(data, after)
            cy = [q for q, _ in flatten(data)].index(f"day_labels[{i}]")
            msg = f"Added a day ({len(data['day_labels'])} days). Edit its label with e."
        elif k == ord("-"):
            parts = _parts(fields[cy][0])
            if parts[0] == "day_labels" and len(parts) > 1:
                i = int(parts[1][1:-1])
                labels = data["day_labels"]
                if len(labels) <= 1:
                    msg = "Cannot remove the only day."
                elif confirm(stdscr, f"Remove day {i + 1} ({labels[i]})?" + timetable_note(config_dir, i)):
                    del labels[i]
                    msg = f"Removed a day ({len(labels)} days)."
            else:
                msg = "- removes a day: put the cursor on one of the day_labels lines."
        elif k == ord("n"):
            try:
                key = add_instructor(data)
            except (ValueError, StopIteration) as e:
                msg = f"Could not add an instructor: {e}"
            else:
                names = [q for q, _ in flatten(data)]
                cy = names.index(f"instructors.{key}.name")
                msg = f"Added instructor {key}. Edit the name with e."
        elif k == ord("x"):
            parts = _parts(fields[cy][0])
            if len(parts) >= 2 and parts[0] == "instructors":
                key = parts[1]
                users = topics_using(config_dir, key)
                q = f"Remove instructor {key}?" + (f" {len(users)} topic(s) use it: {', '.join(users[:5])}" if users else "")
                if confirm(stdscr, q):
                    del data["instructors"][key]
                    msg = f"Removed {key}." + (" Fix those topics before building." if users else "")
            else:
                msg = "x removes an instructor: put the cursor on one of its lines."
        elif k == CTRL_T:
            bak = safe_write(path, json.dumps(data, indent=2) + "\n")
            saved = {p: show(v) for p, v in flatten(data)}
            msg = "Saved" + (f" (backup {os.path.basename(bak)})" if bak else "") + ". " + check_config(config_dir)
        elif k == ord("b"):
            if not dirty() or confirm(stdscr, "Unsaved changes. Discard them?"):
                return None
        elif k == CTRL_X:
            if not dirty() or confirm(stdscr, "Unsaved changes. Discard them and quit?"):
                return QUIT


# ---------------------------------------------------------------- results screen

def results_lines(config_dir):
    from .pack import all_schedules
    from .report import report_lines
    try:
        cfg = cfgmod.load(config_dir)
    except cfgmod.ConfigError as e:
        return [f"{len(e.errors)} config error(s):"] + ["  " + x for x in e.errors]
    return report_lines(cfg, all_schedules(cfg))


def results_screen(stdscr, config_dir):
    clear_iexten()
    curses.curs_set(0)
    stdscr.clear()  # full repaint: a new wrapper does not know what the last screen left
    init_colors()
    lines = results_lines(config_dir)
    top = 0
    status = "↑↓ PgUp PgDn scroll | b back | Ctrl-X quit"
    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus: results", "badness, checks, sequence")
        safe_addstr(stdscr, 1, 0, f" {len(lines)} lines", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        body_h = max(1, h - 3 - status_height(stdscr, status))
        top = max(0, min(top, max(0, len(lines) - body_h)))
        for k in range(body_h):
            i = top + k
            if i >= len(lines):
                break
            line = lines[i]
            if line.startswith("=="):
                attr = cp(C_HEADER) | curses.A_BOLD
            elif "[error]" in line or "OVERFLOW" in line or "[not placed]" in line:
                attr = cp(C_PRIOR) | curses.A_BOLD
            elif "[warning]" in line or line.startswith("warning"):
                attr = cp(C_PRIOR)
            else:
                attr = cp(C_FIELD)
            safe_addstr(stdscr, 3 + k, 1, line, attr)
        draw_status(stdscr, status)
        stdscr.refresh()
        k = stdscr.getch()
        if k == curses.KEY_UP:
            top -= 1
        elif k == curses.KEY_DOWN:
            top += 1
        elif k == curses.KEY_PPAGE:
            top -= body_h
        elif k == curses.KEY_NPAGE:
            top += body_h
        elif k == ord("b"):
            return None
        elif k == CTRL_X:
            return QUIT


# ---------------------------------------------------------------- picker

ITEMS = [
    ("Day settings", "day.json"),
    ("Topics", "topics.csv"),
    ("Sequence", "sequence.csv"),
    ("Timetable (strict-timetable mode)", "timetable.csv"),
    ("Results: badness, checks, sequence", "results"),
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
    stdscr.clear()  # full repaint: a new wrapper does not know what the last screen left
    init_colors()
    cy = state.get("cy", 0)
    status = "↑↓ move | Enter select | Ctrl-V build & view | Ctrl-X quit"
    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus", os.path.basename(os.path.abspath(config_dir)))
        safe_addstr(stdscr, 1, 0, f" {len(ITEMS)} items", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        for i, (label, fname) in enumerate(ITEMS):
            is_file = fname is not None and "." in fname
            exists = not is_file or os.path.exists(os.path.join(config_dir, fname))
            text = f"  {label:<36} {fname if is_file else ''}" + ("" if exists else "  (none yet)")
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
        print("\n  1  build HTML\n  2  build HTML and open it\n  3  check config and show results\n  q  quit")
        a = input("> ").strip().lower()
        if a == "q":
            return 0
        if a in ("1", "2"):
            print("\n".join(do_build(config_dir, out_path, view=a == "2")))
        elif a == "3":
            print("\n".join(results_lines(config_dir)))


def main(config_dir, out_path):
    state = {}
    try:
        while True:
            choice = curses.wrapper(picker, config_dir, out_path, state)
            if choice == QUIT:
                return 0
            if choice == "day.json":
                r = curses.wrapper(form_screen, config_dir)
            elif choice == "results":
                r = curses.wrapper(results_screen, config_dir)
            else:
                r = curses.wrapper(table_screen, config_dir, choice)
            if r == QUIT:
                return 0
    except curses.error:
        return fallback(config_dir, out_path)
