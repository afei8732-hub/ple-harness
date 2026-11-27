# Rules notes — Google: Agent Harness on Physical-Engineering's Last Exam (PLE)

All facts below were re-verified by command on 2026-11-28 (UTC), not copied from memory.
Commands and their raw results are quoted so that a reviewer can reproduce them.

## 1. Sources that were actually reached

| Source | Command | Result |
|---|---|---|
| Kaggle competition page | `curl -sSL -o kaggle_overview.html -w '%{http_code}' https://www.kaggle.com/competitions/physical-engineerings-last-exam/overview` | `200` |
| Kaggle rules tab | same URL with `/rules` | `200` |
| Benchmark site, competition overview | `curl -sSL https://ple-bench.com/competition` | `200` |
| Benchmark site, harness guide | `curl -sSL https://ple-bench.com/competition/guide` | `200` |
| Benchmark site, task catalogue | `curl -sSL https://ple-bench.com/tasks` | `200` |
| Competition repository | `git clone --depth 1 https://github.com/google-research/ple` | cloned, 100 files |
| Starter entry | `git clone --depth 1 https://github.com/physical-engineerings-last-exam/submission-template` | cloned |
| Dev-set dataset | `curl https://datasets-server.huggingface.co/info?dataset=google%2Fphysical-engineerings-last-exam` | `401` — gated (see `BLOCKERS.md`) |

The Kaggle pages are client-rendered: the HTML we can fetch without a browser contains only
`<title>Google - Agent Harness on Physical-Engineering's Last Exam | Kaggle</title>`, so the
competition text was read from `ple-bench.com` and from the official repository instead. The
Kaggle page exists and carries the expected title, which is all a non-logged-in fetch can show.

## 2. What the entry is (verified in `vendor/ple/docs/rules.md`, `kit/README.md`, `docs/artifacts.md`)

One commit of a public GitHub repository containing, at the root:

- `submission.yaml` — `name`, `model_api` (a `google-cloud/<id>` model), `install`, `serve`, optional `env`.
- `serve.py` — a WebSocket server that the evaluator starts once per task on `$PORT` (protocol v1, `docs/protocol.md`).
- `harness.py` — the agent loop (name is free; the starter entry uses `serve.py` only).
- `artifacts/` — what the harness produced on the 29 public dev tasks, exported by `eval/run.py`.
- `LICENSE` — Apache-2.0 or MIT.

Build/runtime envelope (verified in `kit/README.md`, `submission.yaml` comments):

- build container `debian:bookworm`, `install` runs once as root with internet;
- only `/opt/harness` survives the build, runtime package downloads are blocked;
- `serve` must bind `0.0.0.0:$PORT` within 120 s and answer the smoke task;
- per task: 2 CPU / 4 GB RAM / 6 h (`time_limit_min: 360` for every dev task in `eval/dev_set.yaml`);
- outbound network is an `HTTPS_PROXY` allow-list that permits only the declared model endpoint;
  a task's own applications are reachable only as `mcp_servers` inside the container.

`artifacts/` sanity limits: 512 MiB, 10,000 files, no LFS, no symlinks (`kit artifacts`).

## 3. Models (verified in `docs/models.md`, `kit/models.py`)

Eleven `google-cloud/<id>` models are sponsored and usable without a key; the harness reads
`MODEL_*`/`OPENAI_*` environment variables, so the same code runs against any of them.
`google-cloud/gemini-3.8-flash` is the cheapest listed model and is the declared target of this
entry. For local development the same OpenAI-compatible surface is pointed at a self-hosted
bridge (see `docs/LOCAL_DEV.md`); the competition needs no Google Cloud billing.

## 4. Scoring (verified in `docs/rules.md`)

- Each task scores `0..1` (reward / task maximum); dev score = mean over the 29 dev tasks.
- Tasks graded on constraints plus a design objective score `s = 0.4 p + 0.6 G O'`, where `p` is the
  fraction of constraints met, `G` is a hard-constraint gate (breaking a safety/feasibility hard
  constraint caps the item at `0.4`), and `O' = clip((O - O_naive)/(1 - O_naive), 0, 1)` is the
  normalised objective vs a naive design. This is the single most important scoring fact for
  harness design: **a harness that never violates a hard constraint but never optimises beats a
  harness that optimises but trips one hard constraint.** The verifier-first loop below is built
  around it.
- The dev-set mix (counted from `eval/dev_set.yaml`) is 12 `checks`, 14 `rubric`, 3
  `checks-judge` — i.e. 17 of 29 tasks are at least partly graded by an LLM rubric judge, so
  completeness and format of the deliverable matter as much as the arithmetic.

## 5. Stage 2 (from the competition brief; not re-verifiable from a public page)

- 56 hidden tasks, `debian:bookworm` build, `install` ≤ 30 min, `/opt/harness` ≤ 2 GiB,
  `serve` binds `0.0.0.0:$PORT` within 120 s, WebSocket smoke test, 2 CPU / 4 GB / 6 h per task.
- Ranking is on the **performance-cost Pareto frontier**; minimum mean score 0.138.
- The evaluator injects the model key; custom keys, external model servers and web search are
  blocked. Hard-coding task outputs is disqualifying.

## 6. Deliverables this repository must satisfy

1. `uv run python -m kit check .` → `ready to submit`.
2. `uv run python -m kit artifacts .` → exit 0.
3. Kaggle Writeup ≤ 2,000 words with a 40-character commit SHA at the top, the public repo URL,
   a cover image and three figures (architecture, score vs cost, failure breakdown).
4. The commit named in the writeup must contain `submission.yaml`, `serve.py`, `harness.py`,
   `LICENSE` and the unpacked `artifacts/`.

## 7. Known gaps in this checkout

The dev-set task folders live in a **gated** Hugging Face dataset; an unauthenticated fetch
returns `401` (verbatim in `BLOCKERS.md`). Consequences, kept explicit everywhere:

- `eval/run.py` cannot download the 29 dev tasks here, so `artifacts/` cannot be produced in this
  environment, and `kit artifacts` stops at `no dev task in artifacts/ has usable artifacts`.
- To keep the harness measurable anyway, this repository ships a **self-authored proxy suite**
  (`evalsuite/`) of eight engineering tasks in the same shape (instruction + fixture files +
  deterministic grader), and every number quoted in the writeup is measured on that suite and
  labelled as such. `HUMAN_STEPS.md` lists the exact steps needed to replace those proxy numbers
  with the real 29-task dev run.
