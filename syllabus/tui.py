"""Curses editor for the syllabus config files.

Invocation:
  python3 -m syllabus edit [--config DIR] [--out FILE]

Picker screen (pick a file or an action)
  Order: Topics and sequence, Build HTML; then, after a gap, the set-up-once
  items: Day settings, Results, Timetable.
  Up/Down   move              Enter   select
  Ctrl-V    build the HTML and open it in the browser
  Ctrl-X    quit

Table screen (topics.csv = topics and sequence; timetable.csv)
  Topics: row order is the teaching order; the "in" column says whether a topic is
  taught in this class. Columns: id, name, one toggle per instructor, hours, in, cum h.
  Up/Down Left/Right  move           Enter   next line
  e         edit the cell (Left/Right, Home/End, Backspace, Delete; Enter keeps, Esc cancels)
  Space     toggle a ■/· column (instructor or in; e does the same there)
  n         new row below            x       delete row (asks y/n)
  [ / ]     move row up / down
  Ctrl-T    save and stay            b       back to picker
  Ctrl-X    quit

Form screen (day.json: every scalar setting, one per line)
  Up/Down   move                     Enter   next line
  e         edit the value
  Space     toggle a true/false setting (e.g. development)
  p         paste a style block (from the page's Copy settings button)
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
from .safeio import backup, safe_write  # noqa: E402

C_HEADER, C_LABEL, C_FIELD, C_FOCUS, C_PRIOR, C_STATUS, C_CHANGED, C_DIM, C_CAT, C_OVER = range(1, 11)
CTRL_T, CTRL_V, CTRL_X = 20, 22, 24
ESC = 27
QUIT = "quit"

TABLES = {
    "topics.csv": ["id", "name", "hours", "instructors", "in"],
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
        C_HEADER: (curses.COLOR_CYAN, -1), C_LABEL: (-1, -1),
        C_FIELD: (-1, -1), C_FOCUS: (curses.COLOR_BLACK, curses.COLOR_CYAN),
        C_PRIOR: (curses.COLOR_YELLOW, -1), C_STATUS: (curses.COLOR_BLACK, curses.COLOR_WHITE),
        C_CHANGED: (curses.COLOR_GREEN, -1), C_DIM: (curses.COLOR_BLACK, -1),
        C_CAT: (curses.COLOR_CYAN, -1), C_OVER: (curses.COLOR_RED, -1),
    }
    if getattr(curses, "COLORS", 8) >= 256:
        pairs[C_DIM] = (245, -1)  # mid gray: readable, clearly secondary on light or dark themes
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
    """Read-only columns after the editable ones: (headings, kinds, values per row).
    timetable.csv: the topic name."""
    if fname != "timetable.csv":
        return [], [], [[] for _ in rows]
    try:
        tcols, trows = read_table(os.path.join(config_dir, "topics.csv"), TABLES["topics.csv"])
        topics = {r.values[0]: dict(zip(tcols, r.values)) for r in trows}
    except Exception:
        topics = {}
    return ["topic"], ["text"], [[topics.get(r.values[-1], {}).get("name", "")] for r in rows]


def topics_to_view(cols, rows, keys, seq_ids=None):
    """Storage rows -> (view columns, kinds, view rows) for the combined Topics screen.

    Storage: id,name,hours,instructors,in (row order = teaching order).
    View:    id, name, one toggle per instructor, hours, in.
    A file without an 'in' column (older config) takes its order and 'in' marks from
    seq_ids (the old sequence.csv), or marks every topic 'in' when there is none."""
    src = "instructors" if "instructors" in cols else ("instructor" if "instructor" in cols else None)
    recs = []
    for r in rows:
        d = dict(zip(cols, r.values))
        have = cfgmod.parse_instructors(d.get(src, "") if src else "", keys)
        if "in" in cols:
            inside = cfgmod.truthy(d.get("in", ""))
        else:
            inside = seq_ids is None or d.get("id", "") in seq_ids
        recs.append((d, have, inside))
    if "in" not in cols and seq_ids is not None:
        pos = {t: i for i, t in enumerate(seq_ids)}
        recs.sort(key=lambda rec: pos.get(rec[0].get("id", ""), len(pos)))  # stable: others keep file order
    vcols = ["id", "name"] + list(keys) + ["hours", "in"]  # hours: h:mm or decimal
    kinds = ["text", "text"] + ["mark"] * len(keys) + ["num", "mark"]
    out = []
    for d, have, inside in recs:
        vals = [d.get("id", ""), d.get("name", "")] + [TOGGLE_ON if k in have else "" for k in keys] \
            + [d.get("hours", ""), TOGGLE_ON if inside else ""]
        orig = vals if ("in" in cols) else None  # a migrated file shows as changed until saved
        out.append(Row(vals, orig, extra=[k for k in have if k not in keys]))
    return vcols, kinds, out


def topics_from_view(vcols, rows, keys):
    cols = ["id", "name", "hours", "instructors", "in"]
    out = []
    for r in rows:
        d = dict(zip(vcols, r.values))
        on = [k for k in keys if d.get(k) == TOGGLE_ON] + r.extra
        out.append(Row([d["id"], d["name"], d["hours"], ";".join(on), TOGGLE_ON if d["in"] == TOGGLE_ON else ""], None))
    return cols, out


def read_sequence_ids(config_dir):
    path = os.path.join(config_dir, "sequence.csv")
    if not os.path.exists(path):
        return None
    _, rows = read_table(path, ["topic_id"])
    return [r.values[0] for r in rows if r.values]


def capacity_minutes(config_dir, both=False):
    """Teaching minutes over all days at nominal breaks, or None if day.json does not load.
    both=True returns (nominal, most): most also uses every early start, late end and break
    cut that day.json's flex limits allow (an upper bound; the optimiser may get less)."""
    try:
        with open(os.path.join(config_dir, "day.json"), encoding="utf-8") as f:
            day = json.load(f)
        length = cfgmod.parse_hhmm(day["day_end"]) - cfgmod.parse_hhmm(day["day_start"])
        breaks = day.get("breaks", [])
        brk = sum(int(b["minutes"]) for b in breaks)
        ndays = len(day.get("day_labels") or []) or day.get("days", 2)
        nominal = ndays * (length - brk)
        if not both:
            return nominal
        res = int(day.get("resolution_min", 15))
        fl, _, _ = cfgmod.migrate_flex_weights(day.get("flex"), day.get("weights"))
        fl = cfgmod._deep_merge(cfgmod.DEFAULT_FLEX, fl)
        down = lambda m: (int(m) // res) * res
        extra = down(fl["max_early_start_min"]) + down(fl["max_late_end_min"])
        for b in breaks:
            kind = b.get("kind", "short") if b.get("kind") in ("short", "lunch") else "short"
            extra += min(down(fl[kind]["max_cut_min"]), int(b["minutes"]) - res)
        return nominal, nominal + ndays * extra
    except Exception:
        return None


def _minutes(text):
    """Duration cell (h:mm or decimal hours) to minutes, or None."""
    try:
        return cfgmod.hours_to_minutes(text)
    except (TypeError, ValueError):
        return None


def topics_computed(vcols, rows):
    """Cumulative duration (h:mm) over the topics marked 'in' (blank for the others)."""
    ih, iin = vcols.index("hours"), vcols.index("in")
    out, acc = [], 0
    for r in rows:
        if r.values[iin] == TOGGLE_ON:
            acc += _minutes(r.values[ih]) or 0
            out.append([cfgmod.fmt_dur(acc)])
        else:
            out.append([""])
    return ["cum"], ["num"], out


def topics_count_line(vcols, rows, config_dir):
    ih, iin = vcols.index("hours"), vcols.index("in")
    inside = [r for r in rows if r.values[iin] == TOGGLE_ON]
    total = sum(_minutes(r.values[ih]) or 0 for r in inside)
    text = f"{len(rows)} topics, {len(inside)} in this class: {cfgmod.fmt_dur(total)} h"
    cap = capacity_minutes(config_dir, both=True)
    if cap:
        text += f"; room {cfgmod.fmt_dur(cap[0])} h, at most {cfgmod.fmt_dur(cap[1])} h stretched"
    return text


def row_warning(fname, r, vcols, keys):
    if fname != "topics.csv":
        return ""
    if r.extra:
        return "?? unknown instructor " + ",".join(r.extra)
    if not any(r.values[vcols.index(k)] == TOGGLE_ON for k in keys):
        return "?? no instructor"
    if _minutes(r.values[vcols.index("hours")]) is None:
        return "?? hours"
    return ""


def table_screen(stdscr, config_dir, fname):
    clear_iexten()
    curses.curs_set(0)
    stdscr.clear()  # full repaint: a new wrapper does not know what the last screen left
    init_colors()
    path = os.path.join(config_dir, fname)
    cols, rows = read_table(path, TABLES[fname])
    keys, migrated = [], False
    names = instructor_names(config_dir)
    if fname == "topics.csv":
        keys = instructor_keys(config_dir)
        seq_ids = read_sequence_ids(config_dir) if "in" not in cols else None
        migrated = "in" not in cols
        cols, kinds, rows = topics_to_view(cols, rows, keys, seq_ids)
        headings = [names.get(c, c) for c in cols]
    else:
        kinds = ["text"] * len(cols)
        headings = list(cols)
    marks = [i for i, k in enumerate(kinds) if k == "mark"]
    struct_dirty = migrated
    cy, cx, top = 0, 0, 0
    msg = "Order and 'in' taken from sequence.csv; Ctrl-T saves them into topics.csv." if migrated and rows else ""
    status = ("↑↓←→ move | Enter next line | e edit" + (" | Space toggle" if marks else "")
              + " | n new | x delete | [ ] move row | Ctrl-T save | b back | Ctrl-X quit")

    def dirty():
        return struct_dirty or any(r.dirty(i) for r in rows for i in range(len(cols)))

    def shown(i, v):
        """Cell text as displayed: marks as ■/·, durations as h:mm (the file keeps what was typed)."""
        if kinds[i] == "mark":
            return "■" if v == TOGGLE_ON else "·"
        if kinds[i] == "num":
            m = _minutes(v)
            return cfgmod.fmt_dur(m) if m is not None else v
        return v

    while True:
        stdscr.erase()
        h, w = stdscr.getmaxyx()
        draw_title(stdscr, "Syllabus: " + fname.split(".")[0], fname)
        if fname == "topics.csv":
            c_heads, c_kinds, c_vals = topics_computed(cols, rows)
        else:
            c_heads, c_kinds, c_vals = computed_columns(config_dir, fname, rows)
        all_heads = headings + c_heads
        all_kinds = kinds + c_kinds
        natural = [max([len(hd)] + [len(shown(i, r.values[i])) for r in rows]) + 2 for i, hd in enumerate(headings)]
        natural += [max([len(c)] + [len(v[j]) for v in c_vals]) + 2 for j, c in enumerate(c_heads)]
        widths, head_lines = column_layout(all_heads, natural, all_kinds, w - 6)
        nhead = max(len(hl) for hl in head_lines)
        count = topics_count_line(cols, rows, config_dir) if fname == "topics.csv" else f"{len(rows)} rows"
        safe_addstr(stdscr, 1, 0, " " + count, cp(C_PRIOR))
        x = 5
        for i in range(len(all_heads)):
            hl = head_lines[i]
            for j, line in enumerate(hl):  # bottom-align so short headings sit on the rule
                if all_kinds[i] == "num":
                    line = line.rjust(widths[i] - 1)
                elif all_kinds[i] == "mark":
                    line = line.center(widths[i] - 1)
                safe_addstr(stdscr, 2 + nhead - len(hl) + j, x, line,
                            cp(C_PRIOR) | (curses.A_BOLD if i < len(cols) else 0))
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
        iin = cols.index("in") if fname == "topics.csv" else None
        room = capacity_minutes(config_dir, both=True) if iin is not None else None
        gray = cp(C_DIM) | (0 if getattr(curses, "COLORS", 8) >= 256 else curses.A_DIM)
        for k in range(body_h):
            ri = top + k
            if ri >= len(rows):
                break
            y, r = y0 + k, rows[ri]
            out_of_class = iin is not None and r.values[iin] != TOGGLE_ON
            past_room = iin is not None and ri < len(c_vals) and room and c_vals[ri][0] \
                and _minutes(c_vals[ri][0]) > room[0]
            gray_row = out_of_class or past_room
            safe_addstr(stdscr, y, 0, f"{ri + 1:>3} ", cp(C_LABEL) | (curses.A_BOLD if ri == cy else 0))
            x = 5
            for i in range(len(cols)):
                wd = widths[i] - 1
                v = shown(i, r.values[i])
                v = v.center(wd) if kinds[i] == "mark" else (v.rjust(wd) if kinds[i] == "num" else v)
                if ri == cy and i == cx:
                    attr = cp(C_FOCUS)
                elif r.dirty(i):
                    attr = cp(C_CHANGED) | curses.A_BOLD
                elif gray_row:
                    attr = gray
                else:
                    attr = cp(C_FIELD) | (curses.A_BOLD if iin is not None else 0)
                safe_addstr(stdscr, y, x, v[:wd].ljust(wd), attr)
                x += widths[i]
            for j, v in enumerate(c_vals[ri] if ri < len(c_vals) else []):
                i = len(cols) + j
                wd = widths[i] - 1
                if all_kinds[i] == "mark":
                    v = ("■" if v == TOGGLE_ON else "·").center(wd)
                elif all_kinds[i] == "num":
                    v = v.rjust(wd)
                if v.startswith("??"):
                    cattr = cp(C_PRIOR)
                elif iin is not None and room and v.strip() and _minutes(v.strip()) > room[0]:
                    # past the nominal room: amber while stretching could fit it, red beyond the stretch limit
                    cattr = (cp(C_PRIOR) if _minutes(v.strip()) <= room[1] else cp(C_OVER)) | curses.A_BOLD
                else:
                    cattr = cp(C_CAT)
                safe_addstr(stdscr, y, x, v[:wd].ljust(wd), cattr)
                x += widths[i]
            warn = row_warning(fname, r, cols, keys)
            if warn:
                safe_addstr(stdscr, y, info_x, warn, cp(C_PRIOR))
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
        elif k in (ord("e"), ord(" ")) and rows and kinds[cx] == "mark":
            rows[cy].values[cx] = "" if rows[cy].values[cx] == TOGGLE_ON else TOGGLE_ON
        elif k == ord("e") and rows:
            xx = 5 + sum(widths[:cx])
            new = edit_line(stdscr, y0 + cy - top, xx, max(widths[cx] - 1, 20), rows[cy].values[cx])
            if new is not None:
                rows[cy].values[cx] = new.strip()
        elif k == ord("n"):
            at = cy + 1 if rows else 0
            vals = [""] * len(cols)
            if iin is not None:
                vals[iin] = TOGGLE_ON  # a new topic is in the class until toggled out
            rows.insert(at, Row(vals, None))
            cy, cx = at, 0
            struct_dirty = True
        elif k == ord("x") and rows:
            label = ", ".join(v for i, v in enumerate(rows[cy].values) if v and kinds[i] != "mark")
            if confirm(stdscr, f"Delete row {cy + 1} ({label})?"):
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
            msg = "Saved" + (f" (backup {os.path.basename(bak)})" if bak else "") + "."
            seq = os.path.join(config_dir, "sequence.csv")
            if fname == "topics.csv" and os.path.exists(seq):
                sbak = backup(seq)
                os.remove(seq)
                msg += f" sequence.csv retired (copy in .backups/{os.path.basename(sbak)})."
            msg += " " + check_config(config_dir)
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
        if text.lower() in ("y", "yes", "true", "1"):
            return True
        if text.lower() in ("n", "no", "false", "0"):
            return False
        raise ValueError("expected true or false")
    if isinstance(like, int):
        return int(text)
    if isinstance(like, float):
        return float(text)
    return text


def show(v):
    return ("true" if v else "false") if isinstance(v, bool) else str(v)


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


def parse_style_block(text):
    """Parse a pasted style block (as the page's Copy settings gives it) into a dict.

    Accepts '"style": {...}' or just '{...}'. Raises ValueError with a reason."""
    t = text.strip().rstrip(",")
    if not t.startswith("{"):
        t = "{" + t + "}"
    try:
        obj = json.loads(t)
    except json.JSONDecodeError as e:
        raise ValueError(f"not valid JSON ({e.msg} at line {e.lineno} col {e.colno})")
    st = obj.get("style", obj) if isinstance(obj, dict) else None
    if not isinstance(st, dict):
        raise ValueError("expected a style object")
    known = {"saturation", "hue", "brightness", "palette"}
    extra = set(st) - known
    if extra:
        raise ValueError("unknown key(s): " + ", ".join(sorted(extra)))
    for k in ("saturation", "hue", "brightness"):
        if k in st and not isinstance(st[k], (int, float)):
            raise ValueError(f"{k} must be a number")
    if "palette" in st:
        pal = st["palette"]
        import re
        if not (isinstance(pal, list) and pal and all(isinstance(c, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", c) for c in pal)):
            raise ValueError("palette must be a list of #RRGGBB colours")
    return st


def paste_box(stdscr):
    """Collect pasted text until its braces balance. Returns the text, or None on Esc."""
    h, w = stdscr.getmaxyx()
    bh, bw = min(h - 2, 14), min(w - 4, 90)
    box = curses.newwin(bh, bw, max(0, (h - bh) // 2), max(0, (w - bw) // 2))
    buf, depth, started = [], 0, False
    while True:
        box.erase()
        box.box()
        safe_addstr(box, 0, 2, " Paste the style block (from the page's Copy settings); Esc cancels ", cp(C_HEADER) | curses.A_BOLD)
        lines = "".join(buf).split("\n")[-(bh - 3):]
        for i, line in enumerate(lines):
            safe_addstr(box, 1 + i, 2, line[: bw - 4], cp(C_FIELD))
        safe_addstr(box, bh - 2, 2, f"{len(buf)} characters", cp(C_PRIOR))
        box.refresh()
        k = read_key(stdscr)
        if k == "\x1b":
            return None
        if k in (curses.KEY_BACKSPACE, "\x7f", "\x08"):
            if buf:
                c = buf.pop()
                depth += (c == "}") - (c == "{")
            continue
        if not isinstance(k, str):
            continue
        if k == "\r":
            k = "\n"
        buf.append(k)
        if k == "{":
            depth += 1
            started = True
        elif k == "}":
            depth -= 1
        if started and depth <= 0:
            return "".join(buf)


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
    if "development" not in data:  # older files: show the switch (default on), saved on Ctrl-T
        items = list(data.items())
        data.clear()
        for k, v in items:
            data[k] = v
            if k == "title":
                data["development"] = True
        data.setdefault("development", True)
    if "days" in data:  # older files: the day count is now len(day_labels)
        n = data.pop("days")
        labels = data.setdefault("day_labels", [])
        while isinstance(n, int) and len(labels) < n:
            labels.append(f"Day {len(labels) + 1}")
        msg = "'days' is now the number of day_labels; removed it (unsaved)."
    status = "↑↓ move | Enter next line | e edit | Space toggle true/false | p paste style | + add day | - remove day | n add instructor | x remove instructor | Ctrl-T save | b back | Ctrl-X quit"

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
        elif k == ord(" ") and isinstance(fields[cy][1], bool):
            set_path(data, fields[cy][0], not fields[cy][1])
        elif k == ord("p"):
            text = paste_box(stdscr)
            stdscr.clear()
            if text is not None:
                try:
                    st = parse_style_block(text)
                except ValueError as e:
                    msg = f"Style not changed: {e}"
                else:
                    data.setdefault("style", {}).update(st)
                    names = [q for q, _ in flatten(data)]
                    cy = names.index(next(q for q in names if q.startswith("style.")))
                    msg = "Style pasted (green = changed). Ctrl-T to save."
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

# Everyday items first, set-up-once items after a gap (R., 2026-12-02).
# SEP rows are blank and the cursor skips them.
SEP = ("", "-")
ITEMS = [
    ("Topics and sequence", "topics.csv"),
    ("Build HTML", None),
    SEP,
    SEP,
    ("Day settings", "day.json"),
    ("Results: badness, checks, sequence", "results"),
    ("Timetable (strict-timetable mode)", "timetable.csv"),
]
N_REAL = sum(1 for it in ITEMS if it is not SEP)


def step(cy, d):
    """Move the picker cursor by d (+1/-1), skipping SEP rows; stay put at the ends."""
    i = cy + d
    while 0 <= i < len(ITEMS) and ITEMS[i] is SEP:
        i += d
    return i if 0 <= i < len(ITEMS) else cy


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
        safe_addstr(stdscr, 1, 0, f" {N_REAL} items", cp(C_PRIOR))
        safe_addstr(stdscr, 2, 0, "─" * w, cp(C_PRIOR))
        for i, (label, fname) in enumerate(ITEMS):
            if ITEMS[i] is SEP:
                continue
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
            cy = step(cy, -1)
        elif k == curses.KEY_DOWN:
            cy = step(cy, +1)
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
