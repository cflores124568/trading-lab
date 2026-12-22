import json
import subprocess
import unittest
from unittest.mock import patch

from agent_gym import DEMO, Observation
from agent_provider import DecisionRequest, ProviderError, ProviderTimeout, RateLimited
from claude_provider import ClaudePro

REQUEST = DecisionRequest(Observation(DEMO[:2], 0, 0), "probe-v1")
AUTH = dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", subscriptionType="pro")


def response(**fields):
    return subprocess.CompletedProcess([], 0, json.dumps(fields), "")


@patch("claude_provider.subprocess.run")
class ClaudeTests(unittest.TestCase):
    def test_requires_confirmation(self, run):
        with self.assertRaises(ProviderError):
            ClaudePro().request(REQUEST)
        run.assert_not_called()

    def test_wrong_login(self, run):
        for key in AUTH:
            run.return_value = response(**{**AUTH, key: None})
            with self.assertRaises(ProviderError):
                ClaudePro(credits_disabled=True).request(REQUEST)
        self.assertEqual(run.call_count, len(AUTH))

    @patch.dict("os.environ", {"ANTHROPIC_API_KEY": "blocked", "CLAUDE_CODE_USE_BEDROCK": "1"})
    def test_isolated_one_shot(self, run):
        run.side_effect = [response(**AUTH), response(subtype="success", result="raw", total_cost_usd=1)]
        provider = ClaudePro("haiku", credits_disabled=True)
        reply = provider.request(REQUEST)
        self.assertEqual(reply.content, "raw")
        self.assertIsNone(reply.cost_usd)
        with self.assertRaises(ProviderError):
            provider.request(REQUEST)
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assertNotIn("ANTHROPIC_API_KEY", call.kwargs["env"])
            self.assertNotIn("CLAUDE_CODE_USE_BEDROCK", call.kwargs["env"])
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertIn("haiku", args)
        self.assertEqual(len(json.loads(run.call_args.kwargs["input"])["observation"]["history"]), 2)

    def test_stop_on_failure(self, run):
        for failure, error in [
            (response(is_error=True, result="rate limit"), RateLimited),
            (response(subtype="success", result=""), ProviderError),
            (subprocess.TimeoutExpired("claude", 60), ProviderTimeout),
        ]:
            run.reset_mock()
            run.side_effect = [response(**AUTH), failure]
            with self.assertRaises(error):
                ClaudePro(credits_disabled=True).request(REQUEST)
            self.assertEqual(run.call_count, 2)

    def test_day_mode_checks_login_once_and_enforces_cap(self, run):
        run.side_effect = [response(**AUTH)] + [
            response(subtype="success", result=text, usage={"input_tokens": 3, "cache_read_input_tokens": 4})
            for text in ("raw", '```json\n{"a": 1}\n```')]
        provider = ClaudePro("claude-sonnet-5-6", credits_disabled=True, max_requests=2,
                             prompt="Trade the day", prompt_version="day-v1")
        with self.assertRaises(ProviderError):
            provider.request(REQUEST)  # Wrong prompt version. Nothing is sent.
        run.assert_not_called()
        request = DecisionRequest(REQUEST.observation, "day-v1")
        self.assertEqual(provider.request(request).content, "raw")
        reply = provider.request(request)
        self.assertEqual((reply.content, reply.input_tokens), ('{"a": 1}', 7))
        with self.assertRaises(ProviderError):
            provider.request(request)
        self.assertEqual(run.call_count, 3)
        self.assertIn("Trade the day", run.call_args.args[0])

    def test_subscription_limit_message(self, run):
        run.side_effect = [response(**AUTH), response(is_error=True, result="You've hit your session limit")]
        with self.assertRaises(RateLimited):
            ClaudePro(credits_disabled=True).request(REQUEST)
