"""The agent loop: plan -> execute -> verify -> repair -> deliver.

The loop is deliberately boring and bounded. What makes it a *verifier-first*
harness is the shape of the budget it spends:

    plan (1 call) -> execute (n calls) -> verify (0 calls, deterministic)
                  -> repair (<=2 rounds) -> deliver (1 call)

and the rule that it will not send `done` while a hard check fails, unless the
clock or the token budget runs out first - in which case it delivers what exists
and says so. Two properties follow, and both are measured in `docs/results/`:

* the deterministic verifier spends zero tokens, so the harness gets most of the
  benefit of a critic at none of the cost of a second model;
* when the model is small, the repair round is where most of the score comes from,
  because the failures it fixes (missing file, wrong format, unlogged arithmetic)
  are exactly the ones a small model makes.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import prompts, workspace
from .budget import Budget
from .config import Config
from .llm import AuthError, LLM, ModelError, Reply, ToolCall, parse_text_action
from .tools import ToolBox
from .verify import STATUS_FAIL, Report, verify_all
from .verify.numeric import read_ledger

log = logging.getLogger("vfh.agent")

MAX_INSTRUCTION_CHARS = 40_000
NO_ACTION_LIMIT = 3


# --------------------------------------------------------------------------
@dataclass
class Plan:
    deliverables: list[str] = field(default_factory=list)
    calcs: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    risks: list[str] = field(default_factory=list)
    governing_codes: list[str] = field(default_factory=list)
    raw: dict = field(default_factory=dict)

    @classmethod
    def from_reply(cls, text: str, fallback_deliverables: list[str]) -> "Plan":
        data = _extract_json_object(text) or {}
        plan = cls(
            deliverables=[str(x) for x in data.get("deliverables") or [] if str(x).strip()],
            calcs=[str(x) for x in data.get("calcs") or [] if str(x).strip()],
            steps=[str(x) for x in data.get("steps") or [] if str(x).strip()],
            risks=[str(x) for x in data.get("risks") or [] if str(x).strip()],
            governing_codes=[str(x) for x in data.get("governing_codes") or []],
            raw=data if isinstance(data, dict) else {},
        )
        if not plan.deliverables:
            plan.deliverables = list(fallback_deliverables)
        return plan

    def render(self) -> str:
        def block(title: str, items: list[str]) -> str:
            if not items:
                return ""
            return f"{title}:\n" + "\n".join(f"  - {i}" for i in items[:12])
        parts = [
            block("Deliverables", self.deliverables),
            block("Calculations to log", self.calcs),
            block("Steps", self.steps),
            block("Governing codes", self.governing_codes),
        ]
        return "\n".join(p for p in parts if p)


def _extract_json_object(text: str) -> dict | None:
    import re
    if not text:
        return None
    for match in re.finditer(r"\{.*\}", text, re.S):
        try:
            obj = json.loads(match.group(0))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


class Conversation:
    """Message list with hard context compaction.

    Old tool observations are the part of the context that grows without bound, so
    they are replaced by a one-line digest once the window fills. The task, the
    plan and the latest observations are never dropped.
    """

    def __init__(self, system: str, keep_observations: int = 8) -> None:
        self.system = system
        self.keep = max(2, keep_observations)
        self.messages: list[dict] = [{"role": "system", "content": system}]
        self._observations: list[int] = []

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, reply: Reply) -> None:
        self.messages.append(reply.as_message())

    def add_observation(self, text: str, native_id: str | None = None) -> None:
        if native_id:
            self.messages.append({"role": "tool", "tool_call_id": native_id, "content": text})
        else:
            self.messages.append({"role": "user", "content": f"OBSERVATION\n{text}"})
        self._observations.append(len(self.messages) - 1)
        self.compact()

    def compact(self) -> None:
        stale = self._observations[: max(0, len(self._observations) - self.keep)]
        for idx in stale:
            msg = self.messages[idx]
            content = msg.get("content") or ""
            digest = content.replace("\n", " ⏎ ")[:160]
            msg["content"] = f"OBSERVATION (compacted, {len(content)} chars): {digest}…"
        self._observations = self._observations[-self.keep:]

    def chars(self) -> int:
        return sum(len(str(m.get("content") or "")) for m in self.messages)


# --------------------------------------------------------------------------
class Harness:
    """Runs one task end to end and returns the final message."""

    def __init__(
        self,
        cfg: Config,
        bridge,
        toolbox: ToolBox,
        budget: Budget,
        llm: LLM | None = None,
    ) -> None:
        self.cfg = cfg
        self.bridge = bridge
        self.toolbox = toolbox
        self.budget = budget
        self.llm = llm or LLM(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            model=cfg.model,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
            timeout=cfg.request_timeout,
        )
        self.spec = bridge.spec
        self.workdir = self.spec.workdir
        self.instruction = self.spec.instruction
        self.requirements = workspace.extract_requirements(self.instruction)
        self.constraints = workspace.extract_constraints(self.instruction)
        self.planned_paths = workspace.extract_paths(self.instruction)
        self.declared = workspace.declared_deliverables(self.instruction)
        self.plan = Plan(deliverables=list(self.planned_paths))
        self.report = Report()
        self.no_action_streak = 0
        self.chapters: list[str] = []
        self.trace: list[dict] = []

    # ----- logging --------------------------------------------------------
    async def say(self, message: str, level: str = "info") -> None:
        log.log(getattr(logging, level.upper(), logging.INFO), message)
        try:
            await self.bridge.log(message, level)
        except Exception:  # noqa: BLE001
            pass

    # ----- model call -----------------------------------------------------
    async def ask(self, conv: Conversation) -> Reply | None:
        if not self.budget.check():
            await self.say(f"stopping: {self.budget.stop_reason}", "warning")
            return None
        try:
            reply = await self.llm.complete(
                conv.messages, tools=self.toolbox.native_specs(), tool_mode=self.cfg.tool_mode
            )
        except AuthError as exc:
            # 401/403: no retry, no fallback -- report it and stop spending
            await self.say(f"model authentication failed, stopping: {exc}", "error")
            self.budget.stop_reason = f"auth: {exc}"
            return None
        except ModelError as exc:
            await self.say(f"model call failed: {exc}", "error")
            self.budget.stop_reason = f"model: {exc}"
            return None
        self.budget.charge_llm(reply.prompt_tokens, reply.completion_tokens)
        try:
            await self.bridge.usage(reply.prompt_tokens, reply.completion_tokens, self.cfg.model)
        except Exception:  # noqa: BLE001
            pass
        self.trace.append({
            "phase": self.budget.phase,
            "prompt_tokens": reply.prompt_tokens,
            "completion_tokens": reply.completion_tokens,
            "mode": reply.mode,
        })
        return reply

    # ----- actions --------------------------------------------------------
    def _action_from(self, reply: Reply) -> tuple[ToolCall | None, str]:
        if reply.tool_calls:
            call = reply.tool_calls[0]
            return call, call.name
        names = [s.name for s in self.toolbox.specs()] + ["finish"]
        return parse_text_action(reply.text, names), ""

    async def _execute(self, call: ToolCall) -> str:
        result = await self.toolbox.call(call.name, call.args)
        note = f"{call.name}({_arg_digest(call.args)}) -> {_first_line(result)}"
        self.chapters.append(note)
        self.chapters = self.chapters[-10:]
        return result

    def _drop_inputs(self, paths: list[str]) -> list[str]:
        """Inputs are given, not produced: an existing file named in prose is not a deliverable.

        Without this the verifier demands a `format` check on every fixture the
        instruction happens to mention, and spends repair rounds on a file the
        task handed over.
        """
        kept = []
        for p in paths:
            try:
                exists = (Path(self.workdir) / p).exists()
            except OSError:
                exists = False
            if exists and p not in self.declared:
                continue
            kept.append(p)
        return kept

    # ----- phases ---------------------------------------------------------
    def build_index(self) -> tuple[str, list]:
        entries = workspace.scan(self.workdir)
        summaries = {e.rel: workspace.summarize(e.abs) for e in entries[:400]}
        index = workspace.render_index(entries, summaries)
        return index, entries

    async def run(self) -> str:
        started = time.time()
        index, entries = self.build_index()
        self.planned_paths = self._drop_inputs(self.planned_paths)
        await self.say(
            f"workspace {self.workdir}: {len(entries)} files; model {self.cfg.model}; "
            f"tool_mode {self.cfg.tool_mode}"
        )

        instruction = self.instruction
        if len(instruction) > MAX_INSTRUCTION_CHARS:
            instruction = instruction[:MAX_INSTRUCTION_CHARS] + "\n…[instruction truncated by the harness]"

        system = prompts.SYSTEM + (prompts.tools_block(self.toolbox) if self.cfg.use_tools else "")
        conv = Conversation(system, self.cfg.context_keep_observations)

        budget_note = self._budget_note()
        if self.cfg.use_planner:
            self.budget.set_phase("plan")
            conv.add_user(prompts.plan_prompt(instruction, index, self.requirements, self.constraints, budget_note))
            reply = await self.ask(conv)
            if reply is not None:
                conv.add_assistant(reply)
                self.plan = Plan.from_reply(reply.text, self.planned_paths)
                await self.say("plan: " + self.plan.render().replace("\n", " | ")[:1500])
                conv.add_user("Plan accepted.\n\n" + self.plan.render() + "\n\n" + prompts.work_directive(
                    1, self.cfg.max_steps, "(nothing yet)"))
        else:
            self.plan = Plan(deliverables=list(self.planned_paths), steps=["work directly"])
            conv.add_user(f"TASK INSTRUCTION (verbatim)\n---\n{instruction}\n---\n\n"
                          f"WORKSPACE INDEX\n{index}\n\n" + prompts.work_directive(1, self.cfg.max_steps, "(nothing yet)"))

        if self.plan.deliverables:
            self.planned_paths = _unique(self.plan.deliverables + self.planned_paths)

        summary = await self._execute_phase(conv, index, entries)
        if self.cfg.use_verifier:
            summary = await self._verify_phase(conv, summary)
        final = self._compose_final(summary, entries)
        self.budget.mark_phase_time("done")
        self._dump_report()
        await self.say(f"delivered after {time.time() - started:.0f}s: {self.report.summary()}")
        return final

    async def _execute_phase(self, conv: Conversation, index: str, entries) -> str:
        self.budget.set_phase("work")
        summary = ""
        step = 0
        while step < self.cfg.max_steps:
            if not self.budget.check():
                break
            step += 1
            if step > 1:
                conv.add_user(prompts.step_nudge(step, self.cfg.max_steps, self._remaining(entries)))
            reply = await self.ask(conv)
            if reply is None:
                break
            conv.add_assistant(reply)
            call, _ = self._action_from(reply)
            if call is not None and call.name == "finish":
                summary = str(call.args.get("summary") or reply.text or "").strip()
                await self.say(f"model finished at step {step}")
                break
            if call is None:
                self.no_action_streak += 1
                conv.add_observation(
                    "No action found in that turn. Emit exactly one fenced json block, "
                    'e.g. {"action": "exec", "args": {"cmd": "ls -la"}}.'
                )
                if self.no_action_streak >= NO_ACTION_LIMIT:
                    break
                continue
            self.no_action_streak = 0
            result = await self._execute(call)
            native_id = "call_0" if reply.tool_calls else None
            conv.add_observation(f"{result}", native_id=native_id)
        if not summary:
            summary = await self._ask_for_finish(conv)
        return summary

    async def _verify_phase(self, conv: Conversation, summary: str) -> str:
        self.budget.set_phase("verify")
        self.report = self._verify()
        await self.say(f"verify: {self.report.summary()}")
        rounds = 0
        while self.report.hard_failures and rounds < self.cfg.verify_rounds:
            if not self.budget.check():
                break
            rounds += 1
            self.budget.set_phase(f"repair{rounds}")
            conv.add_user(prompts.fix_directive(self.report.render(), rounds, self.cfg.verify_rounds))
            for _ in range(6):
                if not self.budget.check():
                    break
                reply = await self.ask(conv)
                if reply is None:
                    break
                conv.add_assistant(reply)
                call, _ = self._action_from(reply)
                if call is not None and call.name == "finish":
                    text = str(call.args.get("summary") or "").strip()
                    if text:
                        summary = text
                    break
                if call is None:
                    conv.add_observation('No action found. Emit one json block or `finish`.')
                    continue
                result = await self._execute(call)
                conv.add_observation(result, native_id="call_0" if reply.tool_calls else None)
            self.report = self._verify()
            await self.say(f"verify round {rounds}: {self.report.summary()}")
        return summary

    def _verify(self) -> Report:
        return verify_all(
            workdir=self.workdir,
            instruction=self.instruction,
            final_message=" ".join(self.chapters[-3:]),
            deliverables=self.planned_paths,
            requirements=self.requirements,
            constraints=self.constraints,
        )

    async def _ask_for_finish(self, conv: Conversation) -> str:
        report_text = self.report.render() if self.report.items else "no verifier report yet"
        conv.add_user(prompts.final_directive(report_text))
        reply = await self.ask(conv)
        if reply is None:
            return ""
        call, _ = self._action_from(reply)
        if call is not None and call.name == "finish":
            return str(call.args.get("summary") or reply.text or "").strip()
        return (reply.text or "").strip()

    # ----- final message --------------------------------------------------
    def _dump_report(self) -> None:
        """Leave the verifier verdict in the workspace: it is evidence, not just a log line."""
        root = getattr(self.bridge, "workdir", "") or getattr(
            getattr(self.bridge, "spec", None), "workdir", "")
        if not root:
            return
        try:
            path = Path(root) / "_vfh" / "report.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                "report": self.report.as_dict() if self.report.items else {},
                "budget": self.budget.report(),
                "plan": {"deliverables": self.plan.deliverables, "codes": self.plan.codes},
            }, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001 - evidence dump must never break delivery
            pass

    def _compose_final(self, summary: str, entries) -> str:
        summary = (summary or "").strip()
        entries_ledger = read_ledger(Path(self.workdir))
        lines: list[str] = []
        if summary:
            lines.append(summary)
        if self.plan.deliverables:
            lines.append("\nDeliverables written:\n" + "\n".join(f"- {p}" for p in self.plan.deliverables[:20]))
        if entries_ledger:
            lines.append("\nKey results:")
            for e in entries_ledger[:12]:
                unit = e.get("units") or ""
                name = e.get("name") or e.get("expr")
                lines.append(f"- {name} = {float(e.get('magnitude', 0)):.6g} {unit}".rstrip())
        if self.report.items:
            lines.append(
                f"\nSelf-check: {self.report.summary()}."
                + ("" if self.report.ok else " Open items: " + "; ".join(
                    f"{i.name} ({i.status})" for i in self.report.failures[:5]))
            )
        if self.budget.stop_reason:
            lines.append(f"\nStopped early: {self.budget.stop_reason}")
        text = "\n".join(lines).strip()
        if len(text) < 40:
            text = (f"{self.cfg.incomplete_marker}: the run produced no final summary. "
                    f"Files present: " + ", ".join(e.rel for e in entries[:12]))
        return text[:200_000]

    def _budget_note(self) -> str:
        left = self.budget.seconds_left()
        bits = [f"Budget: at most {self.cfg.max_llm_calls} model calls, {self.cfg.max_steps} actions."]
        if left is not None:
            bits.append(f"About {left / 60:.0f} minutes of wall clock remain for this task.")
        bits.append("Cheap actions first; avoid reading large binaries in full.")
        return " ".join(bits)

    def _remaining(self, entries) -> list[str]:
        out: list[str] = []
        for path in self.planned_paths:
            p = self.toolbox.resolve(path)
            if not p.exists():
                out.append(f"deliverable missing: {path}")
        if not out and self.planned_paths:
            out.append("all planned deliverables exist; verify their content and finish")
        return out


def _unique(items: list[str]) -> list[str]:
    seen: list[str] = []
    for i in items:
        if i and i not in seen:
            seen.append(i)
    return seen


def _arg_digest(args: dict, limit: int = 70) -> str:
    text = json.dumps({k: (v if not isinstance(v, str) else v[:60]) for k, v in (args or {}).items()},
                      ensure_ascii=False)
    return text[:limit]


def _first_line(text: str, limit: int = 90) -> str:
    first = (text or "").strip().splitlines()[0] if (text or "").strip() else "(empty)"
    return first[:limit]
