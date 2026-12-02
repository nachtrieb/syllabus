# project_state.md

## Project Frame (v1, 2026-12-02 UTC)

Project code: syllabus
The itch: A two-day class needs a syllabus; R. wants to see how a given topic
sequence packs into the days, with toggles for packing variants.
Goal: A small tool. JSON/CSV config -> curses editor -> one self-contained
.html showing two day-columns, time running down, colored topic blocks.

| Stage | Description                 | Reaches at least |
| ----- | --------------------------- | ---------------: |
| 1     | private learning            | 100%             |
| 2     | private tool                |  90%             |
| 3     | `.tex` note for me          |   5%             |
| 4     | teaching material           |  40% (side branch: the HTML itself goes to students) |
| 5     | note to share               |  <2%             |
| 6     | journal article             |  <1%             |

Aiming for: stage 2 (the tool). Stage 4 only if the HTML is handed out.

Budget and gates: about 3 sessions; gate when the HTML renders a real
sequence correctly. Drift alarm: packing rules growing into a general scheduler.

Who checks: R. reads the HTML against hand arithmetic for one real sequence.
Unit tests check the packer (totals, no overlaps, breaks respected, overflow).
Agents: not useful here; small, interactive design work.
Data and mode: shareable (topic names, durations, instructor names);
git, private repo `nachtrieb/syllabus`; fetch before commit, never force-push.
Rules and tooling: norms v3; /save for checkpoints; curses TUI per R.'s curses
skill; safe-save with timestamped backups (N.5).

## Decisions (kickoff, 2026-12-02 UTC)

- Day: 08:00-16:00, four 90-min sessions, 15-min breaks after sessions 1 and 3,
  lunch after session 2 (nominally 90 min, 11:15-12:45). All configurable.
- The grid runs from the configured day start to day end.
- Time resolution is a parameter (`resolution_min`, default 15). Everything is
  integer minutes internally; durations, times and shift limits must be
  multiples of the resolution.
- Topics may pause across short breaks, lunch and overnight; each pause costs
  "badness".
- Color = instructor: one tone per instructor alone, a third tone for both.
- Three modes, all shown in one HTML with a toggle:
  1. strict timetable: R. gives exact times (timetable.csv); tool only checks and draws;
  2. strict schedule: nominal breaks, topics filled back to back;
  3. flexible schedule: breaks/lunch may shift, lunch may be trimmed/extended,
     within limits; the layout with least badness wins (exhaustive search, DP by day).

## Session log

- 2026-12-02 UTC: kickoff; frame agreed; first build: packer (strict, flexible by exhaustive search + DP over days, timetable check), HTML, curses editor; 20 tests pass. Open: R. to try it on the real topic list.
- 2026-12-02 UTC: round 2 from R.: fixed edit crash (curses without get_wch on macOS pyenv); per-instructor toggles replace "both" (topics.csv `instructors` = A;B; legacy files still load); add/remove instructor; Okabe-Ito defaults, saturation slider, B&W patterns; badness and sequence moved from HTML to the curses Results screen; wrapped status bar; topics total hours. 27 tests pass.
- 2026-12-02 UTC: roster: day.json instructors is the standing roster; page and "Both/All" use only instructors teaching in the sequence. Tests now use tests/fixture/ so config/ is R.'s to edit. 28 tests pass.
- 2026-12-02 UTC: Topics and Sequence screens combined; topics.csv row order = sequence, `in` column; sequence.csv retired (legacy still read). Day count = len(day_labels); colours from palette (first N). 33 tests pass.
- 2026-12-02 UTC: R. relaxed the strict colour-blind requirement (colour is never the only cue). Page: B&W mode dropped (saturation 0), hue slider, palette picker with presets (hex values transcribed from memory, unverified). 33 tests pass.
- 2026-12-02 UTC: optimiser rewrite: schedule = shortest path in a DAG (day start, break start/length, day end). Breaks: shift, cut (steep for short breaks), stretch, per 5 min with hard limits per kind. Soft day bounds: early start (severe), late end (moderate). Timetable: time and instructor conflicts over all pairs, early/late penalties. Solvers: `dp` (stdlib) and `cvxpy` (LP via HiGHS, optional). Old flex/weights keys migrated with a warning. Page grid widens to early/late hours. 42 tests pass, 1 skipped (cvxpy-missing fallback); with cvxpy installed the LP-vs-DP test runs and passes. Weights are guesses.
- 2026-12-02 UTC: topics screen: rows in the class are bold in the terminal's own text colour; rows not in the class, or whose cumulative hours pass the nominal room, are gray (256-colour gray 245, else A_DIM). Cum h turns amber past the nominal room and red past the most a fully stretched day allows (early start + late end + break cuts, from flex limits). Header shows both. Fixes rows looking inverted on light-background terminals.
- 2026-12-02 UTC: durations in topics.csv accept h:mm (1:05 = 65 min) as well as decimal hours; editor, report and page show h:mm. The file keeps what was typed.
- 2026-12-02 16:49 UTC /save: session close. Topics screen colour legend agreed with R.: amber cum = "might fit" (under the stretched ceiling, which is an upper bound: early start + late end + every break cut at once), red = "cannot fit". Correction: the h:mm reply to R. said 45 tests; it is 44 (43 pass, 1 skipped: cvxpy-missing fallback, which runs only without cvxpy). Open: weights and flex limits are guesses to tune on real use; R.'s config/day.json still uses the old flex/weights keys (translated with a warning; resave from the Day settings form or edit by hand to drop the warning); a 65-min topic needs resolution_min 5; preset palette hex values from memory, unverified; HiGHS banner silenced by redirecting fd 1 (stderr untouched). Next session: start from R.'s notes after using it "in anger".
- 2026-12-02 UTC: git workflow agreed with R.: `main` only, plain pull and push, no branches or PRs; R.'s diverged local commit resolved by backup, reset to origin, restore config, push (a105a40). Picker reordered per R.: Topics and sequence, Build HTML, two blank rows (cursor skips them), Day settings, Results, Timetable (Timetable placed last: R.'s list left it out; chosen, not found). 44 pass, 1 skipped; tui_smoke passes.
- 2026-12-02 19:54 UTC /save: session close. Short session: git workflow fixed (main only, no PRs; in project_facts.md) and picker reordered (above). R.: strict timetable is "nice to have the hooks", likely unused; keep code and tests, no further work unless asked. Checked: R.'s pushed config/day.json still uses the old flex/weights keys (3 load warnings: the two key translations, plus JS1 not in this class); build fits (strict badness 14, flexible 5). Other open items unchanged since the 16:49 save. Next session: start from R.'s notes from real use.
