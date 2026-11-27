"""An in-process stand-in for the evaluator's task container.

The real harness talks to the evaluator over the WebSocket protocol. For local
development - and for the tests - it is much faster to run the same agent against
a directory on this machine, with the same semantics:

  * `exec` runs `bash -c` in the workdir with a timeout;
  * `read_file` / `write_file` touch the filesystem directly;
  * `log` and `usage` go to a list you can inspect.

`TaskSpec`-compatible: it exposes `.spec`, `.cancelled`, `.exec`, `.log`, `.usage`,
`.done`. The agent cannot tell the difference, which is what makes the local proxy
suite (`evalsuite/`) a real test of the harness rather than a mock.
"""

from __future__ import annotations

import asyncio
import dataclasses
import os
import subprocess
import time
from pathlib import Path

from .protocol import ExecResult, Limits, TaskSpec


@dataclasses.dataclass
class LocalRecord:
    logs: list[dict] = dataclasses.field(default_factory=list)
    usage: list[dict] = dataclasses.field(default_factory=list)
    commands: list[dict] = dataclasses.field(default_factory=list)
    final_message: str = ""
    done_at: float | None = None


class LocalBridge:
    def __init__(
        self,
        workdir: str | Path,
        instruction: str,
        agent_timeout_sec: float | None = 21600,
        exec_timeout_sec: int = 600,
        max_output_bytes: int = 100_000,
    ) -> None:
        self.record = LocalRecord()
        self.spec = TaskSpec(
            instruction=instruction,
            workdir=str(Path(workdir).resolve()),
            session="local",
            limits=Limits(
                agent_timeout_sec=agent_timeout_sec,
                exec_timeout_sec=exec_timeout_sec,
                max_output_bytes=max_output_bytes,
            ),
        )
        self.cancelled = asyncio.Event()

    # protocol surface -----------------------------------------------------
    async def log(self, message: str, level: str = "info") -> None:
        self.record.logs.append({"level": level, "message": str(message)[:4000], "t": time.time()})

    async def usage(self, input_tokens: int, output_tokens: int, model=None, cache_read_tokens: int = 0) -> None:
        self.record.usage.append(
            {"model": model, "input_tokens": input_tokens, "output_tokens": output_tokens}
        )

    async def done(self, final_message: str) -> None:
        self.record.final_message = final_message
        self.record.done_at = time.time()

    async def aclose(self) -> None:
        return None

    async def exec(self, command: str, timeout_sec: int | None = None) -> ExecResult:
        limit = max(1, min(int(timeout_sec or 120), self.spec.limits.exec_timeout_sec))
        env = dict(os.environ)
        env.pop("MODEL_API_KEY", None)  # a task command must never see the model key
        started = time.time()
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=self.spec.workdir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=limit)
                timed_out = False
            except asyncio.TimeoutError:
                proc.kill()
                out, _ = await proc.communicate()
                timed_out = True
        except Exception as exc:  # noqa: BLE001
            return ExecResult(exit_code=1, output=f"exec failed: {exc}")
        text = out.decode("utf-8", "replace")
        truncated = len(text) > self.spec.limits.max_output_bytes
        if truncated:
            keep = self.spec.limits.max_output_bytes // 2
            text = text[:keep] + "\n…[truncated]…\n" + text[-keep:]
        self.record.commands.append(
            {"cmd": command, "sec": round(time.time() - started, 2), "exit": proc.returncode}
        )
        return ExecResult(
            exit_code=124 if timed_out else int(proc.returncode or 0),
            output=text,
            timed_out=timed_out,
            truncated=truncated,
        )

    async def read_file(self, path: str) -> bytes:
        return Path(path).read_bytes()

    async def write_file(self, path: str, data: bytes, append: bool = False) -> int:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "ab" if append else "wb") as fh:
            fh.write(data)
        return len(data)
