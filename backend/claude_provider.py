"""Opt-in Claude Pro adapter and one-shot connectivity probe. No trading or retries."""

import argparse
from dataclasses import asdict
from datetime import date
import json
import os
import subprocess
from tempfile import TemporaryDirectory

from agent_gym import Observation, historical_bars
from agent_provider import (
    DecisionRequest, Model, ProviderError, ProviderReply, ProviderTimeout, RateLimited,
)

MODELS = ("sonnet", "haiku", "opus", "claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5-5",
          "claude-opus-5-6")
EFFORT = "medium"
PROBE_PROMPT = ("Offline historical simulation. Use only the completed bars "
                "provided. Return only JSON with action (buy, sell or hold) and a short reason.")


def _call(args, directory, env, prompt=""):
    try:
        result = subprocess.run(
            ["claude", *args], cwd=directory, env=env, input=prompt,
            text=True, capture_output=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        raise ProviderTimeout("Claude timed out") from None
    except OSError:
        raise ProviderError("Could not start Claude CLI") from None
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    if result.returncode or not isinstance(data, dict) or data.get("is_error"):
        error = (result.stdout + result.stderr).lower()
        if any(s in error for s in ("rate_limit", "rate limit", "limit reached", "429", "usage limit", "hit your")):
            raise RateLimited()
        raise ProviderError("Claude CLI failed or returned invalid JSON")
    return data


def _unfence(text):
    """Drop one Markdown code fence around the whole reply. Leave anything else alone."""
    lines = text.strip().splitlines()
    if len(lines) > 2 and lines[0] in ("```", "```json") and lines[-1] == "```":
        return "\n".join(lines[1:-1])
    return text


class ClaudePro:
    """Allow a fixed number of requests, one by default, all using one prompt."""

    def __init__(self, name="sonnet", *, credits_disabled=False, max_requests=1,
                 prompt=PROBE_PROMPT, prompt_version="probe-v1"):
        if name not in MODELS:
            raise ValueError("Unsupported Claude model")
        self._model = Model("claude_subscription", name)
        self._remaining = max_requests if credits_disabled is True else 0
        self._prompt, self._version = prompt, prompt_version
        self._checked = False

    @property
    def model(self):
        return self._model

    def request(self, decision: DecisionRequest) -> ProviderReply:
        if self._remaining < 1 or decision.prompt_version != self._version:
            raise ProviderError(f"Confirm usage credits are off, use {self._version} and stay within the cap")
        self._remaining -= 1
        env = {key: os.environ[key] for key in ("PATH", "HOME", "USER") if key in os.environ}
        env["CLAUDE_CODE_SAFE_MODE"] = "1"
        with TemporaryDirectory() as directory:
            if not self._checked:
                auth = _call(["auth", "status", "--json"], directory, env)
                if not (auth.get("loggedIn") is True and auth.get("authMethod") == "claude.ai"
                        and auth.get("apiProvider") == "firstParty" and auth.get("subscriptionType") == "pro"):
                    raise ProviderError("Expected direct Claude Pro subscription login")
                self._checked = True
            reply = _call([
                "-p", "--safe-mode", "--tools", "", "--strict-mcp-config",
                "--disable-slash-commands", "--no-session-persistence",
                "--model", self.model.name, "--effort", EFFORT, "--output-format", "json",
                "--system-prompt", self._prompt,
            ], directory, env, json.dumps(asdict(decision), allow_nan=False))
        content = reply.get("result")
        if reply.get("subtype") != "success" or not isinstance(content, str) or not content.strip():
            raise ProviderError("Missing successful Claude result")
        usage = reply.get("usage") or {}
        # CLI cost estimates do not establish the amount billed to a subscription.
        tokens = usage.get("input_tokens")
        if tokens is not None:  # Cached input is reported separately.
            tokens += sum(usage.get(f"cache_{k}_input_tokens") or 0 for k in ("creation", "read"))
        return ProviderReply(self.model, _unfence(content), tokens, usage.get("output_tokens"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-credits-off", action="store_true", required=True)
    parser.add_argument("--model", default="sonnet", choices=("sonnet", "haiku", "opus"))
    args = parser.parse_args()
    try:
        bars = historical_bars("MES", date(2024, 1, 3))
        decision = DecisionRequest(Observation(bars[:5], 0, 0), "probe-v1")
        provider = ClaudePro(args.model, credits_disabled=args.confirm_credits_off)
        print(json.dumps(asdict(provider.request(decision)), indent=2))
    except (ProviderError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
