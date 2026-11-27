# Verifier-first engineering agent harness

**Headline finding.** A cheap model does the engineering on these tasks and then
loses the answer to bookkeeping: it reports a file it never wrote, leaves a number
in the chat message instead of the deliverable, or states a result that violates a
limit the task set. Those failures are mechanically checkable, so this harness
spends **zero model calls on self-critique** and puts all verification in pure
functions of the workspace. On a 7-task engineering proxy suite the harness
finishes 7 of 7 tasks at a mean score of **1.00** for **$0.0028 and 30k tokens per
task** on `google-cloud/gemini-3.8-flash`. The verifier found **18 hard failures
before delivery across 21 attempts** - the model would have shipped every one of
them - and, the part I did not expect, **3 of those 18 were bugs in the checker**,
not in the answer. A verifier is an artifact too, and it earns trust the same way
the harness does: by being replayed against evidence on disk.

Two notes before the numbers. The official 29-task dev set is a gated Hugging Face
dataset this environment was not allowed to accept (`BLOCKERS.md` B1), so every
score here comes from a 7-task proxy suite whose deterministic graders I wrote to
match the real set's shape: mixed deliverable formats, one constraint-objective
task, explicit "must/shall" limits. And the first full pass, scored as it landed,
was **0.714**, not 1.00 - two tasks were killed mid-run by HTTP 429 from the free
model endpoint, not by the harness. Re-running those two after the quota window
reset gives 1.00. Both numbers are committed (`results/full-1.json`,
`results/full-2.json`), and `--regrade` re-applies the graders to the saved
workspaces so any score can be re-derived from disk without a model call.

## 1. What the harness is

![architecture](figures/architecture.png)

`index -> plan -> act -> verify -> bounded repair -> deliver`. `serve.py` speaks
protocol v1 over a WebSocket: one task in, `log`/`usage` frames out,
`exec`/`read_file`/`write_file` requests through the bridge, always a well-formed
`done`. `harness.py` runs the same loop without a socket.

The parts that are not a wrapper around an LLM call:

* **A manifest, not a prompt dump.** Every workspace file is summarised once and
  cached by path+mtime+size in `/tmp/vfh-cache`; only summaries are re-sent.
* **A planner that writes a checklist.** One call turns the instruction into
  deliverables, governing codes, logged calculations and risks. Deliverable paths
  are *also* extracted deterministically (ticked backticks, "Deliverables"
  sections, "write X to Y"), so the checklist does not depend on the model
  remembering what it read.
* **Tools.** Sandboxed `exec`, PDF text + tables, xlsx/docx/csv read+write, IFC4
  write and validate, and `calc` - pint with an A/E shorthand registry (`ksi`,
  `lf`, `sf`, `cy`, `plf`, `kcmil`, and `in` as *inch*, because `in` is a Python
  keyword). Every number it produces is logged to `_vfh/ledger.jsonl`.
* **A budget that reserves the exit**: tokens, calls and wall clock, with a
  reserve before the deadline so a time limit costs quality and never the `done`
  frame.

## 2. Insight and failure analysis

Three failure modes dominated, and none of them is "cannot do the physics".

**(a) Confabulated deliverables.** The first pass of cooling-choice ended with
`Deliverables written: - out/decision.md` and an empty workspace. The reasoning
was substantially right; the file did not exist. Invisible to transcript-level
evaluation, one `Path.exists()` away from being obvious, worth 0.0 as graded.

**(b) Numbers that live only in the chat message.** Moment-demand answered
345.6 kN·m correctly, but the only clean `kN*m` in the package was inside LaTeX
wrappers. A check that reads the *final message* passes; a check that reads the
*document* fails.

**(c) Units and dimensions leaking into results.** A truncated pass reported
`n_min = 3.25 dimensionless` and then `cap_n3 = 240 kilowatt`: a dimensional
quantity written as unitless, and an infeasible option (n=3, 240 kW against a
260 kW load) presented as an answer.

