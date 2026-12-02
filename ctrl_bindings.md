# Curses key bindings (syllabus editor)

Per R.'s curses conventions. One column per screen of `python3 -m syllabus edit`.

| Key | Picker | Table (topics+sequence / timetable) | Form (day.json) | Results |
|---|---|---|---|---|
| Ctrl-T | | save and stay | save and stay | |
| Ctrl-V | build HTML and open it | | | |
| Ctrl-X | quit | quit (asks if unsaved) | quit (asks if unsaved) | quit |
| ↑ ↓ | move | move | move | scroll |
| ← → | | move between columns | | |
| Enter | select | next line | next line | |
| `e` | | edit cell | edit value | |
| `n` | | new row below | add instructor to the roster | |
| `x` | | delete row (y/n) | remove instructor under cursor (y/n) | |
| `[` `]` | | move row up / down | | |
| `b` | | back to picker (asks if unsaved) | back to picker (asks if unsaved) | back to picker |
| Esc | | cancel typing | cancel typing | |
| Space | | toggle a ■/· column: instructor or `in` (topics) | toggle a true/false setting | |
| `p` | | | paste style block (from the page's Copy settings) | |
| `+` / `-` | | | add day / remove day under cursor (y/n) | |
| PgUp PgDn | | page | page | page |

Differences from the reference implementation: `x` (delete), `[` `]` (reorder) and Space
(toggle) are new plain keys; deletion stays undoable until Ctrl-T because nothing is written
before a save. Tables scroll rather than using the "show N more" (`m`) toggle.

The status bar word-wraps onto as many lines as it needs.
