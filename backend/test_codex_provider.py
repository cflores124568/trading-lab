import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from agent_gym import DEMO, Observation
from agent_provider import DecisionRequest, ProviderError, ProviderTimeout, RateLimited
from codex_provider import CodexSubscription

REQUEST = DecisionRequest(Observation(DEMO[:2], 0, 0), "probe-v1")
LOGIN = subprocess.CompletedProcess([], 0, "", "Logged in using ChatGPT\n")


@patch("codex_provider.subprocess.run")
class CodexTests(unittest.TestCase):
    def test_fail_closed(self, run):
        with self.assertRaises(ProviderError):
            CodexSubscription().request(REQUEST)
        run.assert_not_called()
        run.return_value = subprocess.CompletedProcess([], 0, "API key", "")
        with self.assertRaises(ProviderError):
            CodexSubscription(allow_probe=True).request(REQUEST)
        run.assert_called_once()

    @patch.dict("os.environ", {"OPENAI_API_KEY": "blocked", "CODEX_API_KEY": "blocked"})
    def test_one_shot(self, run):
        def invoke(args, **kw):
            self.assertFalse({"OPENAI_API_KEY", "CODEX_API_KEY"} & kw["env"].keys())
            if args[1] == "login":
                return LOGIN
            self.assertIn("--ignore-user-config", args)
            self.assertIn("read-only", args)
            self.assertEqual(len(json.loads(kw["input"].splitlines()[-1])["observation"]["history"]), 2)
            Path(args[args.index("--output-last-message")+1]).write_text('{"action":"hold","reason":"flat"}')
            return subprocess.CompletedProcess([], 0, "", "")

        run.side_effect = invoke
        provider = CodexSubscription(allow_probe=True)
        self.assertEqual(json.loads(provider.request(REQUEST).content)["action"], "hold")
        with self.assertRaises(ProviderError):
            provider.request(REQUEST)
        self.assertEqual(run.call_count, 2)

    def test_failures(self, run):
        for result, error in [
            (subprocess.CompletedProcess([], 1, "", "usage limit"), RateLimited),
            (subprocess.TimeoutExpired("codex", 60), ProviderTimeout),
            (subprocess.CompletedProcess([], 0, "", ""), ProviderError),
        ]:
            run.reset_mock()
            run.side_effect = [LOGIN, result]
            with self.assertRaises(error):
                CodexSubscription(allow_probe=True).request(REQUEST)
            self.assertEqual(run.call_count, 2)
