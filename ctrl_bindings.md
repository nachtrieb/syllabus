# Curses key bindings (syllabus editor)

Per R.'s curses conventions. One column per screen of `python3 -m syllabus edit`.

| Key | Picker | Table (topics/sequence/timetable) | Form (day.json) |
|---|---|---|---|
| Ctrl-T | | save and stay | save and stay |
| Ctrl-V | build HTML and open it | | |
| Ctrl-X | quit | quit (asks if unsaved) | quit (asks if unsaved) |
| ↑ ↓ | move | move | move |
| ← → | | move between columns | |
| Enter | select | next line | next line |
| `e` | | edit cell | edit value |
| `n` | | new row below | |
| `x` | | delete row (y/n) | |
| `[` `]` | | move row up / down | |
| `b` | | back to picker (asks if unsaved) | back to picker (asks if unsaved) |
| Esc | | cancel typing | cancel typing |

Differences from the reference implementation: `x` (delete row) and `[` `]` (reorder)
are new plain keys; deletion stays undoable until Ctrl-T because nothing is written
before a save. Tables scroll rather than using the "show N more" (`m`) toggle.
