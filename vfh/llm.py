"""Model client: one OpenAI-compatible chat-completions surface.

Two things make this different from a stock client:

1. **It survives the dev bridge.** Some OpenAI-compatible servers ignore the
   `tools` array and answer in prose. `tool_mode="auto"` therefore offers the
   tools, and if no call comes back it parses a fenced JSON action out of the
   text instead. One harness, both transports, no per-model code.
2. **It is budget-aware and single-flight.** Every request takes a global
   semaphore (the dev bridge rate-limits hard), backs off exponentially on 429,
   and reports tokens to the caller so `Budget` can stop the task early.

401/403 are never retried: they mean the credential is wrong, and retrying only
burns the task's clock (see `BLOCKERS.md`).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import re
from typing import Any, Iterable

import httpx

log = logging.getLogger("vfh.llm")

RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


class AuthError(RuntimeError):
    """401/403: stop, do not retry."""


class ModelError(RuntimeError):
    """The model call failed in a way the harness should report, not retry."""


@dataclasses.dataclass
class ToolCall:
    name: str
    args: dict
    raw_arguments: str = ""


@dataclasses.dataclass
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = dataclasses.field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: str = ""
    mode: str = "text"

    def as_message(self) -> dict:
        """The assistant turn to append to the conversation."""
        msg: dict[str, Any] = {"role": "assistant", "content": self.text or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": f"call_{i}",
                    "type": "function",
                    "function": {"name": c.name, "arguments": c.raw_arguments or json.dumps(c.args)},
                }
                for i, c in enumerate(self.tool_calls)
            ]
        return msg


# --------------------------------------------------------------------------
# action parsing
# --------------------------------------------------------------------------
_FENCE = re.compile(r"```(?:json|tool|action)?\s*(\{.*?\})\s*```", re.S | re.I)
_BRACE_BLOCK = re.compile(r"\{[^{}]*\"(?:action|tool|name)\"[^{}]*\}", re.S)
_LOOSE = re.compile(
    r"^(?:ACTION|TOOL)\s*[:=]\s*([a-z_][a-z0-9_]*)\s*(.*)$", re.I | re.S | re.M
)


def _coerce_args(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {"cmd": value} if value.strip() else {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def parse_text_action(text: str, known: Iterable[str] | None = None) -> ToolCall | None:
    """Finds the one action a text-mode turn is allowed to ask for.

    Accepts, in order of preference: a fenced ```json block, a bare JSON object
    carrying `action`/`tool`/`name`, or a line `ACTION: name <json|string>`.
    Returns None when the turn holds no callable action (e.g. the model is
    thinking, or the turn is the final summary).
    """
    known = set(known or ())
    candidates: list[dict] = []
    for match in _FENCE.finditer(text or ""):
        try:
            obj = json.loads(match.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            candidates.append(obj)
    if not candidates:
        for match in _BRACE_BLOCK.finditer(text or ""):
            try:
                obj = json.loads(match.group(0))
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                candidates.append(obj)
    for obj in candidates:
        name = obj.get("action") or obj.get("tool") or obj.get("name")
        if not isinstance(name, str) or not name:
            continue
        if known and name not in known:
            continue
        args = obj.get("args")
        if args is None:
            args = obj.get("arguments")
        if args is None:
            # flat form: {"action": "exec", "cmd": "ls"}
            args = {k: v for k, v in obj.items() if k not in {"action", "tool", "name", "args", "arguments", "thought"}}
        return ToolCall(name=name, args=_coerce_args(args), raw_arguments=json.dumps(_coerce_args(args)))
    m = _LOOSE.search(text or "")
    if m:
        name = m.group(1)
        if not known or name in known:
            rest = (m.group(2) or "").strip()
            return ToolCall(name=name, args=_coerce_args(rest), raw_arguments=rest)
    return None


def parse_tool_calls(message: dict) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for raw in message.get("tool_calls") or []:
        fn = raw.get("function") or {}
        name = fn.get("name")
        if not isinstance(name, str) or not name:
            continue
        args_raw = fn.get("arguments")
        calls.append(ToolCall(name=name, args=_coerce_args(args_raw), raw_arguments=str(args_raw or "")))
    legacy = message.get("function_call")
    if not calls and isinstance(legacy, dict) and legacy.get("name"):
        args_raw = legacy.get("arguments")
        calls.append(ToolCall(name=str(legacy["name"]), args=_coerce_args(args_raw), raw_arguments=str(args_raw or "")))
    return calls


# --------------------------------------------------------------------------
# client
# --------------------------------------------------------------------------
class LLM:
    """Single-flight, retrying chat client over an OpenAI-compatible endpoint."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        timeout: float = 600.0,
        max_retries: int = 6,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep=asyncio.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max_retries
        self._gate = asyncio.Semaphore(1)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=30.0), transport=transport
        )
        self._sleep = sleep
        self._native_works: bool | None = None
        self.retries = 0
        self.last_backoff = 0.0

    @property
    def chat_url(self) -> str:
        return self.base_url + "/chat/completions"

    async def aclose(self) -> None:
        await self._client.aclose()

    async def complete(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_mode: str = "auto",
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> Reply:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": int(max_tokens or self.max_tokens),
        }
        offer_tools = bool(tools) and tool_mode in {"auto", "native"}
        if offer_tools and self._native_works is not False:
            body["tools"] = tools
        raw = await self._post(body)
        choice = (raw.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = raw.get("usage") or {}
        reply = Reply(
            text=(message.get("content") or "") if isinstance(message.get("content"), str) else "",
            tool_calls=parse_tool_calls(message),
            prompt_tokens=int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or usage.get("output_tokens") or 0),
            finish_reason=str(choice.get("finish_reason") or ""),
            mode="native" if message.get("tool_calls") else "text",
        )
        if offer_tools:
            if reply.tool_calls:
                self._native_works = True
            elif tool_mode == "auto" and self._native_works is None:
                # one wasted probe at most: the endpoint ignores `tools`
                self._native_works = False
                log.info("endpoint returned no tool_calls; switching to the text protocol")
        return reply

    async def _post(self, body: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        delay = 2.0
        last_error = ""
        for attempt in range(self.max_retries + 1):
            try:
                async with self._gate:
                    resp = await self._client.post(self.chat_url, json=body, headers=headers)
                if resp.status_code in (401, 403):
                    raise AuthError(f"HTTP {resp.status_code} from {self.chat_url}: {resp.text[:300]}")
                if resp.status_code in RETRY_STATUS:
                    last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                    retry_after = resp.headers.get("retry-after")
                    if retry_after:
                        try:
                            delay = max(delay, min(60.0, float(retry_after)))
                        except ValueError:
                            pass
                elif resp.status_code >= 400:
                    raise ModelError(f"HTTP {resp.status_code} from {self.chat_url}: {resp.text[:500]}")
                else:
                    data = resp.json()
                    if not isinstance(data, dict):
                        raise ModelError("model returned a non-object body")
                    return data
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            if attempt == self.max_retries:
                break
            self.retries += 1
            self.last_backoff = delay
            log.warning("model call failed (%s); retrying in %.0fs", last_error, delay)
            await self._sleep(delay)
            delay = min(60.0, delay * 2)
        raise ModelError(f"model call failed after {self.max_retries + 1} attempts: {last_error}")
