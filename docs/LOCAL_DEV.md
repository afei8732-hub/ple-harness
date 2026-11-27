# Local development runbook

The competition dev set is a gated Hugging Face dataset (`tasks_revision
b3857a3f…`) and this environment cannot accept the gate, so `eval/run.py` cannot
download the 29 dev tasks here (see `BLOCKERS.md` B1). Everything else - the
harness, `serve.py`, the verifier, the ablations - is exercised locally through
the **proxy suite** in `evalsuite/`, which drives `serve.py` over a real
WebSocket using protocol v1.

## 1. Environment

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest -q          # 54 tests
```

## 2. Model access

The harness reads the usual OpenAI-style variables, so it runs against any
OpenAI-compatible endpoint:

```bash
export MODEL_NAME=gemini-3.8-flash
export MODEL_BASE_URL=http://127.0.0.1:8083/v1
export MODEL_API_KEY=...               # never committed
```

Locally that endpoint is a single-flight HTTP bridge to a free web model, so the
tool-calling path is unavailable and the harness uses its text action protocol.
With a real OpenAI-compatible model that returns `tool_calls`, the native path is
used automatically (`VFH_TOOL_MODE=auto`).

## 3. One-off task, no socket

```bash
.venv/bin/python harness.py \
  --instruction-file /tmp/task.md \
  --workdir /tmp/task-ws \
  --out /tmp/task-record.json
```

## 4. The proxy suite (this is the local dev evaluation)

```bash
.venv/bin/python -m evalsuite.run --tag full-1        # all seven tasks
.venv/bin/python -m evalsuite.run --tasks moment-demand,constraint --repeat 2
```

Each task gets a fresh workspace under `/tmp/vfh-runs/<tag>/<task>/workspace`,
a free port, its own `serve.py` process, and a deterministic grader from
`evalsuite/graders.py`. Results land in `runs/<tag>.json` (scratch, git-ignored); copy the ones you want
to keep into `results/`, which is committed and feeds the figures with per-task score,
checks, tokens, cost and duration.

## 5. Ablations

```bash
for a in full no-planner no-verifier no-tools no-context; do
  .venv/bin/python -m evalsuite.run --ablation $a --tag abl-$a
done
.venv/bin/python scripts/make_figures.py results/*.json
```

`scripts/make_figures.py` writes `figures/score_vs_cost.png`,
`figures/failure_breakdown.png` and `figures/architecture.png` from the run
records, so the figures in the writeup are regenerable from committed data.

## 6. What the proxy suite is not

Seven tasks cannot rank a model. It exists to (a) catch harness regressions,
(b) measure the cost and score effect of each component, and (c) prove the
socket path works. The real 29-task dev run is step 2 of `HUMAN_STEPS.md`.
