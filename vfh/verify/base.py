"""Report types and status constants for the verifier.

Deterministic verification: what the harness checks before it says done.

Every check here is a pure function of files on disk plus the task text. No model
output is trusted; no check asks a model whether the work is right. The checks
exist because of how PLE tasks are scored:

* hard constraints are gated (`G` in `s = 0.4p + 0.6GO'`), so a safety or
  feasibility violation costs 60% of an item no matter how good the design is;
* 17 of the 29 dev tasks are graded at least partly by an LLM judge, so a
  missing section or a placeholder costs points even when the numbers are right;
* deliverables are graded by file format, so a `.docx` that is actually markdown
  in disguise scores zero.

The report is also the input to the repair round: failures are rendered as a
short, numbered list that the agent must fix, which is far cheaper than asking a
model to review its own work.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

STATUS_FAIL = "fail"
STATUS_WARN = "warn"
STATUS_PASS = "pass"
STATUS_SKIP = "skip"


@dataclasses.dataclass
class CheckItem:
    name: str
    status: str
    detail: str = ""
    hard: bool = False  # a hard constraint: must be fixed before delivery

    @property
    def failed(self) -> bool:
        return self.status == STATUS_FAIL

    def as_dict(self) -> dict:
        return {"name": self.name, "status": self.status, "detail": self.detail, "hard": self.hard}


@dataclasses.dataclass
class Report:
    items: list[CheckItem] = dataclasses.field(default_factory=list)
    deliverables: list[str] = dataclasses.field(default_factory=list)
    round: int = 0

    def add(self, name: str, status: str, detail: str = "", hard: bool = False) -> None:
        self.items.append(CheckItem(name=name, status=status, detail=detail, hard=hard))

    def extend(self, items: list[CheckItem]) -> None:
        self.items.extend(items)

    @property
    def failures(self) -> list[CheckItem]:
        return [i for i in self.items if i.failed]

    @property
    def hard_failures(self) -> list[CheckItem]:
        return [i for i in self.items if i.failed and i.hard]

    @property
    def ok(self) -> bool:
        return not self.failures

    def summary(self) -> str:
        n = len(self.items)
        failed = len(self.failures)
        hard = len(self.hard_failures)
        return f"{n - failed}/{n} checks passed" + (f", {hard} hard-constraint failures" if hard else "")

    def render(self, limit: int = 24) -> str:
        lines: list[str] = []
        for item in self.items:
            if item.status in (STATUS_PASS, STATUS_SKIP):
                continue
            tag = "HARD FAIL" if (item.failed and item.hard) else item.status.upper()
            lines.append(f"[{tag}] {item.name}: {item.detail}")
        return "\n".join(lines[:limit]) if lines else "all checks passed"

    def as_dict(self) -> dict:
        return {
            "ok": self.ok,
            "summary": self.summary(),
            "deliverables": self.deliverables,
            "items": [i.as_dict() for i in self.items],
        }

    def to_json(self) -> str:
        return json.dumps(self.as_dict(), indent=1)
