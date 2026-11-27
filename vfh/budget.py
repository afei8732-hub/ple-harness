"""Budget and cost accounting.

Every model call and every `exec` the harness makes is charged here first. The
agent loop asks `Budget.exhausted()` before each step, so a task can never run
past its own time floor or token ceiling: the harness would rather deliver a
partly finished package than be killed mid-write and deliver nothing.

The point of tracking cost explicitly is the competition's ranking: entries are
compared on the performance-cost Pareto frontier, so a harness that reaches the
same score with half the tokens is strictly better. `Score vs cost` numbers in
`docs/results/` come from this module.
"""

from __future__ import annotations

import dataclasses
import time
from typing import Any


@dataclasses.dataclass
class Usage:
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    exec_calls: int = 0
    tool_bytes: int = 0
    retries: int = 0
    started: float = dataclasses.field(default_factory=time.time)
    phases: dict[str, int] = dataclasses.field(default_factory=dict)
    calls_by_phase: dict[str, int] = dataclasses.field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def as_dict(self) -> dict[str, Any]:
        return {
            "llm_calls": self.llm_calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "exec_calls": self.exec_calls,
            "tool_bytes": self.tool_bytes,
            "retries": self.retries,
            "phases": dict(self.phases),
            "calls_by_phase": dict(self.calls_by_phase),
        }


class Budget:
    """Hard ceilings plus a wall-clock floor derived from the task's time limit."""

    def __init__(
        self,
        max_llm_calls: int = 64,
        max_total_tokens: int = 900_000,
        max_exec_calls: int = 220,
        price: tuple[float, float] = (0.075, 0.30),
        agent_timeout_sec: float | None = None,
        reserve_sec: float = 180.0,
        clock=time.monotonic,
    ) -> None:
        self.max_llm_calls = max_llm_calls
        self.max_total_tokens = max_total_tokens
        self.max_exec_calls = max_exec_calls
        self.price_in, self.price_out = price
        self.reserve_sec = reserve_sec
        self.usage = Usage()
        self._clock = clock
        self._deadline = None if agent_timeout_sec is None else clock() + max(
            0.0, float(agent_timeout_sec) - reserve_sec
        )
        self.phase = "start"
        self.stop_reason = ""

    # ----- accounting -----------------------------------------------------
    def set_phase(self, phase: str) -> None:
        self.phase = phase

    def charge_llm(self, prompt_tokens: int, completion_tokens: int, phase: str | None = None) -> None:
        phase = phase or self.phase
        u = self.usage
        u.llm_calls += 1
        u.prompt_tokens += max(0, int(prompt_tokens))
        u.completion_tokens += max(0, int(completion_tokens))
        u.calls_by_phase[phase] = u.calls_by_phase.get(phase, 0) + 1

    def charge_exec(self, output_bytes: int = 0) -> None:
        self.usage.exec_calls += 1
        self.usage.tool_bytes += max(0, int(output_bytes))

    def charge_retry(self) -> None:
        self.usage.retries += 1

    def mark_phase_time(self, phase: str) -> None:
        self.usage.phases[phase] = int(time.time() - self.usage.started)

    # ----- limits ---------------------------------------------------------
    def seconds_left(self) -> float | None:
        if self._deadline is None:
            return None
        return self._deadline - self._clock()

    def exhausted(self) -> str:
        """Returns "" when there is room left, else the reason we must stop."""
        u = self.usage
        if u.llm_calls >= self.max_llm_calls:
            return f"llm_calls={u.llm_calls} reached max_llm_calls={self.max_llm_calls}"
        if u.total_tokens >= self.max_total_tokens:
            return f"tokens={u.total_tokens} reached max_total_tokens={self.max_total_tokens}"
        if u.exec_calls >= self.max_exec_calls:
            return f"exec_calls={u.exec_calls} reached max_exec_calls={self.max_exec_calls}"
        left = self.seconds_left()
        if left is not None and left <= 0:
            return f"wall clock: reserve of {self.reserve_sec:.0f}s reached"
        return ""

    def check(self) -> bool:
        reason = self.exhausted()
        if reason:
            self.stop_reason = reason
            return False
        return True

    # ----- reporting ------------------------------------------------------
    def cost_usd(self) -> float:
        u = self.usage
        return (
            u.prompt_tokens / 1e6 * self.price_in
            + u.completion_tokens / 1e6 * self.price_out
        )

    def report(self) -> dict[str, Any]:
        d = self.usage.as_dict()
        d["cost_usd"] = round(self.cost_usd(), 6)
        d["stop_reason"] = self.stop_reason
        d["wall_sec"] = round(time.time() - self.usage.started, 1)
        d["seconds_left"] = None if self.seconds_left() is None else round(self.seconds_left(), 1)
        return d
