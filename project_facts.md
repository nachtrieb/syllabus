# project_facts.md (syllabus)

- Stage: Drafting (building the tool). Push-back level per norms N.1: drafting.
- Repo: `nachtrieb/syllabus` (private). Default branch `main`.
- Git workflow: R. and Claude only. Work on `main` directly: pull, commit, push. No branches, no PRs. R.'s clone uses `pull.rebase true`.
- Tests that guard the project: `python3 -m unittest discover -s tests -t .`
- Build the HTML: `python3 -m syllabus build` -> `out/schedule.html`
- Edit config: `python3 -m syllabus edit`
- Config lives in `config/`: `day.json`, `topics.csv` (row order = sequence, `in` column), optional `timetable.csv`.
- Backups from safe-save: `config/.backups/` (git-ignored). Output `out/` is git-ignored;
  regenerate with the build command (N.4).
- Curses key assignments: `ctrl_bindings.md`.
- Commit trailer: the co-author and session lines from the session's attribution reminder (this session: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` plus the `Claude-Session:` line).
- No required dependencies: Python 3 standard library only. Optional: `cvxpy` (with scipy, numpy; bundles HiGHS) for `--solver cvxpy`; tested with cvxpy 1.9.4.
