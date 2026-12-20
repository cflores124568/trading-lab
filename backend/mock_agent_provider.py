"""Offline fixtures for the Phase 5B provider contract."""

from collections.abc import Iterable

from agent_provider import DecisionProvider, DecisionRequest, Model, ProviderError, ProviderReply


MOCK_MODEL = Model("mock", "scripted-v1")
Outcome = str | ProviderError


class ScriptedProvider:
    """Consume one scripted outcome per request, including failed attempts."""

    def __init__(self, outcomes: Iterable[Outcome]):
        self._outcomes = iter(outcomes)
        self.requests: list[DecisionRequest] = []

    @property
    def model(self) -> Model:
        return MOCK_MODEL

    def request(self, decision: DecisionRequest) -> ProviderReply:
        self.requests.append(decision)
        try:
            outcome = next(self._outcomes)
        except StopIteration:
            raise ProviderError("Mock script exhausted") from None
        if isinstance(outcome, ProviderError):
            raise outcome
        return ProviderReply(self.model, outcome, input_tokens=0, output_tokens=0, cost_usd=0)


def offline_provider(model: Model, outcomes: Iterable[Outcome]) -> DecisionProvider:
    if model != MOCK_MODEL:
        raise ValueError("Offline practice supports only mock/scripted-v1")
    return ScriptedProvider(outcomes)
