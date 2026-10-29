"""Claude via the locally installed Claude Code CLI (`claude -p`), verified against CLI 2.1.x:

    claude -p --output-format json --json-schema <schema> --tools "" --model <alias>
           --system-prompt <text> --no-session-persistence --strict-mcp-config --max-budget-usd <n>

The result JSON carries `structured_output` (schema-validated by the CLI), `is_error`, `total_cost_usd`,
`duration_ms`. Isolation: the process runs in an empty temp directory (no project CLAUDE.md or settings),
with all tools disabled, no MCP servers and no session persistence, so the model can only return text.
Authentication is whatever the CLI already uses (OAuth login or env); MINT never reads or logs credentials.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from typing import Any

from mint.ai.provider import AIError, AIResult


class ClaudeCLIProvider:
    name = "claude_cli"

    def __init__(self, model: str | None = "sonnet", timeout: float = 180, max_retries: int = 1,
                 max_budget_usd: float | None = 0.5, binary: str = "claude"):
        self.model, self.timeout, self.max_retries = model, timeout, max_retries
        self.max_budget_usd, self.binary = max_budget_usd, binary

    def available(self) -> bool:
        return shutil.which(self.binary) is not None

    def _cmd(self, system: str, schema: dict[str, Any]) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "json", "--json-schema", json.dumps(schema),
               "--tools", "", "--system-prompt", system, "--no-session-persistence", "--strict-mcp-config",
               "--disable-slash-commands"]
        if self.model:
            cmd += ["--model", self.model]
        if self.max_budget_usd:
            cmd += ["--max-budget-usd", str(self.max_budget_usd)]
        return cmd

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> AIResult:
        if not self.available():
            raise AIError("unavailable", f"`{self.binary}` not found on PATH")
        last: AIError | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return self._once(system, prompt, schema)
            except AIError as e:
                last = e
                if e.kind not in ("timeout", "rate_limit", "api_error"):
                    raise
                time.sleep(min(5 * (attempt + 1), 20))
        assert last is not None
        raise last

    def _once(self, system: str, prompt: str, schema: dict[str, Any]) -> AIResult:
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="mint-ai-") as cwd:
            try:
                proc = subprocess.run(self._cmd(system, schema), input=prompt, capture_output=True, text=True,
                                      timeout=self.timeout, cwd=cwd)
            except subprocess.TimeoutExpired:
                raise AIError("timeout", f"claude CLI exceeded {self.timeout}s")
        duration = int((time.monotonic() - started) * 1000)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise AIError("api_error" if proc.returncode else "invalid_output",
                          f"non-JSON CLI output (exit {proc.returncode}): {proc.stderr.strip()[:300] or proc.stdout[:300]}")
        if data.get("is_error"):
            msg = str(data.get("result") or data.get("terminal_reason") or "unknown error")
            low = msg.lower()
            kind = "auth" if "auth" in low or "login" in low else "rate_limit" if "rate" in low or "429" in low \
                else "api_error"
            raise AIError(kind, msg[:300])
        out = data.get("structured_output")
        if out is None:
            try:
                out = json.loads(data.get("result") or "")
            except json.JSONDecodeError:
                raise AIError("invalid_output", "no structured_output in CLI result")
        models = list((data.get("modelUsage") or {}).keys())
        return AIResult(output=out, provider=self.name, model=models[0] if models else self.model,
                        duration_ms=data.get("duration_ms") or duration, cost_usd=data.get("total_cost_usd"),
                        meta={"session_id": data.get("session_id"), "num_turns": data.get("num_turns")})
