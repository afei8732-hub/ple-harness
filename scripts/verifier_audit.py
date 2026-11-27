"""Audit what the deterministic verifier actually found, from the run logs.

    .venv/bin/python scripts/verifier_audit.py /tmp/vfh-runs runs/abl-no-verifier.json

For each task the harness logs the verdict of the first verification pass and of
every repair round. Counting those lines answers the question the ablation table
cannot: how often did the verifier have something concrete to fix before the
answer was delivered, and did the repair close it?

Output: a table on stdout and `results/verifier_audit.json`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
VERDICT = re.compile(r"verify(?:\s+round\s+(\d+))?:\s+(\d+)/(\d+) checks passed(?:,\s+(\d+) hard-constraint failures?)?")
DELIVERED = re.compile(r"delivered after (\d+)s")


def parse_log(path: Path) -> dict:
    rounds = []
    delivered = None
    calls = None
    for line in path.read_text(errors="replace").splitlines():
        m = VERDICT.search(line)
        if m:
            rounds.append({
                "round": int(m.group(1) or 0),
                "passed": int(m.group(2)),
                "total": int(m.group(3)),
                "hard_failures": int(m.group(4) or 0),
            })
        m = DELIVERED.search(line)
        if m:
            delivered = int(m.group(1))
        m = re.search(r"'llm_calls': (\d+)", line)
        if m:
            calls = int(m.group(1))
    return {"rounds": rounds, "delivered_sec": delivered, "llm_calls": calls}


def recompute(tag: str, task: str, workdir: Path, final_message: str) -> dict | None:
    """Run today's verifier over a saved workspace: zero model calls, same disk."""
    from evalsuite.tasks import BY_ID

    spec = BY_ID.get(task)
    if spec is None or not workdir.exists():
        return None

    from vfh import workspace as ws
    from vfh.verify import verify_all

    instruction = spec["instruction"]
    declared = ws.declared_deliverables(instruction)
    paths = [p for p in ws.extract_paths(instruction)
             if not ((workdir / p).exists() and p not in declared)]
    report = verify_all(workdir, instruction, final_message or "done", paths,
                        ws.extract_requirements(instruction), ws.extract_constraints(instruction), "done")
    hard = [i.name for i in report.hard_failures]
    counted = [i for i in report.items if i.status != "skip"]
    return {"passed": sum(1 for i in counted if i.status == "pass"),
            "total": len(counted), "hard": hard}


def record_messages(records: list[Path]) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for path in records:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for rec in data.get("records", []):
            out[(data.get("tag", path.stem), rec.get("task", ""))] = rec.get("final_message", "")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runroot", nargs="?", default="/tmp/vfh-runs")
    ap.add_argument("--records", nargs="*", default=[])
    ap.add_argument("--out", default=str(ROOT / "results" / "verifier_audit.json"))
    args = ap.parse_args()
    root = Path(args.runroot)
    messages = record_messages([Path(p) for p in args.records])

    rows = []
    for log in sorted(root.glob("*/*/server.log")):
        tag, task = log.parts[-3], log.parts[-2]
        info = parse_log(log)
        if not info["rounds"]:
            continue
        first, last = info["rounds"][0], info["rounds"][-1]
        now = recompute(tag, task, root / tag / task / "workspace",
                        messages.get((tag, task), info.get("final_message", "")))
        rows.append({
            "tag": tag,
            "task": task,
            "first_pass_passed": first["passed"],
            "first_pass_total": first["total"],
            "first_pass_hard_failures": first["hard_failures"],
            "repair_rounds": max(0, len(info["rounds"]) - 1),
            "final_hard_failures": last["hard_failures"],
            "delivered_sec": info["delivered_sec"],
            "llm_calls": info["llm_calls"],
            "now_passed": (now or {}).get("passed"),
            "now_total": (now or {}).get("total"),
            "now_hard": (now or {}).get("hard", []),
        })

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    summary = {
        "tasks": len(rows),
        "tasks_with_first_pass_hard_failures": sum(1 for r in rows if r["first_pass_hard_failures"] > 0),
        "hard_failures_caught": sum(r["first_pass_hard_failures"] for r in rows),
        "hard_failures_left_at_delivery": sum(r["final_hard_failures"] for r in rows),
        "tasks_needing_repair": sum(1 for r in rows if r["repair_rounds"] > 0),
        "hard_failures_under_current_verifier": sum(len(r["now_hard"]) for r in rows),
        "rows": rows,
    }
    out.write_text(json.dumps(summary, indent=1), encoding="utf-8")

    print(f"{'tag':<14}{'task':<18}{'first':>7}{'hard':>6}{'repairs':>9}{'final':>7}{'now':>8}")
    for r in rows:
        print(f"{r['tag']:<14}{r['task']:<18}"
              f"{r['first_pass_passed']:>4}/{r['first_pass_total']:<2}"
              f"{r['first_pass_hard_failures']:>6}{r['repair_rounds']:>9}{r['final_hard_failures']:>7}"
              f"{str(r['now_passed']) + '/' + str(r['now_total']):>8}")
    print(f"\n{summary['tasks']} tasks verified; "
          f"{summary['hard_failures_caught']} hard failures caught before delivery; "
          f"{summary['tasks_needing_repair']} tasks went through repair; "
          f"{summary['hard_failures_left_at_delivery']} hard failures left open at delivery; "
          f"{summary['hard_failures_under_current_verifier']} under the current verifier")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
