"""Serve-protocol v1 client (harness side).

Written against `docs/protocol.md` of the competition kit. One `TaskBridge` per
WebSocket connection, i.e. per task. Everything the harness does to the outside
world goes through here, so the rest of the code is testable with a fake bridge.

Framing rules that matter in practice:
  * every frame is one UTF-8 JSON object, at most 16 MiB;
  * at most 8 requests may be in flight;
  * one-way messages (`log`, `usage`, `done`, `error`) take no slot;
  * the evaluator may send `cancel` at any time, after which every request is
    answered with `ok: false` and the harness has ~10 s to send `done`.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import itertools
import json
import logging
from typing import Any

log = logging.getLogger("vfh.protocol")

MAX_FRAME = 16 << 20
MAX_WRITE_BYTES = 10_000_000
MAX_TIMEOUT_SEC = 600


class TaskError(RuntimeError):
    """The evaluator refused a request, or the frame was malformed."""


class TaskCancelled(Exception):
    """The evaluator cancelled the task (timeout, or the caller gave up)."""


@dataclasses.dataclass
class Limits:
    agent_timeout_sec: float | None = 21600
    exec_timeout_sec: int = 600
    max_output_bytes: int = 100_000
    max_write_bytes: int = 10_000_000

    @classmethod
    def from_message(cls, raw: Any) -> "Limits":
        raw = raw if isinstance(raw, dict) else {}
        agent = raw.get("agent_timeout_sec", 21600)
        try:
            agent = None if agent is None else float(agent)
        except (TypeError, ValueError):
            agent = 21600.0
        return cls(
            agent_timeout_sec=agent,
            exec_timeout_sec=int(raw.get("exec_timeout_sec") or 600),
            max_output_bytes=int(raw.get("max_output_bytes") or 100_000),
            max_write_bytes=int(raw.get("max_write_bytes") or 10_000_000),
        )


@dataclasses.dataclass
class TaskSpec:
    instruction: str
    workdir: str = "/app"
    session: str = ""
    limits: Limits = dataclasses.field(default_factory=Limits)
    mcp_servers: list[dict] = dataclasses.field(default_factory=list)

    @classmethod
    def from_message(cls, msg: dict) -> "TaskSpec":
        if msg.get("type") != "task":
            raise TaskError(f"expected a task message, got {msg.get('type')!r}")
        instruction = msg.get("instruction")
        if not isinstance(instruction, str) or not instruction.strip():
            raise TaskError("task message without an instruction")
        mcp = msg.get("mcp_servers") or []
        return cls(
            instruction=instruction,
            workdir=str(msg.get("workdir") or "/app"),
            session=str(msg.get("session") or ""),
            limits=Limits.from_message(msg.get("limits")),
            mcp_servers=[m for m in mcp if isinstance(m, dict)],
        )


@dataclasses.dataclass
class ExecResult:
    exit_code: int
    output: str
    timed_out: bool = False
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    def brief(self, limit: int = 400) -> str:
        text = self.output.strip()
        if len(text) > limit:
            text = text[: limit // 2] + "\n…\n" + text[-limit // 2 :]
        return f"exit={self.exit_code}{' timeout' if self.timed_out else ''}\n{text}"


class TaskBridge:
    """The harness side of one task session."""

    def __init__(self, session: Any, spec: TaskSpec) -> None:
        self.session = session
        self.spec = spec
        self.limits = spec.limits
        self.cancelled = asyncio.Event()
        self._ids = itertools.count(1)
        self._waiting: dict[str, asyncio.Future] = {}
        self._reader: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(8)
        self.requests_made = 0
        self.bytes_read = 0

    # ----- lifecycle ------------------------------------------------------
    def start(self) -> None:
        self._reader = asyncio.create_task(self._read_loop())

    async def aclose(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - closing
                pass
        for fut in list(self._waiting.values()):
            if not fut.done():
                fut.set_exception(TaskCancelled("bridge closed"))

    async def _read_loop(self) -> None:
        try:
            async for raw in self.session:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    log.warning("evaluator sent a non-JSON frame; ignoring")
                    continue
                kind = msg.get("type")
                if kind == "cancel":
                    log.info("evaluator cancelled the task: %s", msg.get("reason"))
                    self.cancelled.set()
                    for fut in list(self._waiting.values()):
                        if not fut.done():
                            fut.set_exception(TaskCancelled(str(msg.get("reason") or "cancel")))
                    continue
                if kind == "result":
                    fut = self._waiting.get(str(msg.get("id")))
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                    continue
                log.debug("unhandled frame type %r", kind)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - connection ended
            log.info("reader stopped: %r", exc)
            for fut in list(self._waiting.values()):
                if not fut.done():
                    fut.set_exception(TaskCancelled("connection closed"))
        finally:
            self.cancelled.set()

    # ----- one-way messages ----------------------------------------------
    async def _send(self, payload: dict) -> None:
        frame = json.dumps(payload, ensure_ascii=False)
        if len(frame.encode()) > MAX_FRAME:
            raise TaskError("frame over 16 MiB")
        async with self._send_lock:
            await self.session.send(frame)

    async def log(self, message: str, level: str = "info") -> None:
        if self.cancelled.is_set():
            return
        try:
            await self._send({"type": "log", "level": level, "message": message[:8000]})
        except Exception:  # noqa: BLE001 - logging must never break a task
            pass

    async def usage(self, input_tokens: int, output_tokens: int, model: str | None = None,
                    cache_read_tokens: int = 0) -> None:
        if self.cancelled.is_set():
            return
        try:
            await self._send({
                "type": "usage",
                "model": model,
                "input_tokens": int(max(0, input_tokens)),
                "output_tokens": int(max(0, output_tokens)),
                "cache_read_tokens": int(max(0, cache_read_tokens)),
            })
        except Exception:  # noqa: BLE001
            pass

    async def done(self, final_message: str) -> None:
        await self._send({"type": "done", "final_message": final_message[:200_000]})

    # ----- requests -------------------------------------------------------
    async def request(self, kind: str, **fields: Any) -> dict:
        if self.cancelled.is_set():
            raise TaskCancelled("task cancelled")
        rid = f"vfh{next(self._ids)}"
        payload = {"type": kind, "id": rid, **{k: v for k, v in fields.items() if v is not None}}
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        try:
            async with self._slots:
                self.requests_made += 1
                try:
                    await self._send(payload)
                except Exception as exc:  # noqa: BLE001 - connection lost
                    self.cancelled.set()
                    raise TaskCancelled(f"send failed: {exc}") from None
                return await fut
        finally:
            self._waiting.pop(rid, None)

    def _timeout(self, timeout_sec: float | int | None) -> int:
        cap = max(1, min(int(self.limits.exec_timeout_sec), MAX_TIMEOUT_SEC))
        if timeout_sec is None:
            return min(120, cap)
        return max(1, min(int(timeout_sec), cap))

    async def exec(self, command: str, timeout_sec: int | None = None) -> ExecResult:
        result = await self.request(
            "exec", command=str(command), timeout_sec=self._timeout(timeout_sec)
        )
        if not result.get("ok", True) and "exit_code" not in result:
            raise TaskError(str(result.get("error") or "exec failed"))
        output = result.get("output") or ""
        if isinstance(output, bytes):  # defensive: some evaluators return b64
            output = output.decode("utf-8", "replace")
        return ExecResult(
            exit_code=int(result.get("exit_code") or 0),
            output=str(output),
            timed_out=bool(result.get("timed_out")),
            truncated=bool(result.get("truncated")),
        )

    async def read_file(self, path: str) -> bytes:
        result = await self.request("read_file", path=str(path))
        if not result.get("ok", True):
            raise TaskError(str(result.get("error") or f"cannot read {path}"))
        data = result.get("content_b64") or result.get("content") or ""
        raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
        self.bytes_read += len(raw)
        return raw

    async def write_file(self, path: str, data: bytes, append: bool = False) -> int:
        blob = bytes(data)
        if len(blob) > MAX_WRITE_BYTES:
            raise TaskError(f"write of {len(blob)} bytes over the 10 MB limit")
        result = await self.request(
            "write_file",
            path=str(path),
            content_b64=base64.b64encode(blob).decode("ascii"),
            append=bool(append),
        )
        if not result.get("ok", True):
            raise TaskError(str(result.get("error") or f"cannot write {path}"))
        return int(result.get("size") or len(blob))
