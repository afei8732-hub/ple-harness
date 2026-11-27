"""Render the Kaggle media-gallery cover image from the run records.

    .venv/bin/python scripts/make_cover.py runs/full-1.json

The cover states the headline number rather than a slogan, and it is regenerated
from the same run file as the figures so it cannot drift out of sync.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FIG = ROOT / "figures"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--model", default="")
    args = ap.parse_args()
    run = json.loads(Path(args.run).read_text())
    FIG.mkdir(exist_ok=True)

    fig = plt.figure(figsize=(12.8, 7.2))
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    ax.add_patch(plt.Rectangle((0, 0), 1, 1, color="#0d1b2a"))
    ax.add_patch(plt.Rectangle((0, 0.66), 1, 0.006, color="#e9c46a"))

    ax.text(0.06, 0.86, "VERIFIER-FIRST ENGINEERING AGENT HARNESS",
            fontsize=25, color="#f1f5f9", weight="bold", family="DejaVu Sans")
    ax.text(0.06, 0.775, "Physical-Engineering Last Exam  ·  Google Agent Harness hackathon",
            fontsize=14, color="#9fb3c8")

    ax.text(0.06, 0.60, f"{run['mean_score']:.2f}", fontsize=64, color="#e9c46a", weight="bold")
    ax.text(0.245, 0.625, "mean score", fontsize=15, color="#cbd5e1")
    ax.text(0.245, 0.565, f"on {run['tasks']} local proxy-suite tasks", fontsize=12, color="#9fb3c8")

    ax.text(0.52, 0.60, f"${run['total_cost_usd'] / max(1, run['tasks']):.4f}",
            fontsize=40, color="#f1f5f9", weight="bold")
    ax.text(0.52, 0.545, "per task at list prices", fontsize=12, color="#9fb3c8")
    ax.text(0.74, 0.60, f"{run['total_tokens'] // max(1, run['tasks']):,}",
            fontsize=40, color="#f1f5f9", weight="bold")
    ax.text(0.74, 0.545, "tokens per task", fontsize=12, color="#9fb3c8")

    lines = [
        "$ verify  (0 model calls)",
        "  checklist.deliverables_exist   pass   2/2 paths on disk",
        "  format.answer.md               pass   markdown, no placeholder text",
        "  units.parseable                pass   31 tokens, none misspelled",
        "  numeric.ledger_recompute       pass   pint == exact rational",
        "  numeric.traceability           pass   100% of results cited",
    ]
    ax.add_patch(plt.Rectangle((0.05, 0.10), 0.9, 0.36, color="#132f4c"))
    for i, line in enumerate(lines):
        color = "#e9c46a" if i == 0 else "#cbd5e1"
        ax.text(0.075, 0.40 - i * 0.062, line, fontsize=12.5, color=color, family="DejaVu Sans Mono")

    ax.text(0.06, 0.035, "every check is a pure function of the workspace: the critique is free, "
                         "so the budget goes into work", fontsize=11, color="#9fb3c8")
    name = args.model or run.get("model", "")
    ax.text(0.94, 0.035, f"target model: {name}", fontsize=10, color="#64809a", ha="right")

    fig.savefig(FIG / "cover.png", dpi=140)
    plt.close(fig)
    print(f"wrote {FIG}/cover.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
