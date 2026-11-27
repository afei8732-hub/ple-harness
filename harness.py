#!/usr/bin/env python3
"""The harness as a library and as a command line tool.

The evaluator never runs this file - it starts `serve.py` - but the loop itself
lives here so that:

  * `python harness.py --instruction ... --workdir ...` can run one task locally
    against a directory, with no WebSocket and no container, which is what the
    tests and the proxy suite use;
  * the submission keeps `harness.py` at the root, as the competition layout asks.

Exit status is 0 when a final message was produced, 1 when the model could not be
reached at all.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vfh.agent import Harness  # noqa: E402
from vfh.budget import Budget  # noqa: E402
from vfh.config import Config  # noqa: E402
from vfh.localbridge import LocalBridge  # noqa: E402
from vfh.tools import ToolBox  # noqa: E402

log = logging.getLogger("vfh.harness")


async def solve(
    instruction: str,
    workdir: str | Path,
    cfg: Config | None = None,
    agent_timeout_sec: float | None = 21600,
) -> dict:
    """Runs one task in-process. Returns the run record (no secrets)."""
    cfg = cfg or Config.from_env()
    bridge = LocalBridge(workdir=workdir, instruction=instruction, agent_timeout_sec=agent_timeout_sec)
    budget = Budget(
        max_llm_calls=cfg.max_llm_calls,
        max_total_tokens=cfg.max_total_tokens,
        max_exec_calls=cfg.max_exec_calls,
        price=cfg.price(),
        agent_timeout_sec=agent_timeout_sec,
        reserve_sec=cfg.reserve_sec,
    )
    toolbox = ToolBox(bridge, bridge.spec.workdir, budget)
    agent = Harness(cfg, bridge, toolbox, budget)
    final = ""
    try:
        final = await agent.run()
    except Exception as exc:  # noqa: BLE001 - the CLI reports, it does not crash
        log.exception("task failed")
        final = agent._compose_final(f"Harness error: {type(exc).__name__}: {exc}", [])
    finally:
        await agent.llm.aclose()
    return {
        "final_message": final,
        "budget": budget.report(),
        "config": cfg.redacted(),
        "verifier": agent.report.as_dict(),
        "plan": agent.plan.raw,
        "tool_calls": toolbox.calls,
        "logs": bridge.record.logs[-60:],
        "commands": bridge.record.commands[-40:],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the verifier-first harness on one task directory.")
    ap.add_argument("--instruction", required=True, help="path to the task instruction (markdown/text)")
    ap.add_argument("--workdir", required=True, help="workspace the harness works in")
    ap.add_argument("--out", default="", help="write the run record here as JSON")
    ap.add_argument("--model", default="", help="override MODEL_NAME")
    ap.add_argument("--max-llm-calls", type=int, default=0)
    ap.add_argument("--no-verifier", action="store_true")
    ap.add_argument("--no-planner", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(name)s: %(message)s")
    env_overrides = {}
    if args.model:
        env_overrides["MODEL_NAME"] = args.model
    if args.no_verifier:
        env_overrides["VFH_VERIFIER"] = "0"
    if args.no_planner:
        env_overrides["VFH_PLANNER"] = "0"
    if args.max_llm_calls:
        env_overrides["VFH_MAX_LLM_CALLS"] = str(args.max_llm_calls)
    import os
    cfg = Config.from_env({**os.environ, **env_overrides})

    instruction = Path(args.instruction).read_text(encoding="utf-8")
    record = asyncio.run(solve(instruction, args.workdir, cfg))
    if args.out:
        Path(args.out).write_text(json.dumps(record, indent=1), encoding="utf-8")
    print(record["final_message"])
    print("\n--- budget ---")
    print(json.dumps(record["budget"], indent=1))
    print("\n--- verifier ---")
    print(json.dumps(record["verifier"]["summary"]), record["verifier"]["ok"])
    return 0 if record["final_message"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
