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
    fig, ax = plt.subplots(figsize=(10.4, 5.6))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.set_title("Verifier-first harness: model calls are the expensive path, checks are free",
                 fontsize=11)

    _box(ax, (0.02, 0.80), "evaluator\n(protocol v1, WebSocket)", color="#f2f2f2", edge="#666666")
    _box(ax, (0.02, 0.62), "task frame:\ninstruction, workdir, limits", color="#f2f2f2", edge="#666666")
    _box(ax, (0.36, 0.80), "serve.py\nTaskBridge", color="#e8f0e8", edge="#4a7a4a")
    _box(ax, (0.36, 0.62), "Budget\ntokens · calls · seconds", color="#e8f0e8", edge="#4a7a4a")

    _box(ax, (0.02, 0.40), "workspace index\ncached summaries", color="#fdf3e0", edge="#a07a2c")
    _box(ax, (0.36, 0.42), "1. planner\nchecklist + deliverable paths", width=0.26, height=0.13)
    _box(ax, (0.68, 0.42), "2. actor loop\none action per turn\n(text or native tools)",
         width=0.28, height=0.13, color="#dfe8f5")
    _box(ax, (0.36, 0.20), "3. verifier (no model calls)\nchecklist · format · units ·\nledger routes A/B · traceability",
         width=0.26, height=0.15, color="#f6dede", edge="#a34a4a")
    _box(ax, (0.68, 0.24), "4. bounded repair\ndescribe failure,\nre-run one round",
         width=0.28, height=0.11, color="#f6dede", edge="#a34a4a")
    _box(ax, (0.02, 0.02), "tools: exec · pdf · xlsx · docx · ifc · calc (pint)\nledger of every number used",
         width=0.62, height=0.11, color="#eef3ee", edge="#4a7a4a")
    _box(ax, (0.68, 0.02), "done frame\ngated on checklist", width=0.28, height=0.11,
         color="#f2f2f2", edge="#666666")

    _arrow(ax, (0.28, 0.85), (0.36, 0.85))
    _arrow(ax, (0.15, 0.80), (0.15, 0.72))
    _arrow(ax, (0.28, 0.67), (0.36, 0.67))
    _arrow(ax, (0.28, 0.45), (0.36, 0.47))
    _arrow(ax, (0.62, 0.48), (0.68, 0.48))
    _arrow(ax, (0.82, 0.42), (0.49, 0.35), rad=-0.12)
    _arrow(ax, (0.49, 0.20), (0.68, 0.28), rad=0.12)
    _arrow(ax, (0.68, 0.30), (0.62, 0.34), rad=0.25)
    _arrow(ax, (0.82, 0.42), (0.96, 0.13), rad=0.22)
    _arrow(ax, (0.33, 0.20), (0.33, 0.13))
    _arrow(ax, (0.69, 0.85), (0.96, 0.13), rad=-0.16, style="-|>")

    ax.text(0.005, 0.99, "model turns: 3-6 per task", fontsize=8, color="#a34a4a", va="top")
    ax.text(0.005, 0.945, "verification turns: 0", fontsize=8, color="#4a7a4a", va="top")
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
