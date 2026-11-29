"""What the assistant expects from a model, and what each call costs. Models return structured output; the
assistant renders the words, so every number in an answer can be checked against a tool result."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class Parse:
    intent: dict
    confidence: float


@dataclass
class Draft:
    numbers: list[float]
    names: list[str]
    abstained: bool = False


class ModelClient(Protocol):
    tier: str

    def parse(self, text: str, attempt: int = 0) -> Parse: ...

    def compose(self, text: str, facts: list[float], names: list[str], attempt: int = 0) -> Draft: ...

    def answer_raw(self, text: str, n_lines: int) -> Draft: ...

    def choose_definition(self, metric: str, options: list[str], text: str) -> str: ...

    def scan(self, client_id: str, month: int) -> list[str]: ...

    def review(self, client_id: str, month: int, kind: str) -> bool: ...


@dataclass
class Meter:
    """Token use and cost per call. The system prompt is cached after a model's first call when caching is on."""

    prices: dict
    cache_prefix: bool = True
    calls: list[dict] = field(default_factory=list)
    _warm: set[str] = field(default_factory=set)

    def charge(self, tier: str, step: str, prefix: int, body: int, out: int) -> dict:
        p = self.prices[tier]
        cached = prefix if (self.cache_prefix and tier in self._warm) else 0
        self._warm.add(tier)
        fresh = prefix + body - cached
        cost = (fresh * p["input"] + cached * p["cached_input"] + out * p["output"]) / 1e6
        latency = p["latency_s"] + out / p["out_tokens_per_s"]
        call = {"tier": tier, "step": step, "input": prefix + body, "cached": cached, "output": out,
                "cost": cost, "latency": latency}
        self.calls.append(call)
        return call
