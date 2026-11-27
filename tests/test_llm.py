"""Model-client tests: action parsing, retry/backoff, auth fast-fail."""

from __future__ import annotations

import httpx
import pytest

from vfh.llm import AuthError, LLM, ModelError, parse_text_action, parse_tool_calls


def test_parse_fenced_json_action():
    text = 'I will look around.\n```json\n{"action": "exec", "args": {"cmd": "ls -la"}}\n```'
    call = parse_text_action(text, ["exec"])
    assert call is not None and call.name == "exec" and call.args == {"cmd": "ls -la"}


def test_parse_flat_and_loose_forms():
    flat = parse_text_action('{"action": "calc", "expr": "2*m"}')
    assert flat is not None and flat.name == "calc" and flat.args == {"expr": "2*m"}
    loose = parse_text_action('ACTION: exec {"cmd": "pwd"}')
    assert loose is not None and loose.name == "exec" and loose.args == {"cmd": "pwd"}


def test_parse_rejects_unknown_and_prose():
    assert parse_text_action('```json\n{"action": "rm_rf"}\n```', ["exec"]) is None
    assert parse_text_action("The answer is 42 kN.") is None


def test_parse_tool_calls_native_shape():
    msg = {
        "tool_calls": [
            {"id": "c1", "function": {"name": "write_file", "arguments": '{"path": "a.md", "content": "hi"}'}}
        ]
    }
    calls = parse_tool_calls(msg)
    assert len(calls) == 1 and calls[0].name == "write_file"
    assert calls[0].args["path"] == "a.md"


def _llm(handler, **kw) -> LLM:
    transport = httpx.MockTransport(handler)
    return LLM("http://x/v1", "k", "m", transport=transport, sleep=_no_sleep, **kw)


async def _no_sleep(_seconds):
    return None


@pytest.mark.asyncio
async def test_retries_429_then_succeeds():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, text="slow down")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 2}})

    llm = _llm(handler)
    reply = await llm.complete([{"role": "user", "content": "hi"}])
    assert reply.text == "ok" and reply.prompt_tokens == 10
    assert calls["n"] == 3 and llm.retries == 2


@pytest.mark.asyncio
async def test_auth_error_is_not_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401, text="bad key")

    llm = _llm(handler)
    with pytest.raises(AuthError):
        await llm.complete([{"role": "user", "content": "hi"}])
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_gives_up_after_max_retries():
    def handler(request):
        return httpx.Response(503, text="nope")

    llm = _llm(handler, max_retries=2)
    with pytest.raises(ModelError):
        await llm.complete([{"role": "user", "content": "hi"}])


@pytest.mark.asyncio
async def test_text_mode_falls_back_when_endpoint_ignores_tools():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "plain prose"}}]})

    llm = _llm(handler)
    await llm.complete([{"role": "user", "content": "hi"}], tools=[{"type": "function"}], tool_mode="auto")
    assert llm._native_works is False
    reply = await llm.complete([{"role": "user", "content": "hi"}], tools=[{"type": "function"}], tool_mode="auto")
    assert reply.tool_calls == [] and reply.mode == "text"
