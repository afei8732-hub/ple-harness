"""Agent-loop tests with a scripted model, so the loop is tested without a network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vfh.agent import Conversation, Harness, Plan
from vfh.budget import Budget
from vfh.config import Config
from vfh.llm import Reply, ToolCall
from vfh.localbridge import LocalBridge
from vfh.tools import ToolBox

INSTRUCTION = """# Base shear
Compute the seismic base shear and write `out/answer.md`.

## Deliverables
- `out/answer.md`

Constraints:
- Drift shall not exceed 2.5 in.
"""

PLAN = {
    "deliverables": ["out/answer.md"],
    "governing_codes": ["ASCE 7-22 12.8.7"],
    "calcs": ["V | 0.5*1.0*2.5*kN"],
    "steps": ["compute V", "write the memo"],
    "risks": ["unit slip"],
}


class ScriptedLLM:
    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self.seen: list[list[dict]] = []

    async def complete(self, messages, tools=None, tool_mode="auto"):
        self.seen.append([dict(m) for m in messages])
        idx = min(self.calls, len(self.script) - 1)
        self.calls += 1
        step = self.script[idx]
        if callable(step):
            return step(messages)
        return step

    async def aclose(self):
        return None


def planner_reply() -> Reply:
    return Reply(text="```json\n" + json.dumps(PLAN) + "\n```", mode="text")


def action(tool: str, **args) -> Reply:
    return Reply(text="```json\n" + json.dumps({"action": tool, "args": args}) + "\n```", mode="text")


def finish(text: str) -> Reply:
    return action("finish", summary=text)


def _harness(tmp_path: Path, script, **cfg_kw) -> tuple[Harness, ScriptedLLM, Budget]:
    cfg = Config(base_url="http://localhost/v1", api_key="x", use_planner=True, use_verifier=True,
                 max_steps=12, **cfg_kw)
    bridge = LocalBridge(workdir=tmp_path, instruction=INSTRUCTION, agent_timeout_sec=None)
    budget = Budget(max_llm_calls=cfg.max_llm_calls)
    toolbox = ToolBox(bridge, str(tmp_path), budget)
    llm = ScriptedLLM(script)
    return Harness(cfg, bridge, toolbox, budget, llm=llm), llm, budget


@pytest.mark.asyncio
async def test_happy_path_writes_and_verifies(tmp_path: Path):
    script = [
        planner_reply(),
        action("calc", name="V", expr="0.5*1.0*2.5*kN"),
        action("write_file", path="out/answer.md",
               content="# Base shear\n\nV = 1.25 kN by ASCE 7-22 12.8.7.\nDrift 1.8 in, under the 2.5 in limit.\n"),
        finish("Base shear V = 1.25 kN per ASCE 7-22 12.8.7; drift 1.8 in is within the 2.5 in limit."),
    ]
    agent, llm, budget = _harness(tmp_path, script)
    final = await agent.run()
    assert (tmp_path / "out" / "answer.md").exists()
    assert "1.25 kN" in final
    assert llm.calls == 4
    assert agent.plan.deliverables == ["out/answer.md"]
    assert agent.report.ok or not agent.report.hard_failures
    assert budget.usage.llm_calls == 4


@pytest.mark.asyncio
async def test_repair_round_fixes_a_missing_deliverable(tmp_path: Path):
    # finishes twice with nothing on disk: the verifier must force a repair
    script = [planner_reply(), finish("All done, the answer memo is written."),
              action("write_file", path="out/answer.md",
                     content="# Base shear\n\nV = 1.25 kN per ASCE 7-22 12.8.7 and drift is 1.8 in "
                             "against a 2.5 in limit, so the frame is adequate.\n"),
              finish("Base shear V = 1.25 kN per ASCE 7-22 12.8.7; the file out/answer.md is written.")]
    agent, llm, _ = _harness(tmp_path, script)
    final = await agent.run()
    assert (tmp_path / "out" / "answer.md").exists()
    assert not agent.report.hard_failures
    assert "out/answer.md" in final
    # the repair directive was actually sent to the model
    assert any("VERIFY AND REPAIR" in str(msg.get("content", ""))
               for call in llm.seen for msg in call)


@pytest.mark.asyncio
async def test_budget_exhaustion_still_delivers(tmp_path: Path):
    script = [planner_reply()] + [action("exec", cmd="echo tick")] * 10
    agent, llm, budget = _harness(tmp_path, script, max_llm_calls=3)
    final = await agent.run()
    assert budget.stop_reason
    assert final and "stopped" in final.lower()


@pytest.mark.asyncio
async def test_prose_only_model_is_nudged_then_finished(tmp_path: Path):
    script = [planner_reply(), Reply(text="I think the answer is 42."), Reply(text="Still thinking."),
              Reply(text="No action here either."), finish("Base shear is 42 kN.")]
    agent, llm, _ = _harness(tmp_path, script)
    final = await agent.run()
    assert "42" in final
    nudges = [msg for call in llm.seen for msg in call
              if "No action found" in str(msg.get("content", ""))]
    assert nudges, "the loop must tell the model its turn had no action"


@pytest.mark.asyncio
async def test_native_tool_calls_are_used_when_present(tmp_path: Path):
    script = [
        planner_reply(),
        Reply(tool_calls=[ToolCall("write_file", {"path": "out/answer.md",
                                                 "content": "# Memo\n\nV = 3 kN per ASCE 7-22.\n"})],
              mode="native"),
        finish("Wrote out/answer.md with V = 3 kN."),
    ]
    agent, _, _ = _harness(tmp_path, script)
    await agent.run()
    assert (tmp_path / "out" / "answer.md").read_text().startswith("# Memo")


def test_plan_parsing_falls_back_to_instruction_paths():
    plan = Plan.from_reply("no json here", ["a.md"])
    assert plan.deliverables == ["a.md"]
    plan = Plan.from_reply('```json\n{"deliverables": ["b.xlsx"], "calcs": ["x | 1*m"]}\n```', ["a.md"])
    assert plan.deliverables == ["b.xlsx"] and plan.calcs == ["x | 1*m"]
    assert "Deliverables" in plan.render()


def test_conversation_compaction_keeps_the_recent_observations():
    conv = Conversation("sys", keep_observations=3)
    conv.add_user("task")
    for i in range(10):
        conv.add_observation(f"observation {i} " + "x" * 500)
    contents = [str(m.get("content")) for m in conv.messages]
    assert "compacted" in contents[2]
    assert "observation 9" in contents[-1]
    assert sum("compacted" in c for c in contents) == 7
    assert conv.messages[0]["content"] == "sys" and conv.messages[1]["content"] == "task"
