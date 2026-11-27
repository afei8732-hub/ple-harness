# Progress

Milestones from the build brief. Evidence is a command and its output, or a file path in this repo.

| M | Scope | Status |
|---|---|---|
| M1 | Rules notes, vendored kit, starter layout, LICENSE, public repo | done |
| M2 | `harness.py` / `serve.py` speaking protocol v1, `kit check`, pytest | in progress |
| M3 | Tools, verification loop, budget tracker, first measured runs | todo |
| M4 | Dev run -> `artifacts/`, `kit artifacts`, ablations, figures | todo |
| M5 | Writeup, cover, README, SUBMISSION.md | todo |

## M1 — rules, vendored kit, scaffolding

- `RULES_NOTES.md` — every rule re-verified by `curl` on 2026-11-28; the two fetch failures and
  what was used instead are quoted there and in `BLOCKERS.md`.
- `vendor/ple` = `git clone --depth 1 https://github.com/google-research/ple` (gitignored; the
  kit is run from there because the competition repository *is* the kit).
- `vendor/template` = `git clone --depth 1
  https://github.com/physical-engineerings-last-exam/submission-template` (reference only — its
  `artifacts/` are that starter entry's outputs and are **not** reused here).
- Layout started from the starter entry: `submission.yaml` + `serve.py` + `requirements.txt` at
  the root, `name`/`model_api`/`install`/`serve`/`env` keys in the same shape.
- `LICENSE` = Apache-2.0 (copied from the starter entry, 201 lines).
