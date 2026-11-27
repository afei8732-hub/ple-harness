# Verifier-first engineering agent harness

Submission for the **Physical-Engineering Last Exam (PLE)** agent-harness hackathon
(Kaggle Featured). The task set is graduate-level engineering: compute a number,
respect a code clause, and put the answer in the exact file the grader opens.

This harness is built around one bet: **a cheap model plus free, deterministic
self-criticism beats an expensive model plus none.** Every check the harness runs
on its own work is a pure function of the workspace and the task text, so
verification costs zero model calls. Model turns go to *work*; the budget is not
spent asking the model to grade itself.

![architecture](figures/architecture.png)

## Headline

On the local proxy suite (7 tasks, deterministic graders, `results/full-1.json`
plus `results/full-2.json`):

| | |
|---|---|
| mean score, first full pass as landed | **0.714** (5 of 7 tasks finished; 2 killed by HTTP 429) |
| mean score, all 7 tasks | **1.00** (the 2 killed tasks re-run after the quota window reset) |
| cost per task | **$0.0028**, 30k tokens, 3-14 model calls (median 6) |
| verification cost | **0 model calls, 0 tokens** |
| wall clock per task | 35-530 s (endpoint latency dominates) |

The endpoint's hourly request cap cut two tasks off mid-run, not the harness
(`BLOCKERS.md` B3): the first pass is 0.714 as measured, 1.00 once those two ran
to completion. The numbers a reviewer should distrust are the guaranteed ones;
both are in `results/`.

The verifier is not taken on trust either. Replaying its logged verdicts against
the saved workspaces (`scripts/verifier_audit.py`) showed 18 hard failures caught
before delivery in 21 attempts - and 3 of those were bugs in the checker, not the
answer. Fixed, with tests; the audit re-runs clean on every completed attempt.

## Why this shape

PLE grades aggressively on hard constraints: breaking one caps that item at 0.4
regardless of the reasoning, and a missing file is not even a score. A small model's dominant failure is
therefore not "cannot do the physics" but "did the physics, then saved the wrong
path / forgot the clause / left the number only in prose". Those failures are
mechanically detectable, so the harness detects them mechanically:

| check | what it proves | model calls |
|---|---|---|
| `checklist.deliverables_exist` | every path the instruction names is on disk | 0 |
| `format.<path>` | the file is a valid xlsx/docx/pdf/ifc/STEP/text, not a placeholder | 0 |
| `units.parseable` | no misspelled or mixed units in the deliverable | 0 |
| `numeric.ledger_recompute` | every logged number reproduces via two independent routes (pint, and hand-written SI factors with exact rationals) | 0 |
| `numeric.finite` | no NaN/inf geometry | 0 |
| `numeric.traceability` | the numbers the model reports appear in the deliverable | 0 |
| `checklist.hard_constraints` | every "must"/"shall" limit in the instruction is echoed | 0 |

When a hard check fails the harness re-enters the loop with a *specific*
complaint (which path is missing, which number disagrees), for at most
`VFH_VERIFY_ROUNDS` rounds, then delivers with the verdict attached. It never
pretends the task is clean.

## Layout

```
serve.py            protocol-v1 WebSocket server: one task per connection, always sends done
harness.py          same loop without a socket, for one-off local tasks
vfh/protocol.py     TaskBridge: log/usage/done plus exec, read_file, write_file, http
vfh/agent.py        plan -> act -> verify -> bounded repair -> deliver
vfh/tools.py        sandbox exec, pdf text/tables, xlsx/docx/csv read+write, IFC4 write+check, calc (pint)
vfh/verify/         the deterministic verifier (checklist, format, units, numeric, traceability)
vfh/workspace.py    manifest scan, cached per-file summaries, deliverable-path extraction
vfh/budget.py       token / call / wall-clock accounting with a reserve before the deadline
evalsuite/          proxy dev suite: 7 tasks + deterministic graders + socket-level evaluator
scripts/            ablation driver, figure builder, cover builder
results/            committed run records that the figures are built from
figures/            architecture, score-vs-cost, failure breakdown, cover
```

## Run it

As the evaluator would:

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
MODEL_API_KEY=... MODEL_NAME=google-cloud/gemini-3.8-flash PORT=8080 .venv/bin/python serve.py
```

One-off local task, no socket:

```bash
.venv/bin/python harness.py --instruction-file task.md --workdir /tmp/ws --out record.json
```

Local dev evaluation and ablation reproduction: see [`docs/LOCAL_DEV.md`](docs/LOCAL_DEV.md).
Short version:

```bash
.venv/bin/python -m evalsuite.run --tag full-1
python scripts/make_figures.py results/*.json      # writes figures/*.png
```

## Design decisions worth defending

**Text action protocol with native tool calls when available.** The dev bridge in
this environment accepts a `tools` array and silently ignores it, so the harness
first tries the native path and falls back to a fenced-JSON action protocol on the
same turn. `VFH_TOOL_MODE=auto|text|native` pins it. In the competition the native
path is used; nothing else changes.

**Two numeric routes, on purpose.** `calc` logs each value computed with pint;
the verifier recomputes it from the expression with hand-written SI factors and
`Fraction` arithmetic. A typo in a unit factor or an arithmetic slip shows up as
a disagreement. Route B coverage is reported as a warning, not hidden.

**The ledger is the traceability contract.** The model cannot report a number it
did not log, and every logged number must appear in a deliverable - otherwise the
`numeric.traceability` check drops below threshold and the repair round fires.
This is what stops "answer only in the chat message" failures.

**Budget before ambition.** `vfh/budget.py` reserves wall clock before the
deadline and caps model calls, tokens and exec calls. When the reserve is
breached the harness stops starting new turns and composes a final message from
what is on disk, so a hard time limit costs quality, never the `done` frame.

**Context is a cache, not a transcript.** Files are summarised once into
`/tmp/vfh-cache` keyed by path+mtime+size, and only the summaries are re-sent;
the observation window keeps the last N turns verbatim. This is why a task with a
40 KB instruction and 30 fixture files still costs ~5k tokens per call.

## Honest limitations

* The competition dev set is a gated HF dataset that this environment cannot
  accept, so the 29-task dev run did not happen here; the proxy suite stands in
  (`BLOCKERS.md` B1). `HUMAN_STEPS.md` step 2 is the real run.
* The proxy suite has 7 tasks. It cannot rank two models to within a few points;
  it is sized to catch regressions and to price components, not to settle a
  leaderboard.
* The free endpoint's hourly request cap truncated 2 of 7 tasks in the first pass
  and forced the ablation passes onto a 3-task subset.
* `kit check` builds and starts the container (PASS) but the model-proxy probe
  needs an endpoint reachable from inside Docker; the local bridge binds
  loopback only by policy. `HUMAN_STEPS.md` step 3 covers it.

## License

Apache-2.0. See `LICENSE`.
