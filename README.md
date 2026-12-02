# syllabus

Pack a sequence of topics into a multi-day class and draw the schedule as one
self-contained HTML page (two day-columns, time running down, blocks colored by
instructor). Python 3 standard library only.

    python3 -m syllabus edit     # curses editor for the config files (builds the HTML too)
    python3 -m syllabus build    # write out/schedule.html
    python3 -m syllabus check    # text summary and badness breakdown for every mode
    python3 -m unittest discover -s tests -t .

## Config (`config/`)

- `day.json`: title, `resolution_min`, `day_labels` (one per day; the number of days is how many labels there are), `day_start`/`day_end`,
  `breaks` (name, start, minutes, kind `short`|`lunch`), `instructors`
  (the standing roster: key -> name), `style` (`saturation` 0-1, where 0 is
  black and white; `hue` rotation in degrees; `brightness` 0.5-1.5; `palette` list of colors), `flex` limits, badness
  `weights`. Colors are not assigned to people: the N instructors teaching
  this sequence take the first N palette colors in roster order, and topics
  taught by all of them take color N+1. The default palette is Okabe-Ito
  (color-blind-safe).
- `topics.csv`: `id,name,hours,instructors,in`. Row order is the teaching
  order; `in` = `x` for topics taught in this class (blank keeps a topic on file
  but out of the class). `hours` is a duration: `1:05` (h:mm, 1 hour 5 min)
  or decimal hours (`1.25`); the editor and reports show h:mm. Instructor keys are joined by `;` (e.g. `A;B`). In the
  editor this is one screen: a toggle per instructor, `in`, `[ ]` to reorder,
  and cumulative hours. (An older `sequence.csv` is read if `topics.csv` has no
  `in` column; the editor folds it in on the next save.)
- `timetable.csv` (optional): `day,start,end,what` with `what` a topic id,
  `BREAK` or `LUNCH`. Enables the strict-timetable mode. If a day has any
  BREAK/LUNCH rows they replace that day's nominal breaks.
  See `config/timetable.example.csv`.

Durations and times must be multiples of `resolution_min`; `flex` limits mean "up to" (rounded down to the grid).

## The page

`instructors` in `day.json` is the standing roster. The page shows only the
instructors who teach at least one topic in the sequence. Blocks are colored by
who teaches: one instructor -> their palette color; everyone teaching this
class -> the next palette color (labelled Both or All); any other group -> stripes of the members' colors.
Controls at the top: mode; with `"development": true` in day.json also
saturation, hue and brightness sliders (saturation 0 is black
and white), and a palette picker (day.json's palette or a preset). The picker
shows the hex values in use, ready to paste into `style.palette`. Colour is
never the only cue: each block also names its topic, instructors and times. Badness, checks and the sequence are in the editor's
Results screen and in `python3 -m syllabus check`, not on the page.

## Modes (toggle at the top of the page)

1. **Strict timetable**: your exact times; the tool checks overlaps, gaps,
   totals per topic and day bounds, and scores the badness.
2. **Strict schedule**: nominal breaks; topics back to back.
3. **Flexible schedule**: within the hard limits in `flex`, each break may
   move (`max_shift_min`), be cut (`max_cut_min`) or stretched
   (`max_stretch_min`), separately for `short` breaks and `lunch`; the day may
   start up to `max_early_start_min` early and end up to `max_late_end_min` late.
   The least-badness arrangement wins (exactly: see Solvers).

Badness, per `weights` (all per 5 min, so they do not change with `resolution_min`):
a topic paused at a short break, at lunch, overnight; a piece of a split topic
shorter than `short_piece_threshold_min` (`short_piece_per_5min` short); a
break moved (`shift_per_5min`), cut (`cut_per_5min`, steep for short breaks) or
stretched (`stretch_per_5min`); an early start (`early_start_per_5min`,
severe) or a late end (`late_end_per_5min`, moderate). The strict timetable
also scores time conflicts and instructor conflicts (`*_conflict_per_5min`,
every pair of rows is checked) and its own early/late times; times beyond the
`flex` limits are errors. Content that does not fit is reported as overflow and
minimised first. The default weights are guesses to be tuned.

Old day.json keys (`short_break_shift_min`, `lunch_resize_min`,
`shift_per_15min`, ...) are still read and translated, with a warning.

## Solvers

Every choice (day start, each break's start and length, day end) is an arc in a
directed acyclic graph whose nodes are (day, break, content position, clock
time); the best schedule is the shortest path. Two solvers:

- `dp` (default, standard library): one pass of dynamic programming.
- `cvxpy`: the same shortest path as a linear program (min-cost unit flow,
  solved with HiGHS). The constraint matrix is totally unimodular, so the LP
  optimum is integral; the report prints the largest fractional part as a check.
  Needs `pip install cvxpy`; without it the tool falls back to `dp` and says so.

Choose with `"solver": "dp"|"cvxpy"` in day.json or `--solver` on the command
line. A test checks that both give the same badness, and another checks the DP
against brute-force enumeration of every day layout.

Saves from the editor keep a timestamped UTC backup in `config/.backups/`.
