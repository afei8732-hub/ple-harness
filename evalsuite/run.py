"""The evaluator stand-in: runs the proxy suite against `serve.py` over the real socket.

This file speaks protocol v1 from the *evaluator* side, which is the point - the
harness is exercised through the same WebSocket path the competition uses, not by
calling its functions directly. It therefore also tests `serve.py` itself: task
frame parsing, request/response ids, `done`, and clean shutdown.

Usage:
    python -m evalsuite.run --model gemini-3.8-flash --tag full
    python -m evalsuite.run --ablation no-verifier --tag no-verifier
    python -m evalsuite.run --tasks moment-demand,constraint --repeat 2

Each task runs in a fresh directory under /tmp/vfh-runs/<tag>/<task>, so a run is
reproducible and two runs never share state.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from evalsuite import fixtures  # noqa: E402
from evalsuite.graders import GRADERS  # noqa: E402
from evalsuite.tasks import BY_ID, TASKS  # noqa: E402
from vfh.config import PRICES, DEFAULT_PRICE  # noqa: E402

RUNS = Path("/tmp/vfh-runs")
ABLATIONS = {
    "full": {},
    "no-planner": {"VFH_PLANNER": "0"},
    "no-verifier": {"VFH_VERIFIER": "0"},
    "no-tools": {"VFH_TOOLS": "0"},
    "no-context": {"VFH_KEEP_OBS": "2", "VFH_MAX_STEPS": "24"},
}


def regrade(paths: list[str]) -> int:
    """Re-apply the deterministic graders to the workspaces of earlier runs.

    Graders are pure functions of the workspace, so fixing a grader does not
    require spending model quota again - and it keeps the reported score
    reproducible from files on disk.
    """
    for raw in paths:
        path = Path(raw)
        data = json.loads(path.read_text())
        for rec in data["records"]:
            task = BY_ID[rec["task"]]
            grade = GRADERS[task["grader"]](Path(rec["workspace"]))
            rec["score"] = grade["score"]
            rec["checks"] = grade["checks"]
            rec["notes"] = grade.get("notes", "")
        scores = [r["score"] for r in data["records"]]
        data["mean_score"] = round(sum(scores) / len(scores), 4)
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")
        print(f"{path.name}: mean {data['mean_score']:.3f} " +
              " ".join(f"{r['task']}={r['score']:.2f}" for r in data["records"]))
    return 0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def load_key() -> str:
    """The dev bridge key, read at run time from the git-ignored file."""
    env = os.environ
    if env.get("MODEL_API_KEY"):
        return env["MODEL_API_KEY"]
    path = ROOT / ".secrets" / "bridge.env"
    if path.exists():
        for line in path.read_text().splitlines():
            if line.startswith("GEMINI_BRIDGE_KEY="):
                return line.split("=", 1)[1].strip()
    raise SystemExit("no model key: set MODEL_API_KEY or create .secrets/bridge.env")


def make_workspace(tag: str, task: dict) -> Path:
    workdir = RUNS / tag / task["id"] / "workspace"
    shutil.rmtree(workdir.parent, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)
    for name in task.get("fixtures", []):
        fixtures.BUILDERS[name](workdir)
    (workdir / "out").mkdir(exist_ok=True)
    return workdir


async def wait_for_port(port: int, timeout: float = 90.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            await asyncio.sleep(0.2)
    raise RuntimeError(f"server did not open port {port}")


class Evaluator:
    """Answers the harness's requests against a local directory."""

    def __init__(self, workdir: Path) -> None:
        self.workdir = workdir
        self.requests = 0
        self.logs: list[dict] = []

    async def handle(self, ws, frame: dict) -> None:
        kind = frame.get("type")
        if kind == "log":
            self.logs.append({"level": frame.get("level"), "message": str(frame.get("message"))[:300]})
            return
        if kind in {"usage", "done", "error"}:
            return
        self.requests += 1
        try:
            if kind == "exec":
                reply = await self._exec(frame)
            elif kind == "read_file":
                data = (self.workdir / frame["path"]).read_bytes() if not str(frame["path"]).startswith("/") \
                    else Path(frame["path"]).read_bytes()
                import base64
                reply = {"ok": True, "content_b64": base64.b64encode(data).decode(), "size": len(data)}
            elif kind == "write_file":
                import base64
                p = Path(frame["path"])
                if not p.is_absolute():
                    p = self.workdir / p
                p.parent.mkdir(parents=True, exist_ok=True)
                data = base64.b64decode(frame.get("content_b64") or "")
                with open(p, "ab" if frame.get("append") else "wb") as fh:
                    fh.write(data)
                reply = {"ok": True, "size": len(data)}
            elif kind == "http":
                reply = {"ok": False, "error": "no mcp_servers in the offline suite"}
            else:
                reply = {"ok": False, "error": f"unknown request type {kind}"}
        except Exception as exc:  # noqa: BLE001
            reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        await ws.send(json.dumps({"type": "result", "id": frame.get("id"), **reply}))

    async def _exec(self, frame: dict) -> dict:
        cmd = frame.get("command") or ""
        limit = max(1, min(int(frame.get("timeout_sec") or 120), 600))
        started = time.time()
        proc = await asyncio.create_subprocess_shell(
            cmd, cwd=str(self.workdir), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={k: v for k, v in os.environ.items() if k != "MODEL_API_KEY"},
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=limit)
            timed_out = False
        except asyncio.TimeoutError:
            proc.kill()
            out, _ = await proc.communicate()
            timed_out = True
        text = out.decode("utf-8", "replace")
        if len(text) > 100_000:
            text = text[:50_000] + "\n…[truncated]…\n" + text[-50_000:]
        return {
            "ok": True,
            "exit_code": 124 if timed_out else int(proc.returncode or 0),
            "output": text,
            "timed_out": timed_out,
            "sec": round(time.time() - started, 2),
        }


