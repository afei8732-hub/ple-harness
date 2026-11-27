"""Runtime configuration, read once from the environment.

The evaluator sets the model variables (`MODEL_*`, `OPENAI_*`) and `PORT`; our
own knobs are set in `submission.yaml`'s `env` block or by the dev runner.
Nothing here reads a file, so a task cannot influence the harness's own config.
"""

from __future__ import annotations

import dataclasses
import os
from typing import Mapping

# Fallback price table, US$ per million tokens, used only to make local runs
# comparable (the evaluator's ranking is on measured cost, not on this table).
# The two entries we can measure locally are pinned to the flash-tier prices the
# competition lists for its sponsored family; everything else reuses flash.
PRICES = {
    "gemini-3.8-flash": (0.075, 0.30),
    "gemini-3.5-flash-lite": (0.0375, 0.15),
    "gemini-3.1-pro": (1.25, 10.0),
    "gemini-4-neon": (0.30, 2.50),
    "gemini-4-carbon": (0.30, 2.50),
}
DEFAULT_PRICE = (0.30, 2.50)


def _env(env: Mapping[str, str], *names: str, default: str = "") -> str:
    for n in names:
        v = env.get(n)
        if v:
            return v
    return default


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    v = env.get(name)
    if v is None or v == "":
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclasses.dataclass
class Config:
    """Everything the harness needs to run one task."""

    model: str = "gemini-3.8-flash"
    base_url: str = ""
    api_key: str = ""
    temperature: float = 0.0
    max_tokens: int = 4096
    request_timeout: float = 600.0

    # budget: the harness stops working and delivers when any limit is hit
    max_llm_calls: int = 64
    max_total_tokens: int = 900_000
    max_exec_calls: int = 220
    reserve_sec: float = 180.0

    # tool protocol: "auto" uses native tool_calls when the endpoint returns
    # them and falls back to the fenced-JSON text protocol otherwise
    tool_mode: str = "auto"
    # ablation switches (all on = the full harness)
    use_planner: bool = True
    use_verifier: bool = True
    use_tools: bool = True
    verify_rounds: int = 2
    max_steps: int = 40
    context_keep_observations: int = 8

    incomplete_marker: str = "TASK_INCOMPLETE"
    log_level: str = "info"

    @property
    def chat_url(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def price(self) -> tuple[float, float]:
        for name, p in PRICES.items():
            if name in self.model:
                return p
        return DEFAULT_PRICE

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        model = _env(env, "MODEL_NAME", "OPENAI_MODEL", "VFH_MODEL", default="gemini-3.8-flash")
        base = _env(
            env,
            "MODEL_BASE_URL",
            "OPENAI_BASE_URL",
            "OPENAI_API_BASE",
            "MODEL_API_BASE",
            default="http://127.0.0.1:8083/v1",
        )
        key = _env(env, "MODEL_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "MODEL_KEY", default="none")
        price_low, _ = cls(model=model).price()
        return cls(
            model=model,
            base_url=base,
            api_key=key,
            temperature=float(_env(env, "VFH_TEMPERATURE", default="0")),
            max_tokens=int(_env(env, "VFH_MAX_TOKENS", default="4096")),
            request_timeout=float(_env(env, "VFH_REQUEST_TIMEOUT", default="600")),
            max_llm_calls=int(_env(env, "VFH_MAX_LLM_CALLS", default="64")),
            max_total_tokens=int(_env(env, "VFH_MAX_TOTAL_TOKENS", default="900000")),
            max_exec_calls=int(_env(env, "VFH_MAX_EXEC_CALLS", default="220")),
            reserve_sec=float(_env(env, "VFH_RESERVE_SEC", default="180")),
            tool_mode=_env(env, "VFH_TOOL_MODE", default="auto"),
            use_planner=_flag(env, "VFH_PLANNER", True),
            use_verifier=_flag(env, "VFH_VERIFIER", True),
            use_tools=_flag(env, "VFH_TOOLS", True),
            verify_rounds=int(_env(env, "VFH_VERIFY_ROUNDS", default="2")),
            max_steps=int(_env(env, "VFH_MAX_STEPS", default="40")),
            context_keep_observations=int(_env(env, "VFH_KEEP_OBS", default="8")),
            log_level=_env(env, "VFH_LOG_LEVEL", default="info"),
        )

    def redacted(self) -> dict:
        """Config as a dict safe to log or write into a run record."""
        d = dataclasses.asdict(self)
        d["api_key"] = "***" if self.api_key else ""
        d["base_url"] = self.base_url
        d["price_per_mtok"] = list(self.price())
        return d
