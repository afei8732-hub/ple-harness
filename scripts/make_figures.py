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


REQUIRED = ("tag", "model", "ablation", "tasks", "mean_score", "total_cost_usd", "total_tokens")


def load(paths: list[str]) -> list[dict]:
    """Only run records: `results/*.json` also holds the verifier audit."""
    out = []
    for p in paths:
        data = json.loads(Path(p).read_text())
        if all(k in data for k in REQUIRED):
            out.append(data)
    return out


def _run_label(run: dict) -> str:
    tag = run.get("tag", "")
    kind = run.get("ablation", "full")
    base = LABEL.get(kind, kind)
    return f"{base}\n({tag})"


def fig_score_vs_cost(runs: list[dict]) -> None:
    """Two panels, because the honest picture here is a saturating score axis.

    Left: score against cost per task, log x - on this suite everything lands on
    1.00, so cost is the only axis that still separates configurations. Right: the
    cost per task itself, split into tokens and dollars, which is what a submission
    actually spends.
    """
    fig, (ax, ax2) = plt.subplots(1, 2, figsize=(10.6, 4.2), gridspec_kw={"width_ratios": [1, 1]})
    colors = {"gemini-3.8-flash": "#1f77b4", "gemini-3.1-pro": "#d62728"}
    for run in runs:
        model = run.get("model", "unknown")
        x = run["total_cost_usd"] / max(1, run["tasks"])
        y = run["mean_score"]
        ax.scatter([x], [y], s=90, color=colors.get(model, "#444444"), zorder=3,
                   edgecolor="white", linewidth=0.8)
        ax.annotate(f"{run.get('tag', '')}\n{model.split('-')[-1]}, {run['tasks']} tasks",
                    (x, y), textcoords="offset points", xytext=(7, -14), fontsize=7.5)
    ax.axhline(1.0, linestyle=":", color="#888888", linewidth=1)
    ax.margins(x=0.45, y=0.12)
    ax.set_xscale("log")
    ax.set_xlabel("cost per task (USD, list prices, log scale)")
    ax.set_ylabel("proxy-suite mean score")
    ax.set_ylim(0, 1.12)
    ax.grid(alpha=0.25, which="both")
    ax.set_title("Score saturates; cost is the axis that still moves", fontsize=10)

    order = sorted(runs, key=lambda r: r["total_cost_usd"] / max(1, r["tasks"]))
    names = [r.get("tag", "") for r in order]
    toks = [r["total_tokens"] / max(1, r["tasks"]) / 1000 for r in order]
    bars = ax2.barh(names, toks, color=[colors.get(r.get("model", ""), "#888888") for r in order])
    for bar, r in zip(bars, order):
        cost = r["total_cost_usd"] / max(1, r["tasks"])
        ax2.text(bar.get_width() + 0.6, bar.get_y() + bar.get_height() / 2,
                 f"${cost:.4f}/task", va="center", fontsize=8)
    ax2.set_xlabel("tokens per task (thousands)")
    ax2.set_xlim(0, max(toks) * 1.35)
    ax2.grid(axis="x", alpha=0.25)
    ax2.set_title("What each configuration spends per task", fontsize=10)
    fig.tight_layout()
    fig.savefig(FIG / "score_vs_cost.png", dpi=160)
    plt.close(fig)


def fig_failure_breakdown(runs: list[dict], audit: dict | None = None) -> None:
    """What failed, and what the verifier itself got wrong before it was fixed."""
    counts: Counter[str] = Counter()
    for run in runs:
        for rec in run["records"]:
            if rec.get("error"):
                continue
            for c in rec.get("checks", []):
                if not c.get("ok"):
                    counts[CATEGORY.get(c["name"], c["name"])] += 1
    if not counts:
        counts["no failures"] = 1

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.6, 4.0), gridspec_kw={"width_ratios": [1, 1.25]})
    labels = list(counts)
    values = [counts[k] for k in labels]
    order = sorted(range(len(values)), key=lambda i: values[i])
    ax1.barh([labels[i] for i in order], [values[i] for i in order], color="#c44e52")
    ax1.set_xlabel("failed grader checks (completed tasks)")
    ax1.set_title("Failure modes across every completed run", fontsize=10)
    ax1.grid(axis="x", alpha=0.25)

    rows = (audit or {}).get("rows", [])
    by_tag: dict[str, dict[str, int]] = {}
    for r in rows:
        agg = by_tag.setdefault(r["tag"], {"first": 0, "final": 0, "now": 0})
        agg["first"] += r["first_pass_hard_failures"]
        agg["final"] += r["final_hard_failures"]
        agg["now"] += len(r.get("now_hard", []))
    tags = list(by_tag)
    idx = range(len(tags))
    ax2.bar([i - 0.27 for i in idx], [by_tag[t]["first"] for t in tags], width=0.27,
            label="first pass (as logged)", color="#dd8452")
    ax2.bar(list(idx), [by_tag[t]["final"] for t in tags], width=0.27,
            label="at delivery (as logged)", color="#c44e52")
    ax2.bar([i + 0.27 for i in idx], [by_tag[t]["now"] for t in tags], width=0.27,
            label="today's checker", color="#55a868")
    ax2.set_xticks(list(idx))
    ax2.set_xticklabels(tags, rotation=30, ha="right", fontsize=7.5)
    ax2.set_ylabel("hard failures, summed over attempts")
    ax2.set_title("Verifier verdicts per run, before and after fixing the checker", fontsize=10)
    ax2.legend(fontsize=7.5, frameon=False)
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
    ap.add_argument("--audit", default=str(ROOT / "results" / "verifier_audit.json"))
    args = ap.parse_args()
    FIG.mkdir(exist_ok=True)
    runs = load(args.runs)
    fig_score_vs_cost(runs)
    audit_path = Path(args.audit)
    audit = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else None
    fig_failure_breakdown(runs, audit)
    fig_architecture()
    print(f"wrote {FIG}/score_vs_cost.png, {FIG}/failure_breakdown.png, {FIG}/architecture.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
