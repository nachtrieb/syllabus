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
  but out of the class). Instructor keys are joined by `;` (e.g. `A;B`). In the
  editor this is one screen: a toggle per instructor, `in`, `[ ]` to reorder,
  and cumulative hours. (An older `sequence.csv` is read if `topics.csv` has no
  `in` column; the editor folds it in on the next save.)
- `timetable.csv` (optional): `day,start,end,what` with `what` a topic id,
  `BREAK` or `LUNCH`. Enables the strict-timetable mode. If a day has any
  BREAK/LUNCH rows they replace that day's nominal breaks.
  See `config/timetable.example.csv`.

Durations, times and shift limits must be multiples of `resolution_min`.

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
3. **Flexible schedule**: each break may move by up to `flex.*_shift_min`,
   lunch may be trimmed or extended by up to `flex.lunch_resize_min` (never below
   `lunch_min_minutes`); every layout is tried and the least badness wins.
   The day end never moves.

Badness, per `weights`: a topic paused at a short break, at lunch, overnight;
a piece of a split topic shorter than `short_piece_threshold_min` (per 15 min
short); each 15 min a break is moved; each 15 min lunch is resized. Content that
does not fit is reported as overflow and minimised first.

Saves from the editor keep a timestamped UTC backup in `config/.backups/`.
