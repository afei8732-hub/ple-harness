#!/usr/bin/env python3
"""Entry point the evaluator starts: a WebSocket server speaking protocol v1.

One connection == one task. The server does only what the protocol requires:

  * read the `task` frame (the instruction, the workdir, the limits);
  * run `vfh.agent.Harness` for that task;
  * send `done` with the final message, or `error` if the task itself broke;
  * honour `cancel` by stopping the loop and delivering what exists.

Everything else lives in the `vfh` package so it can be tested without a socket.
`PORT` is the only variable the evaluator sets that this file requires; the model
endpoint comes from the `MODEL_*` / `OPENAI_*` variables, so the same image runs
against any sponsored model.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from vfh.agent import Harness  # noqa: E402
from vfh.budget import Budget  # noqa: E402
from vfh.config import Config  # noqa: E402
from vfh.protocol import TaskBridge, TaskCancelled, TaskSpec  # noqa: E402
from vfh.tools import ToolBox  # noqa: E402

try:  # websockets >= 13 ships the asyncio API in both layouts
    from websockets.asyncio.server import serve as ws_serve
except ImportError:  # pragma: no cover - older websockets
    from websockets.server import serve as ws_serve

LOG = logging.getLogger("vfh.serve")


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, (level or "info").upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        stream=sys.stderr,
    )


async def _read_first(session) -> dict | None:
    """The evaluator's first frame is the task; wait for it, tolerating pings."""
    import json
    while True:
        raw = await session.recv()
        try:
            msg = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(msg, dict) and msg.get("type") == "task":
            return msg


async def handle(session, *args, **kwargs) -> None:
    cfg = Config.from_env()
    configure_logging(cfg.log_level)
    task_msg = None
    try:
        task_msg = await _read_first(session)
    except Exception as exc:  # noqa: BLE001 - connection dropped before the task
        LOG.info("no task frame: %r", exc)
        return
    if task_msg is None:
        return
    try:
        spec = TaskSpec.from_message(task_msg)
    except Exception as exc:  # noqa: BLE001 - malformed task
        LOG.error("bad task message: %s", exc)
        try:
            await session.send('{"type":"error","message":"bad task frame"}')
        except Exception:  # noqa: BLE001
            pass
        return

    bridge = TaskBridge(session, spec)
    bridge.start()
    budget = Budget(
        max_llm_calls=cfg.max_llm_calls,
        max_total_tokens=cfg.max_total_tokens,
        max_exec_calls=cfg.max_exec_calls,
        price=cfg.price(),
        agent_timeout_sec=spec.limits.agent_timeout_sec,
        reserve_sec=cfg.reserve_sec,
    )
    toolbox = ToolBox(bridge, spec.workdir, budget)
    agent = Harness(cfg, bridge, toolbox, budget)
    LOG.info(
        "task %s: model=%s workdir=%s timeout=%s",
        spec.session or "?", cfg.model, spec.workdir, spec.limits.agent_timeout_sec,
    )
    final_message = ""
    try:
        final_message = await agent.run()
    except TaskCancelled:
        final_message = agent._compose_final("", [])
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - never die without answering
        LOG.exception("task failed")
        final_message = agent._compose_final(
            f"Harness error: {type(exc).__name__}: {exc}", []
        )
    finally:
        try:
            summary = budget.report()
            LOG.info("usage: %s", summary)
            if bridge.cancelled.is_set():
                # the evaluator is waiting for `done` and nothing else
                await asyncio.wait_for(bridge.done(final_message), timeout=8)
            else:
                await bridge.done(final_message)
        except Exception as exc:  # noqa: BLE001
            LOG.info("could not send done: %r", exc)
        await bridge.aclose()


async def main() -> None:
    cfg = Config.from_env()
    configure_logging(cfg.log_level)
    port = int(os.environ.get("PORT") or 8080)
    LOG.info("listening on 0.0.0.0:%s (model %s at %s)", port, cfg.model, cfg.base_url)
    async with ws_serve(handle, "0.0.0.0", port, max_size=16 << 20, ping_interval=30) as server:
        await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
