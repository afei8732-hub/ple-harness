"""Protocol v1 client tests: framing, limits, cancellation, error paths."""

from __future__ import annotations

import asyncio
import json

import pytest

from vfh.protocol import Limits, TaskBridge, TaskCancelled, TaskError, TaskSpec


class FakeSocket:
    """Minimal evaluator: answers each request with a canned result."""

    def __init__(self, answers=None, cancel_after=None):
        self.sent: list[dict] = []
        self.answers = answers or {}
        self.cancel_after = cancel_after
        self._queue: asyncio.Queue = asyncio.Queue()
        self._closed = False

    async def send(self, frame: str) -> None:
        msg = json.loads(frame)
        self.sent.append(msg)
        if msg.get("type") in {"log", "usage", "done", "error"}:
            return
        if self.cancel_after is not None and len(self.sent) >= self.cancel_after:
            await self._queue.put({"type": "cancel", "reason": "timeout"})
            return
        answer = self.answers.get(msg["type"], {"ok": True})
        await self._queue.put({"type": "result", "id": msg["id"], **answer})

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._closed:
            raise StopAsyncIteration
        msg = await self._queue.get()
        if msg == "EOF":
            self._closed = True
            raise StopAsyncIteration
        return json.dumps(msg)


def _spec(**limits) -> TaskSpec:
    return TaskSpec(
        instruction="do the thing",
        workdir="/app",
        session="s1",
        limits=Limits(**limits),
    )


@pytest.mark.asyncio
async def test_exec_roundtrip_and_defaults():
    sock = FakeSocket({"exec": {"ok": True, "exit_code": 0, "output": "hello\n"}})
    bridge = TaskBridge(sock, _spec())
    bridge.start()
    res = await bridge.exec("echo hello")
    assert res.ok and res.output == "hello\n"
    frame = sock.sent[-1]
    assert frame["type"] == "exec" and frame["command"] == "echo hello"
    assert frame["timeout_sec"] == 120
    assert isinstance(frame["id"], str) and frame["id"]


@pytest.mark.asyncio
async def test_exec_timeout_is_clamped_to_the_task_limit():
    sock = FakeSocket({"exec": {"ok": True, "exit_code": 124, "timed_out": True, "output": ""}})
    bridge = TaskBridge(sock, _spec(exec_timeout_sec=30))
    bridge.start()
    await bridge.exec("sleep 999", timeout_sec=600)
    assert sock.sent[-1]["timeout_sec"] == 30
    await bridge.exec("x", timeout_sec=0)
    assert sock.sent[-1]["timeout_sec"] == 1


@pytest.mark.asyncio
async def test_cancel_aborts_in_flight_requests():
    sock = FakeSocket({"exec": {"ok": True, "exit_code": 0, "output": ""}}, cancel_after=1)
    bridge = TaskBridge(sock, _spec())
    bridge.start()
    with pytest.raises(TaskCancelled):
        await bridge.exec("ls")
    assert bridge.cancelled.is_set()
    with pytest.raises(TaskCancelled):
        await bridge.exec("ls")


@pytest.mark.asyncio
async def test_write_file_base64_and_limit():
    sock = FakeSocket({"write_file": {"ok": True, "size": 5}})
    bridge = TaskBridge(sock, _spec())
    bridge.start()
    await bridge.write_file("/app/a.txt", b"hello")
    assert sock.sent[-1]["content_b64"] == "aGVsbG8="
    with pytest.raises(TaskError):
        await bridge.write_file("/app/big", b"x" * (10_000_001))


@pytest.mark.asyncio
async def test_task_message_validation():
    with pytest.raises(TaskError):
        TaskSpec.from_message({"type": "task", "instruction": "  "})
    with pytest.raises(TaskError):
        TaskSpec.from_message({"type": "hello"})
    spec = TaskSpec.from_message(
        {"type": "task", "instruction": "x", "limits": {"agent_timeout_sec": None}}
    )
    assert spec.limits.agent_timeout_sec is None


@pytest.mark.asyncio
async def test_exec_error_result_raises():
    sock = FakeSocket({"exec": {"ok": False, "error": "cancelled: the time is up"}})
    bridge = TaskBridge(sock, _spec())
    bridge.start()
    with pytest.raises(TaskError):
        await bridge.exec("ls")