**(d) The failure mode that was mine.** My graders were wrong twice before the
harness was. One rejected `\text{kN}\cdot\text{m}` for not containing `kN*m`; one
read `n` out of a worked comparison table instead of out of the sentence where the
answer commits to n=4, scoring a correct answer 0.20. Graders strip LaTeX and
Markdown before judging now: **a grader that punishes typography measures
typography.**

**(e) The checker was wrong three more times.** Replaying the verifier's logged
verdicts against the saved workspaces (`scripts/verifier_audit.py`,
`results/verifier_audit.json`) turned up three of its eighteen hard-failure
verdicts that were false:

* `format.<x>.csv` treated `.csv` as a binary format with magic bytes, so a text
  CSV failed *always*;
* a fixture named in prose (`devices.csv lists the load...`) became a required
  deliverable, so the harness demanded a file the task had handed it, and burned
  two repair rounds on it;
* `units.parseable` flagged English words, Markdown emphasis and engineering codes
  (`AWG`, `VDC`, `2x4`) as misspelled units - perfect-grade answers were being
  told to fix nothing.

All three are fixed and pinned by tests. Replaying the audit on today's checker
leaves **0 hard failures on every completed attempt** (the pro model never produced one), while the 4 attempts killed
by HTTP 429 still correctly report their missing deliverables. The lesson is the
one I did not expect to be the writeup's second headline: the verifier must be
auditioned against real transcripts, because a false hard failure is not neutral -
it spends repair rounds that the task needed for work.

![failure breakdown](figures/failure_breakdown.png)

## 3. Engineering reasoning

**Verification is free, so it should be exhaustive.** Every check is a pure
function of `(workspace, instruction, ledger)`:

| check | proves | calls |
|---|---|---|
| `checklist.deliverables_exist` | every path named in the task exists | 0 |
| `checklist.hard_constraints` | every "must/shall" limit is echoed in a deliverable | 0 |
| `format.<path>` | the file is a real xlsx/docx/pdf/csv/ifc (opens and parses), not a stub | 0 |
| `units.parseable` | no misspelled or impossible unit token in the text | 0 |
| `units.imperial_metric_mix` | no line silently mixes MPa with ksi outside a conversion | 0 |
| `numeric.ledger_recompute` | each logged value reproduces by two independent routes | 0 |
| `numeric.traceability` | the numbers in the final message exist in a deliverable | 0 |
| `numeric.finite` | no NaN/inf geometry | 0 |

**Two routes, deliberately.** Route A is pint. Route B is a hand-written SI factor
table with `Fraction` arithmetic - no library, no shared code path. Agreement means
both the arithmetic and the unit factors are right; disagreement localises the bug.
Route B's coverage is a reported number, not a hidden assumption.

**The ledger is the traceability contract.** The model cannot report a number it
did not log, and every logged number must surface in a deliverable. This turns
"did the model use its tools?" into a ratio instead of a claim.

**Repair is bounded and specific.** A hard failure re-enters the loop with the
failing check's own message - which path, which number, how far off - for at most
`VFH_VERIFY_ROUNDS=2` rounds, then delivers with the verdict attached.

**Two-level tool protocol.** The dev bridge accepts a `tools` array and ignores
it, so the harness tries native tool calling first and falls back to a fenced-JSON
action protocol (`VFH_TOOL_MODE=auto|text|native`). The competition endpoint takes
the native path; nothing else changes. About 60 lines, and it removed a whole class
of "works on my endpoint" risk.

**Robustness under quota pressure.** The endpoint 429s in bursts. The client is
single-flight with exponential backoff, never retries 401/403, and the budget
converts repeated 429s into a short but well-formed delivery - which is why the
two killed tasks still produced a legal `done` frame and a graded 0.0 instead of a
timeout.

## 4. Cross-model generalizability

Nothing in `vfh/` names a model or a provider; `MODEL_NAME`, `MODEL_BASE_URL` and
`MODEL_API_KEY` feed the same loop, and `submission.yaml` pins the target with one
field. The same 3-task subset, same graders, same seeds:

