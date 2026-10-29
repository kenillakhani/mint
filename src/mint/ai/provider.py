"""AI provider abstraction. Application code talks to `AIProvider`, never to a vendor CLI or SDK directly."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class AIError(RuntimeError):
    def __init__(self, kind: str, detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind  # timeout | auth | rate_limit | api_error | invalid_output | unavailable


@dataclass
class AIResult:
    output: dict[str, Any]
    provider: str
    model: str | None
    duration_ms: int
    cost_usd: float | None = None
    meta: dict[str, Any] = field(default_factory=dict)


class AIProvider(Protocol):
    name: str
    model: str | None

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> AIResult:
        """Return an object conforming to `schema` (JSON Schema). Raise AIError on failure."""
        ...


class DisabledProvider:
    name = "disabled"
    model = None

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> AIResult:
        raise AIError("unavailable", "AI provider disabled in config (ai.provider: disabled)")


class FakeProvider:
    """Deterministic provider for tests: returns canned outputs keyed by a substring of the prompt."""

    name = "fake"
    model = "fake-1"

    def __init__(self, responses: dict[str, dict] | None = None, default: dict | None = None):
        self.responses = responses or {}
        self.default = default
        self.calls: list[str] = []

    def complete_json(self, system: str, prompt: str, schema: dict[str, Any]) -> AIResult:
        self.calls.append(prompt)
        for key, out in self.responses.items():
            if key in prompt:
                return AIResult(output=out, provider=self.name, model=self.model, duration_ms=1)
        if self.default is not None:
            return AIResult(output=self.default, provider=self.name, model=self.model, duration_ms=1)
        raise AIError("invalid_output", "no canned response")
