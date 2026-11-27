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
54 passed in 1.70s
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
$ cd vendor/ple && MODEL_PROXY_URL=http://127.0.0.1:8083/v1 MODEL_PROXY_KEY=<key> \
    uv run python -m kit check ../.. --no-smoke
[PASS] submission.yaml: verifier-first-harness: google-cloud/gemini-3.8-flash, egress none
[PASS] files: 58 files
[PASS] build: bundle 248 MiB, built in 164 s; image plebench-serve:2b182c1cc49dd5b6
[FAIL] model: ... through the egress proxy: HTTP 502: could not connect to host.docker.internal:8083
  the egress proxy could not connect to host.docker.internal:8083: [Errno 111] Connect call failed ('172.17.0.1', 8083)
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

### Proxy-suite runs (through the real socket, protocol v1)

```
$ .venv/bin/python -m evalsuite.run --tasks <all 7> --tag full-1 --out runs/full-1.json
mean score 0.714  cost $0.0118  tokens 129774  errors 2      # 2 tasks killed by HTTP 429
$ .venv/bin/python -m evalsuite.run --tasks cooling-choice,pdf-schedule --tag full-2 --out runs/full-2.json
mean score 1.000  cost $0.0075  tokens  80147  errors 0      # the two killed tasks, re-run
```

7 of 7 tasks finish at 1.00 once the quota window allows them: $0.0028 and 30k tokens per task,
3-14 model calls per task (median 6), 0 verification calls.

### Ablations, same 3 tasks, one component removed at a time

```
$ bash scripts/run_ablations.sh
abl-no-verifier   mean 1.000  $0.0057  62040 tok  128 s
abl-no-planner    mean 1.000  $0.0043  51627 tok  230 s
abl-no-tools      mean 1.000  $0.0038  42590 tok  182 s
full (same 3)     mean 1.000  $0.0070  75027 tok  310 s
```

The score does not move, so this ablation prices the components (verifier +21% tokens, planner
+45%, tool docs +76%) but cannot value them. The writeup says exactly that instead of claiming a
win the data does not support.

### Verifier audit: the checker was wrong three times

```
$ .venv/bin/python scripts/verifier_audit.py /tmp/vfh-runs --records runs/*.json
21 tasks verified; 18 hard failures caught before delivery; 10 tasks went through repair;
14 hard failures left open at delivery (as logged); 11 under the current verifier
```

Replaying the logged verdicts against the saved workspaces found three false hard failures:
`.csv` was treated as a binary format (so a text CSV always failed), a fixture named in prose
became a required deliverable, and `units.parseable` flagged English words, Markdown emphasis and
codes like `AWG`/`VDC`/`2x4`. All three are fixed and tested; every completed attempt now ends
with zero hard failures, while the four attempts killed by HTTP 429 still report their missing
deliverables (which is the correct verdict). `results/verifier_audit.json` holds the table.

### Second model, same loop

```
$ .venv/bin/python -m evalsuite.run --model gemini-3.1-pro --tasks moment-demand,spec-review,device-takeoff --tag pro-1
mean score 1.000  cost $0.0961  tokens 49379  errors 0
```

Same three tasks, same graders: `gemini-3.8-flash` $0.0070 / 75.0k tokens, `gemini-3.1-pro`
$0.0961 / 49.4k tokens. Same score, 14x the price, 34% fewer tokens: here the pro model is denser, not
better. It also logged zero verifier hard failures in three attempts, against 18 across flash's 18
logged attempts - though three of flash's 18 were checker bugs, and under today's checker both
models finish every completed attempt clean. The cross-model claim is not "pro wins": it is that
the checks did not change for either model.

`scripts/make_figures.py results/*.json` and `scripts/make_cover.py results/full-1.json` rebuild
`figures/` from the committed records.

## M5 — writeup and packaging

`WRITEUP.md` (all five Stage-1 criteria, headline at the top, cross-model table, three figures),
`figures/cover.png`, this file, `README.md`, `SUBMISSION.md`, `HUMAN_STEPS.md`.
