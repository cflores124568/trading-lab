import unittest
from dataclasses import FrozenInstanceError
from unittest.mock import patch

from agent_gym import Bar, DEMO, Observation, replay
from agent_provider import (
    DecisionProvider, DecisionRequest, Model, ProviderError, ProviderReply,
    ProviderTimeout, RateLimited,
)
from mock_agent_provider import MOCK_MODEL, ScriptedProvider, offline_provider


REQUEST = DecisionRequest(Observation(DEMO[:1], 0, 0), "practice-v1")


class ProviderTests(unittest.TestCase):
    def test_repeatable_script_and_zero_usage(self):
        script = ('{"action":"hold"}', "malformed response")
        for _ in range(2):
            provider = offline_provider(MOCK_MODEL, script)
            for raw in script:
                self.assertEqual(provider.request(REQUEST), ProviderReply(MOCK_MODEL, raw, 0, 0, 0))
            with self.assertRaisesRegex(ProviderError, "exhausted"):
                provider.request(REQUEST)

    def test_no_implicit_retry_or_fallback(self):
        provider = ScriptedProvider([RateLimited(3600), ProviderTimeout(), "next"])
        with self.assertRaises(RateLimited) as caught:
            provider.request(REQUEST)
        self.assertEqual(caught.exception.retry_after_seconds, 3600)
        self.assertEqual(provider.requests, [REQUEST])
        with self.assertRaises(ProviderTimeout):
            provider.request(REQUEST)
        self.assertEqual(provider.request(REQUEST).content, "next")
        self.assertEqual(provider.model, MOCK_MODEL)

    def test_offline_selection(self):
        with patch("socket.socket.connect", side_effect=AssertionError), \
             patch("subprocess.Popen", side_effect=AssertionError):
            for model in (Model("remote", "scripted-v1"), Model("mock", "unknown")):
                with self.assertRaises(ValueError):
                    offline_provider(model, [])
            offline_provider(MOCK_MODEL, ["raw"]).request(REQUEST)

    def test_blind_requests(self):
        def capture(bars):
            provider = ScriptedProvider(["ignored"] * (len(bars) - 1))

            def observe(view):
                provider.request(DecisionRequest(view, "practice-v1"))
                return "hold"  # Never execute raw provider output.

            list(replay(bars, observe))
            return provider.requests

        requests = capture(DEMO)
        self.assertEqual(requests, capture(DEMO[:-1] + (Bar(1, 2),)))
        self.assertEqual(requests[0], REQUEST)
        self.assertEqual(requests[-1].observation.history, DEMO[:-1])
        with self.assertRaises(FrozenInstanceError):
            requests[0].prompt_version = "changed"

    def test_another_adapter_needs_no_mock_inheritance(self):
        class Fixture:
            model = Model("fixture", "v2")

            def request(self, decision: DecisionRequest) -> ProviderReply:
                return ProviderReply(self.model, decision.prompt_version)

        def ask(provider: DecisionProvider):
            return provider.request(REQUEST)

        reply = ask(Fixture())
        self.assertEqual(reply.content, "practice-v1")
        self.assertIsNone(reply.cost_usd)  # Unknown usage is distinct from zero.
        self.assertEqual(ask(ScriptedProvider(["test"])).content, "test")
