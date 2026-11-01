"""Runs AI tasks: render prompt -> cache lookup -> provider call -> schema + post validation -> log.

Every call (including cache hits and failures) is recorded in the ai_calls table with the prompt version,
provider, model, input hash, duration and cost, so any AI-derived output can be traced and re-run.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from mint.ai.claude_cli import ClaudeCLIProvider
from mint.ai.provider import AIError, AIProvider, AIResult, DisabledProvider
from mint.ai.tasks import SYSTEM_PROMPT, TASKS
from mint.config import load_config


def provider_from_config(cfg: dict | None = None) -> AIProvider:
    ai = (cfg or load_config())["ai"]
    if ai.get("provider") == "claude_cli":
        return ClaudeCLIProvider(model=ai.get("model"), timeout=ai.get("timeout_seconds", 180),
                                 max_retries=ai.get("max_retries", 1), max_budget_usd=ai.get("max_budget_usd_per_call"))
    return DisabledProvider()


def _log(con, **row) -> None:
    con.execute("INSERT INTO ai_calls (call_id, task, prompt_version, provider, model, input_hash, started_at, "
                "duration_ms, status, cost_usd, error, output) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [str(uuid.uuid4()), row["task"], row["version"], row["provider"], row.get("model"), row["input_hash"],
                 row["started_at"], row.get("duration_ms"), row["status"], row.get("cost_usd"), row.get("error"),
                 json.dumps(row["output"]) if row.get("output") is not None else None])


@contextmanager
def _session(con):
    """The caller's connection, or (con=None) a short-lived one so no DuckDB write lock is held during the AI call."""
    if con is not None:
        yield con
        return
    from mint.storage.db import connect
    with connect(wait_seconds=120) as c:  # the log row carries a paid result; wait out other writers
        yield c


def run_task(con, task_name: str, inputs: dict, provider: AIProvider | None = None, use_cache: bool = True,
             cache_ttl_hours: float | None = None) -> tuple[dict, dict]:
    """Returns (validated_output, meta). Raises AIError on failure (after logging it).

    Pass con=None to open a short connection for the cache lookup and another for the log, holding none while the
    provider runs (batch jobs, parallel threads)."""
    task = TASKS[task_name]
    provider = provider or provider_from_config()
    prompt = task.render(inputs)
    input_hash = hashlib.sha256(f"{task.name}|{task.version}|{provider.name}|{provider.model}|{SYSTEM_PROMPT}|{prompt}"
                                .encode()).hexdigest()
    started = datetime.now(timezone.utc)
    base = {"task": task.name, "version": task.version, "provider": provider.name, "model": provider.model,
            "input_hash": input_hash, "started_at": started}
    ttl = cache_ttl_hours if cache_ttl_hours is not None else load_config()["ai"].get("cache_ttl_hours", 168)
    if use_cache:
        with _session(con) as c:
            hit = c.execute("SELECT output, model, started_at FROM ai_calls WHERE input_hash = ? AND status = 'ok' "
                            "AND started_at >= ? ORDER BY started_at DESC LIMIT 1",
                            [input_hash, started - timedelta(hours=ttl)]).fetchone()
            if hit:
                _log(c, **base, status="cached", output=None, duration_ms=0)
        if hit:
            return json.loads(hit[0]), {"cached": True, "model": hit[1], "computed_at": str(hit[2]),
                                        "prompt_version": task.version, "provider": provider.name}
    try:
        res: AIResult = provider.complete_json(SYSTEM_PROMPT, prompt, task.schema())
    except AIError as e:
        with _session(con) as c:
            _log(c, **base, status="error", error=str(e)[:500], output=None)
        raise
    try:
        parsed = task.output_model.model_validate(res.output)
    except ValidationError as e:
        with _session(con) as c:
            _log(c, **base, status="invalid_output", error=str(e)[:500], output=res.output,
                 duration_ms=res.duration_ms, cost_usd=res.cost_usd)
        raise AIError("invalid_output", f"{task.name} output failed schema validation: {e.error_count()} errors")
    problems = task.post_validate(parsed, inputs) if task.post_validate else []
    if problems:
        with _session(con) as c:
            _log(c, **base, status="invalid_output", error="; ".join(problems), output=res.output,
                 duration_ms=res.duration_ms, cost_usd=res.cost_usd)
        raise AIError("invalid_output", "; ".join(problems))
    out = parsed.model_dump(mode="json")
    with _session(con) as c:
        _log(c, **{**base, "model": res.model}, status="ok", output=out, duration_ms=res.duration_ms,
             cost_usd=res.cost_usd)
    return out, {"cached": False, "model": res.model, "cost_usd": res.cost_usd, "duration_ms": res.duration_ms,
                 "prompt_version": task.version, "provider": provider.name}