async def run_task(task: dict, model: str, tag: str, ablation: dict, key: str, base_url: str) -> dict:
    workdir = make_workspace(tag, task)
    port = free_port()
    env = dict(os.environ)
    env.update({
        "PORT": str(port),
        "MODEL_NAME": model,
        "MODEL_BASE_URL": base_url,
        "MODEL_API_KEY": key,
        "VFH_LOG_LEVEL": "info",
        **ablation,
    })
    log_path = workdir.parent / "server.log"
    started = time.time()
    proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
        [sys.executable, str(ROOT / "serve.py")],
        env=env, cwd=str(ROOT), stdout=open(log_path, "w"), stderr=subprocess.STDOUT,
    )
    final = ""
    usage_in = usage_out = 0
    evaluator = Evaluator(workdir)
    error = ""
    try:
        await wait_for_port(port)
        async with websockets.connect(f"ws://127.0.0.1:{port}", max_size=16 << 20, ping_interval=None) as ws:
            await ws.send(json.dumps({
                "type": "task",
                "session": f"{tag}-{task['id']}",
                "instruction": task["instruction"],
                "workdir": str(workdir),
                "limits": {
                    "agent_timeout_sec": task["time_limit_min"] * 60,
                    "exec_timeout_sec": 600,
                    "max_output_bytes": 100_000,
                },
            }))
            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=task["time_limit_min"] * 60 + 120)
                frame = json.loads(raw)
                if frame.get("type") == "done":
                    final = frame.get("final_message") or ""
                    break
                if frame.get("type") == "error":
                    error = str(frame.get("message"))
                    break
                if frame.get("type") == "usage":
                    usage_in += int(frame.get("input_tokens") or 0)
                    usage_out += int(frame.get("output_tokens") or 0)
                    continue
                await evaluator.handle(ws, frame)
    except Exception as exc:  # noqa: BLE001 - a broken run is data
        error = f"{type(exc).__name__}: {exc}"
    finally:
        duration = time.time() - started
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()

    grade = {"score": 0.0, "checks": [], "notes": "not graded"}
    if not error or final:
        try:
            grade = GRADERS[task["grader"]](workdir)
        except Exception as exc:  # noqa: BLE001
            grade = {"score": 0.0, "checks": [], "notes": f"grader failed: {exc}"}

    price_in, price_out = PRICES.get(model, DEFAULT_PRICE)
    cost = (usage_in * price_in + usage_out * price_out) / 1_000_000
    record = {
        "task": task["id"],
        "title": task["title"],
        "grader_size": task.get("grader_size"),
        "score": grade["score"],
        "checks": grade["checks"],
        "notes": grade.get("notes", ""),
        "duration_sec": round(duration, 1),
        "tokens_in": usage_in,
        "tokens_out": usage_out,
        "cost_usd": round(cost, 6),
        "requests": evaluator.requests,
        "final_message": final[:4000],
        "error": error,
        "log_tail": evaluator.logs[-25:],
        "workspace": str(workdir),
        "server_log": str(log_path),
    }
    print(f"  {task['id']:<18} score={record['score']:.2f} {record['duration_sec']:6.1f}s "
          f"tok={usage_in + usage_out:>7} ${cost:.4f} {('ERROR ' + error[:60]) if error else ''}")
    return record


