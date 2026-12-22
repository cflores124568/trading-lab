"""Phase 5B provider boundary. Replies are untrusted and cannot execute trades."""

from dataclasses import dataclass
from typing import Protocol


class DecisionView(Protocol):
    """A frozen dataclass of JSON values holding only what was known at the time."""
    @property
    def position(self) -> int: ...


@dataclass(frozen=True)
class Model:
    provider: str
    name: str


@dataclass(frozen=True)
class DecisionRequest:
    observation: DecisionView
    prompt_version: str


@dataclass(frozen=True)
class ProviderReply:
    model: Model
    content: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class ProviderError(Exception):
    """Stop this decision. Never silently substitute a different model or action."""


class RateLimited(ProviderError):
    def __init__(self, retry_after_seconds: int | None = None):
        super().__init__("Provider usage limit reached")
        self.retry_after_seconds = retry_after_seconds


class ProviderTimeout(ProviderError):
    pass


class DecisionProvider(Protocol):
    @property
    def model(self) -> Model: ...

    def request(self, decision: DecisionRequest) -> ProviderReply:
        """Return raw content or raise ProviderError. No execution or fallback."""
        ...
