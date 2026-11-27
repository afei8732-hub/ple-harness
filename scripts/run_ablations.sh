#!/usr/bin/env bash
# Reproduce the ablation table and figures.
#
#   bash scripts/run_ablations.sh            # full harness + three ablations
#   TASKS=moment-demand,spec-review bash scripts/run_ablations.sh
#
# Each pass writes runs/<tag>.json; scripts/make_figures.py then regenerates
# figures/score_vs_cost.png and figures/failure_breakdown.png from those files.
set -u
cd "$(dirname "$0")/.."

PY=".venv/bin/python -u"
export PYTHONUNBUFFERED=1
TASKS="${TASKS:-moment-demand,unit-conversion,device-takeoff,spec-review,cooling-choice}"
TAGBASE="${TAGBASE:-abl}"
MODEL="${MODEL_NAME:-gemini-3.8-flash}"

run() {
  local ablation="$1"
  local tag="${TAGBASE}-${ablation}"
  echo "=== ${tag} (${ablation}) over ${TASKS}"
  $PY -m evalsuite.run --model "$MODEL" --ablation "$ablation" \
      --tasks "$TASKS" --tag "$tag" --out "runs/${tag}.json"
  sleep "${GAP_SEC:-60}"
}

for ablation in full no-verifier no-planner no-tools; do
  run "$ablation"
done

$PY scripts/make_figures.py results/*.json