async def main_async(args) -> int:
    model = args.model
    key = load_key()
    base_url = args.base_url
    ablation = ABLATIONS[args.ablation]
    tasks = TASKS if not args.tasks else [t for t in TASKS if t["id"] in args.tasks.split(",")]
    if not tasks:
        raise SystemExit("no matching tasks")
    tag = args.tag or f"{args.ablation}-{int(time.time())}"
    print(f"run {tag}: model={model} ablation={args.ablation} tasks={len(tasks)} repeat={args.repeat}")
    records: list[dict] = []
    for i in range(args.repeat):
        for task in tasks:
            records.append(await run_task(task, model, f"{tag}-r{i + 1}" if args.repeat > 1 else tag,
                                          ablation, key, base_url))
    scores = [r["score"] for r in records]
    summary = {
        "tag": tag,
        "model": model,
        "ablation": args.ablation,
        "tasks": len(records),
        "mean_score": round(sum(scores) / len(scores), 4),
        "total_cost_usd": round(sum(r["cost_usd"] for r in records), 6),
        "total_tokens": sum(r["tokens_in"] + r["tokens_out"] for r in records),
        "total_duration_sec": round(sum(r["duration_sec"] for r in records), 1),
        "errors": sum(1 for r in records if r["error"]),
        "cost_per_task_usd": round(sum(r["cost_usd"] for r in records) / len(records), 6),
        "records": records,
    }
    out = Path(args.out) if args.out else ROOT / "runs" / f"{tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"\nmean score {summary['mean_score']:.3f}  cost ${summary['total_cost_usd']:.4f}  "
          f"tokens {summary['total_tokens']}  errors {summary['errors']}\nwrote {out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the proxy dev suite against serve.py.")
    ap.add_argument("--model", default=os.environ.get("MODEL_NAME", "gemini-3.8-flash"))
    ap.add_argument("--base-url", default=os.environ.get("MODEL_BASE_URL", "http://127.0.0.1:8083/v1"))
    ap.add_argument("--ablation", default="full", choices=sorted(ABLATIONS))
    ap.add_argument("--tasks", default="", help="comma-separated task ids")
    ap.add_argument("--tag", default="")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", default="")
    ap.add_argument("--regrade", nargs="*", default=None, metavar="RESULTS_JSON",
                    help="re-apply the graders to earlier run records and rewrite them")
    args = ap.parse_args()
    if args.regrade is not None:
        return regrade(args.regrade)
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
