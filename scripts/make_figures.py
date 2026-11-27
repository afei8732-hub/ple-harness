"""Build the three figures from committed run records.

    .venv/bin/python scripts/make_figures.py results/*.json

Inputs are `results/<tag>.json` (committed run records produced by
`evalsuite/run.py`). Outputs go to
`figures/`. Everything is derived from data, so re-running the suite and this
script regenerates the figures in the writeup.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIG = ROOT / "figures"
LABEL = {
    "full": "full harness",
    "no-planner": "no planner",
    "no-verifier": "no verifier",
    "no-tools": "no tools (text only)",
    "no-context": "tight context",
}
CATEGORY = {
    "deliverable_exists": "missing deliverable",
    "moment_correct": "wrong number",
    "mpa_correct": "wrong number",
    "kpa_correct": "wrong number",
    "total_correct": "wrong number",
    "cost_reported": "wrong number",
    "counts_exact": "wrong aggregation",
    "rows_extracted": "extraction failure",
    "all_rows": "wrong aggregation",
    "two_rows": "format",
    "header_present": "format",
    "four_sections": "format",
    "sorted": "format",
    "mentions_awg": "missed requirement",
    "two_code_citations": "missed citation",
    "load_combo_stated": "missed requirement",
    "units_stated": "format",
    "no_placeholders": "placeholder text",
    "opens_in_ifcopenshell": "invalid file",
    "one_project": "model structure",
    "project_named": "model naming",
    "three_spaces": "model structure",
    "space_names": "model naming",
    "hard_constraint_capacity": "constraint violated",
    "optimal_choice": "suboptimal choice",
    "choice_stated": "missing deliverable",
}


def load(paths: list[str]) -> list[dict]:
    out = []
    for p in paths:
        data = json.loads(Path(p).read_text())
        out.append(data)
    return out


def fig_score_vs_cost(runs: list[dict]) -> None:
    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    colors = {"gemini-3.8-flash": "#1f77b4", "gemini-3.1-pro": "#d62728"}
    seen_models = []
    for run in runs:
        model = run.get("model", "unknown")
        color = colors.get(model, "#444444")
        seen_models.append(model)
        x = run["total_cost_usd"] / max(1, run["tasks"])
        y = run["mean_score"]
        ax.scatter([x], [y], s=90, color=color, zorder=3, edgecolor="white", linewidth=0.8)
        name = run.get("ablation", run.get("tag", ""))
        ax.annotate(f"{LABEL.get(name, name)}\n{run['tasks']} tasks",
                    (x, y), textcoords="offset points", xytext=(7, 6), fontsize=8)
    # Pareto frontier over the plotted points
    pts = sorted((run["total_cost_usd"] / max(1, run["tasks"]), run["mean_score"]) for run in runs)
    frontier, best = [], -1.0
    for x, y in pts:
        if y > best:
            frontier.append((x, y))
            best = y
    if len(frontier) > 1:
        ax.plot([p[0] for p in frontier], [p[1] for p in frontier],
                linestyle="--", color="#888888", linewidth=1.2, zorder=2, label="Pareto frontier")
        ax.legend(fontsize=8, loc="lower right")
    ax.set_xlabel("cost per task (USD, list prices)")
    ax.set_ylabel("proxy-suite mean score")
    ax.set_ylim(0, 1.05)
    ax.grid(alpha=0.25)
    ax.set_title("Score versus cost: each point is one harness configuration", fontsize=10)
    fig.tight_layout()
    fig.savefig(FIG / "score_vs_cost.png", dpi=160)
    plt.close(fig)


def fig_failure_breakdown(runs: list[dict]) -> None:
    full = next((r for r in runs if r.get("ablation") == "full"), runs[0])
    counts: Counter[str] = Counter()
    per_task: dict[str, int] = {}
    for rec in full["records"]:
        fails = [c for c in rec.get("checks", []) if not c.get("ok")]
        per_task[rec["task"]] = len(fails)
        for c in fails:
            counts[CATEGORY.get(c["name"], c["name"])] += 1
    if not counts:
        counts["no failures"] = 1
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.0, 4.0), gridspec_kw={"width_ratios": [1.15, 1]})
    labels = list(counts)
    values = [counts[k] for k in labels]
    order = sorted(range(len(values)), key=lambda i: values[i])
    ax1.barh([labels[i] for i in order], [values[i] for i in order], color="#c44e52")
    ax1.set_xlabel("failed checks across the suite")
    ax1.set_title(f"Failure modes, {full.get('ablation', 'full')} run", fontsize=10)
    ax1.grid(axis="x", alpha=0.25)

    tasks = list(per_task)
    ax2.bar(tasks, [per_task[t] for t in tasks], color="#4c72b0")
    ax2.set_ylabel("failed checks")
    ax2.set_title("Failures per task", fontsize=10)
    ax2.tick_params(axis="x", rotation=35, labelsize=8)
    ax2.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(FIG / "failure_breakdown.png", dpi=160)
    plt.close(fig)


def _box(ax, xy, text, width=0.26, height=0.1, color="#dfe8f5", edge="#3b5b8c") -> None:
    x, y = xy
    ax.add_patch(FancyBboxPatch((x, y), width, height, boxstyle="round,pad=0.012,rounding_size=0.012",
                                linewidth=1.1, edgecolor=edge, facecolor=color, zorder=2))
    ax.text(x + width / 2, y + height / 2, text, ha="center", va="center", fontsize=8.4, zorder=3,
            wrap=True)


def _arrow(ax, start, end, color="#3b5b8c", style="-|>", rad=0.0) -> None:
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle=style, mutation_scale=11,
                                 linewidth=1.1, color=color, zorder=1,
                                 connectionstyle=f"arc3,rad={rad}"))


def fig_architecture() -> None:
    """One clean flow, no crossing arrows: evaluator -> server -> stages -> done."""
    fig, ax = plt.subplots(figsize=(10.4, 5.4))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.set_title("Verifier-first harness: model turns do the work, checks are free", fontsize=11)

    green = "#e8f0e8", "#4a7a4a"
    blue = "#dfe8f5", "#3b5b8c"
    red = "#f6dede", "#a34a4a"
    grey = "#f2f2f2", "#666666"
    amber = "#fdf3e0", "#a07a2c"

    # top: the evaluator side
    _box(ax, (0.02, 0.79), "evaluator\nprotocol v1 over WebSocket", 0.28, 0.12, *grey)
    _box(ax, (0.36, 0.79), "serve.py\nTaskBridge + request ids", 0.28, 0.12, *green)
    _box(ax, (0.70, 0.79), "budget\ntokens · calls · reserve", 0.28, 0.12, *green)
    _arrow(ax, (0.30, 0.85), (0.36, 0.85))
    _arrow(ax, (0.64, 0.85), (0.70, 0.85))

    # middle: the loop
    _box(ax, (0.02, 0.55), "workspace index\nsummaries cached by mtime", 0.21, 0.13, *amber)
    _box(ax, (0.27, 0.55), "1. planner\nchecklist + deliverable paths", 0.21, 0.13, *blue)
    _box(ax, (0.52, 0.55), "2. actor loop\none action per turn,\ntext or native tools", 0.21, 0.13, *blue)
    _box(ax, (0.77, 0.55), "3. verifier\nzero model calls", 0.21, 0.13, *red)
    _arrow(ax, (0.23, 0.615), (0.27, 0.615))
    _arrow(ax, (0.48, 0.615), (0.52, 0.615))
    _arrow(ax, (0.73, 0.615), (0.77, 0.615))
    _arrow(ax, (0.50, 0.79), (0.12, 0.68), rad=0.12)

    # bottom: repair, tools, delivery
    _box(ax, (0.52, 0.30), "4. bounded repair\nname the failing check,\nre-run at most 2 rounds", 0.21, 0.15, *red)
    _box(ax, (0.77, 0.30), "done frame\ngated on the checklist", 0.21, 0.13, *grey)
    _box(ax, (0.02, 0.28), "tools: exec · pdf text/tables · xlsx · docx · csv · IFC4 · calc(pint)\n"
                           "ledger of every number used", 0.46, 0.11, *green)
    _arrow(ax, (0.855, 0.55), (0.62, 0.45), rad=0.10)
    _arrow(ax, (0.62, 0.45), (0.62, 0.55), rad=0.35, style="-|>")
    _arrow(ax, (0.875, 0.55), (0.875, 0.43))
    _arrow(ax, (0.25, 0.555), (0.25, 0.39), rad=0.0, style="<|-|>")

    ax.text(0.02, 0.985, "model turns per task: 3-6      verification turns: 0", fontsize=9,
            color="#a34a4a", va="top")
    ax.text(0.02, 0.07, "a check is a pure function of disk + instruction, so the critique costs nothing "
                        "and the budget goes into work",
            fontsize=9, color="#444444", va="center")
    fig.tight_layout()
    fig.savefig(FIG / "architecture.png", dpi=160)
    plt.close(fig)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    args = ap.parse_args()
    FIG.mkdir(exist_ok=True)
    runs = load(args.runs)
    fig_score_vs_cost(runs)
    fig_failure_breakdown(runs)
    fig_architecture()
    print(f"wrote {FIG}/score_vs_cost.png, {FIG}/failure_breakdown.png, {FIG}/architecture.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