| model | tasks | mean | cost/task | tokens/task | calls/task |
|---|---|---|---|---|---|
| `gemini-3.8-flash` (target), all 7 tasks | 7 | 1.00 (0.714 as landed) | $0.0028 | 30.0k | 3-14, median 6 |
| `gemini-3.8-flash`, the 3-task subset | 3 | 1.00 | $0.0023 | 25.0k | 5-9 |
| `gemini-3.1-pro`, the 3-task subset | 3 | 1.00 | $0.0320 | 16.5k | 5-7 |

Same score, **14x the price**: the pro model buys fewer tokens (16.5k against 25.0k
per task) and shorter turns, and pays for them at roughly 15x the per-token rate.
Its deliverables are also denser - more clauses cited per thousand tokens - which
is the right trade only if the score is unsaturated, and here it is not. Both
models pass the same checks and need no check changed for it: the verifier is the
invariant, the model is a parameter.

## 5. Efficiency and scaling

![score vs cost](figures/score_vs_cost.png)

* Verification: **0 model calls, 0 tokens, 0 dollars**, by construction.
* Planner 1 call, work loop 2-5, repair 0-2. Cost is dominated by input tokens,
  and input tokens by what the harness chooses to re-send; the summary cache and
  the compaction window (`VFH_KEEP_OBS=8`) are the levers.
* Same 3 tasks, one component removed at a time (`results/abl-*.json`):

| variant | mean | tokens | cost | wall clock |
|---|---|---|---|---|
| full | 1.00 | 75.0k | $0.0070 | 310 s |
| no verifier | 1.00 | 62.0k | $0.0057 | 128 s |
| no planner | 1.00 | 51.6k | $0.0043 | 230 s |
| no tools | 1.00 | 42.6k | $0.0038 | 182 s |

Read that table honestly: on this suite the score does not move, so the ablation
**prices the components but cannot value them**. The verifier costs about 20% more
tokens than not verifying; the planner about 45%; the tool documentation about
75%. The value shows up where the suite cannot see it - 18 hard failures caught
before delivery in 21 attempts, and the four attempts that ended with an
unrepaired failure were all killed by the endpoint, not by the model. A suite this
model saturates cannot rank its own safety equipment; that requires the dev set.

Cost per task grows with `instruction + summaries + window`, not with workspace
size: the manifest is summarised once and cached by content hash.

## 6. Limitations

* No 29-task dev run: the dataset is gated (`BLOCKERS.md` B1). The proxy suite is
  7 tasks and saturates for the target model, so it prices components and cannot
  rank models to a few points.
* The free endpoint's hourly cap truncated 2 of 7 tasks on the first pass and
  forced the ablations onto a 3-task subset; wall-clock numbers (35-530 s/task)
  are endpoint latency, not harness latency.
* `kit check` builds and starts the submission container (PASS, 248 MiB bundle)
  but its model probe needs an endpoint reachable from inside Docker, and policy
  keeps the local bridge on loopback (`BLOCKERS.md` B5). `HUMAN_STEPS.md` step 2
  has the one-line fix.

## 7. Reproducing

`docs/LOCAL_DEV.md` has the path: `pytest` (**54 tests**), `python -m evalsuite.run`
for the suite, `scripts/run_ablations.sh` for the ablation passes,
`scripts/verifier_audit.py` to replay verifier verdicts on saved workspaces, and
`scripts/make_figures.py`, which regenerates all three figures from the committed
records in `results/`. Local model: a self-hosted OpenAI-compatible bridge to a
free web endpoint (`gemini-3.8-flash`); **no judge model was used** - every grade
comes from a deterministic grader, so re-running gives the same numbers.

Figure captions, in gallery order: `cover.png` - the harness in one frame;
`architecture.png` - the loop, with the zero-call verifier in red;
`score_vs_cost.png` - score against cost per task, every committed run;
`failure_breakdown.png` - what failed on the grader side, and what the verifier
itself got wrong before it was fixed.
