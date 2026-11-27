"""Deterministic verification: what the harness checks before it says done.

Every check here is a pure function of files on disk plus the task text. No model
output is trusted; no check asks a model whether the work is right. The checks
exist because of how PLE tasks are scored:

* hard constraints are gated (`G` in `s = 0.4p + 0.6GO'`), so a safety or
  feasibility violation costs 60% of an item no matter how good the design is;
* most dev tasks are graded at least partly by an LLM judge, so a missing section
  or a placeholder costs points even when the numbers are right;
* deliverables are graded by file format, so a `.docx` that is actually markdown
  in disguise scores zero.

The report is also the input to the repair round: failures are rendered as a
short, numbered list the agent must fix, which is far cheaper than asking a model
to review its own work.
"""

from __future__ import annotations

from pathlib import Path

from .base import STATUS_FAIL, STATUS_PASS, STATUS_SKIP, STATUS_WARN, CheckItem, Report
from .checklist import _readable_texts, check_checklist, check_numeric_constraints
from .format import check_format
from .numeric import check_ledger, check_reported_numbers
from .units import check_units

__all__ = [
    "STATUS_FAIL", "STATUS_PASS", "STATUS_SKIP", "STATUS_WARN", "CheckItem", "Report",
    "verify_all", "check_checklist", "check_format", "check_ledger",
    "check_reported_numbers", "check_units",
]

def verify_all(
    workdir: str | Path,
    instruction: str,
    final_message: str = "",
    deliverables: list[str] | None = None,
    requirements: list[str] | None = None,
    constraints: list[str] | None = None,
    phase: str = "full",
) -> Report:
    """Runs every check and returns one report.

    `phase` is `"final"` (before delivery) or `"mid"` (a cheap subset used after
    the planning step, which only checks that the file index and the deliverable
    list agree).
    """
    root = Path(workdir)
    report = Report(deliverables=list(deliverables or []))
    paths = [p for p in (deliverables or []) if str(p).strip()]
    report.extend(check_checklist(root, instruction, paths, final_message, requirements or []))
    if phase == "mid":
        return report
    report.extend(check_numeric_constraints(_readable_texts(root, paths), constraints or []))
    report.extend(check_format(root, paths))
    report.extend(check_ledger(root))
    report.extend(check_units(root, paths))
    report.extend(check_reported_numbers(root, paths))
    return report
