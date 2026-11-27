# Progress

Milestones from the build brief. Evidence is a command and its output, or a file path in this repo.

| M | Scope | Status |
|---|---|---|
| M1 | Rules notes, vendored kit, starter layout, LICENSE, public repo | done |
| M2 | `harness.py` / `serve.py` speaking protocol v1, `kit check`, pytest | done |
| M3 | Tools, verification loop, budget tracker, first measured runs | done |
| M4 | Dev evidence: proxy suite runs, ablations, figures (real `artifacts/` blocked by B1) | done, with B1 documented |
| M5 | Writeup, cover, README, SUBMISSION.md | done |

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

## M2 — protocol, tools, verifier, agent loop

```
$ .venv/bin/python -m pytest -q
52 passed in 2.11s
```

Test files: `tests/test_protocol.py` (framing, ids, cancellation, 8-slot concurrency),
`tests/test_llm.py` (text action parsing, native tool calls, 429 backoff, 401 abort),
`tests/test_tools.py` (pint registry and A/E shorthand, xlsx/docx/pdf/ifc round trips, STEP
entity emission), `tests/test_verifier.py` (format magic bytes, two-route numeric agreement,
ledger tampering, imperial/metric mixing), `tests/test_workspace.py` (manifest, summary cache,
deliverable-path extraction), `tests/test_agent.py` (happy path, repair round, budget exhaustion,
prose-only nudge, native tool calls).

The verifier is the load-bearing piece and it is pure: `checklist` (deliverables, hard
constraints, final-message substance), `format` (magic bytes + real open per type),
`units` (token scan, misspelling suggestions, imperial/metric mixing), `numeric` (route A pint vs
route B hand-written SI factors with exact rationals, tamper check, finite check, traceability).

## M3 — measured runs through the real socket

`python -m evalsuite.run` starts `serve.py` per task on a free port, speaks protocol v1 as the
evaluator, answers `exec`/`read_file`/`write_file`, then grades with a deterministic grader.

```
$ python -m evalsuite.run --tag full-1          # first pass
moment-demand      score=0.75   90.2s tok= 28887
unit-conversion    score=1.00  225.5s tok= 29295
device-takeoff     score=0.75  124.0s tok= 19450
spec-review        score=1.00   96.3s tok= 26690
space-model        score=1.00   44.4s tok= 11531
cooling-choice     score=0.00  511.4s tok=  7428     <- cut off by HTTP 429 (B6)
pdf-schedule       score=0.00  314.5s tok=  6493     <- cut off by HTTP 429 (B6)
mean score 0.714  cost $0.0118  tokens 129774
```

Two of the seven tasks never received a successful model call: the free endpoint's hourly cap
returned 429 through all seven backoff attempts. After the quota window reset the same two tasks
were re-run (`results/full-2.json`):

```
cooling-choice     score=1.00  532.5s tok= 41567
pdf-schedule       score=1.00  318.3s tok= 38580
```

Grading was also fixed once, and `python -m evalsuite.run --regrade results/*.json` re-applies the
graders to the saved workspaces without spending model calls. The two fixes: LaTeX-decorated
units (`\text{kN}\cdot\text{m}`) were being read as a missing unit; and the constraint grader took
the first integer in a worked comparison table instead of the count the answer commits to,
scoring a correct `n=4` as 0.20.

## M4 — dev evidence

```
$ cd vendor/ple && uv run python -m kit check ../.. --no-smoke
[PASS] submission.yaml: verifier-first-harness: google-cloud/gemini-3.8-flash, egress none
[PASS] build: bundle 248 MiB, built in 177 s; image plebench-serve:7eb138fc41a3008c
[FAIL] model: ... through the egress proxy: HTTP 502: could not connect to host.docker.internal:8083
```

Structure and container build pass. The model probe needs an endpoint reachable from inside
Docker; local servers here bind loopback only by policy (B5). The probe was also run against the
real bridge with `--no-smoke` disabled and fails for the same connectivity reason, not for a
submission reason.

```
$ cd vendor/ple && uv run python -m kit artifacts ../..
missing  solar-supplemental-review
missing  ... (all 29 dev tasks)
-> no dev task in artifacts/ has usable artifacts (NONE_USABLE)
```

This is B1: the dev dataset is `gated: auto`, so `eval/run.py` cannot download a single task
here and `artifacts/` cannot be produced. `HUMAN_STEPS.md` step 2 is the exact recovery (accept
the gate, then `uv run python eval/run.py .`). The harness needs no change for that run.

Ablations and the second model run are in `results/abl-*.json` and `results/pro-1.json`;
`scripts/make_figures.py results/*.json` rebuilds `figures/` from them.

## M5 — writeup and packaging

`WRITEUP.md` (all five Stage-1 criteria, headline at the top, cross-model table, three figures),
`figures/cover.png`, this file, `README.md`, `SUBMISSION.md`, `HUMAN_STEPS.md`.
