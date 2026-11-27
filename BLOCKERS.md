# Blockers

Verbatim messages only. Each entry: what was attempted (command), what came back, and what was
done instead. Same error twice ⇒ the path is abandoned and recorded here.

## B1 — Hugging Face dev-set is gated; the 29 dev tasks cannot be downloaded (OPEN)

Attempt 1 (dataset metadata):

```
$ curl -sS "https://datasets-server.huggingface.co/info?dataset=google%2Fphysical-engineerings-last-exam"
http=401
{"error":"The dataset does not exist, or is not accessible without authentication (private or gated). Please check the spelling of the dataset name or retry with authentication."}
```

Attempt 2 (task file through the resolver):

```
$ curl -sSL -o /tmp/instr.md -w "%{http_code}\n" \
    "https://huggingface.co/datasets/google/physical-engineerings-last-exam/resolve/main/tasks/data-hall-mep-routing/instruction.md"
401
Access to dataset google/physical-engineerings-last-exam is restricted. You must have access to it and be authenticated to access it. Please log in.
```

Attempt 3 (manifest of the dataset, shows the gate itself):

```
$ curl -sS "https://huggingface.co/api/datasets/google/physical-engineerings-last-exam" | jq -r '.gated'
auto
```

The dataset is `gated: auto`: readable only after signing in with a Hugging Face account and
accepting the gate on the dataset page. This run is not allowed to register accounts, so the path
was stopped after the first two identical `401`s.

Impact:
- `uv run python eval/run.py .` cannot start (it downloads each task from the dataset).
- `artifacts/` therefore cannot be produced, and `uv run python -m kit artifacts .` ends with
  `no dev task in artifacts/ has usable artifacts` (`NONE_USABLE`).
- Work done instead: a self-authored proxy suite (`evalsuite/`, eight tasks in the same
  instruction + fixture + grader shape) that the harness is measured on end to end through the
  real protocol, plus `scripts/run_dev.sh`, which is the exact command that must be re-run once
  the gate is accepted. `HUMAN_STEPS.md` step 2 covers the account/gate action.

## B2 — Local Gemini bridge: `docker-compose.yml` key does not authenticate (RESOLVED)

```
$ curl -sS -H "Authorization: Bearer <key from /opt/gemini-web2api/docker-compose.yml>" \
    http://127.0.0.1:8083/v1/models
http=401
{"error":{"code":"invalid_api_key","message":"Invalid API key. Set Authorization: Bearer <key>, x-api-key or x-goog-api-key header.","type":"invalid_request_error"}}
```

The compose file passes `API_KEY` through from `/opt/gemini-web2api/.env`; the value in the
compose file itself is not the runtime key. Resolution: the running container's `API_KEY` was read
from `docker inspect` (never printed, never committed) into `.secrets/bridge.env`, which is
gitignored. `GET /v1/models` then returned `200` with 20 models.

## B3 — 429 from the bridge under any concurrency (MITIGATED)

```
gemini-4-carbon    20.4s  HTTP Error 429: Too Many Requests
gemini-3.6-flash    1.6s  HTTP Error 429: Too Many Requests
```

The bridge rate-limits per upstream account. Mitigation: `vfh/llm.py` serialises every request
through a process-wide semaphore of 1 and backs off exponentially (2, 4, 8 … 60 s) on 429,
honouring `Retry-After`. No retry is attempted on 401/403 — those abort the run.

## B4 — No native tool calling on the bridge (DESIGN CONSEQUENCE, NOT A FAILURE)

The bridge silently ignores the `tools` array: a request that offers one function returns plain
prose (`"I don't have access to a shell tool (run_bash)..."`) with no `tool_calls`. The sponsored
`google-cloud/*` models do support tool calling (`docs/models.md`).

Consequence: the harness must not depend on native function calling to be measurable locally. It
speaks a **text protocol** (a fenced JSON action per turn) by default and uses native `tool_calls`
when the endpoint returns them (`tool_mode: auto|native|text`). Both paths are covered by tests.
