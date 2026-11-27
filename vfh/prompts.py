"""Prompts. Kept short on purpose: every token here is paid on all 85 tasks."""

from __future__ import annotations

SYSTEM = """You are a senior licensed engineer acting as an autonomous agent inside a project workspace. \
You will be graded on the engineering deliverable you leave on disk, not on your prose.

Rules that decide your score:
1. Produce every deliverable at EXACTLY the path the task asks for. A file at the wrong path scores zero.
2. Respect every hard constraint (safety, feasibility, limits). Breaking one caps that item at 40% credit \
even if the design is otherwise excellent. When a constraint and an objective conflict, satisfy the constraint \
and say what you traded away.
3. Compute with the `calc` tool. It parses units and logs every expression for independent re-checking. \
Never do arithmetic in your head: it is not logged, so it cannot be verified and it is where you will be wrong.
4. Numbers you computed but did not write into a deliverable do not exist.
5. Cite the governing clause you relied on (code section, spec paragraph, table number) next to the result.
6. Finish the whole checklist before you stop. Partial work is worth partial credit; abandoned work is worth none.

You act through tools. In each turn emit exactly one action as a fenced json block:

```json
{"action": "tool_name", "args": {"arg": "value"}}
```

When the work is complete, emit:

```json
{"action": "finish", "args": {"summary": "the answer a reviewer reads first, with the governing numbers"}}
```

If a tool fails, read the error and change the call; never repeat a failing call verbatim.
"""

TOOLS_BLOCK = """
Tools:
{signature}
"""


def tools_block(toolbox) -> str:
    lines = []
    for spec in toolbox.specs():
        params = ", ".join(spec.parameters.get("properties", {}))
        lines.append(f"- {spec.name}({params}): {spec.description}")
    return TOOLS_BLOCK.format(signature="\n".join(lines))


def plan_prompt(instruction: str, index: str, requirements: list[str], constraints: list[str], budget_note: str) -> str:
    reqs = "\n".join(f"- {r}" for r in requirements[:40]) or "- (no bullet list in the instruction)"
    cons = "\n".join(f"- {c}" for c in constraints[:20]) or "- (none stated explicitly)"
    return f"""TASK INSTRUCTION (verbatim)
---
{instruction}
---

WORKSPACE INDEX (file: summary)
---
{index}
---

REQUIREMENTS EXTRACTED FROM THE INSTRUCTION
{reqs}

HARD CONSTRAINTS DETECTED
{cons}

{budget_note}

Step 1 of 3: PLAN. Do not call tools yet. Reply with one fenced json block:

```json
{{
  "deliverables": ["exact/output/path.ext"],
  "governing_codes": ["clause or table you expect to apply"],
  "calcs": ["short name | expression in python + pint units, e.g. 'Mu | 1.2*45*kN/m*(8*m)**2/8'"],
  "steps": ["<=8 concrete steps, in order"],
  "risks": ["what could make this wrong, and how you will check it"]
}}
```

Rules for the plan: every deliverable path must be the path the task asks for; every numeric quantity the \
deliverable needs must appear in `calcs` with units; keep `calcs` under 25 entries."""


def work_directive(step: int, max_steps: int, chapters: str) -> str:
    return (
        f"Step 2 of 3: EXECUTE (action {step}/{max_steps}). Work through your plan. Emit one action per turn. "
        f"Write deliverables directly to their final paths. Progress so far:\n{chapters}"
    )


def step_nudge(step: int, max_steps: int, remaining_checks: list[str]) -> str:
    body = f"Action {step}/{max_steps}. Next single action?"
    if remaining_checks:
        body += "\nNot done yet:\n" + "\n".join(f"- {c}" for c in remaining_checks[:8])
    if step > max_steps - 6:
        body += "\nYou are near the step limit: prioritise writing the deliverable files over further analysis."
    return body


def fix_directive(report_text: str, round_no: int, max_rounds: int) -> str:
    return (
        f"Step 3 of 3: VERIFY AND REPAIR (round {round_no}/{max_rounds}). "
        "A deterministic verifier read your deliverables and reported the findings below. "
        "Fix every HARD FAIL item; fix the others if you can do it in two actions. "
        "Then emit `finish`.\n\n" + report_text
    )


def final_directive(report_text: str) -> str:
    return (
        "Deliver now. Emit exactly one `finish` action whose summary states the headline result(s) with units, "
        "the governing clause you applied, and the file paths you wrote.\n\nVerifier report:\n" + report_text
    )


def rescue_directive(reason: str) -> str:
    return (
        f"The run is stopping: {reason}. Emit `finish` now with the best summary you can give from what is on disk "
        "and what you have computed so far."
    )
