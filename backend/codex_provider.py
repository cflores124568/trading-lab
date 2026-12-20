"""One-shot ChatGPT subscription probe. Never run the response as a trade."""

import argparse
from dataclasses import asdict
from datetime import date
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from agent_gym import Observation, historical_bars
from agent_provider import DecisionRequest, Model, ProviderError, ProviderReply, ProviderTimeout, RateLimited

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["action", "reason"],
    "properties": {
        "action": {"type": "string", "enum": ["buy", "sell", "hold"]},
        "reason": {"type": "string"},
    },
}


def _run(args, directory, prompt=""):
    env = {k: os.environ[k] for k in ("HOME", "PATH", "USER") if k in os.environ}
    try:
        result = subprocess.run(["codex", *args], cwd=directory, env=env,
                                input=prompt, text=True, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise ProviderTimeout("Codex timed out") from None
    except OSError:
        raise ProviderError("Could not launch Codex") from None
    output = result.stdout + result.stderr
    if result.returncode:
        if any(s in output.lower() for s in ("usage limit", "rate limit", "rate_limit", "429")):
            raise RateLimited()
        raise ProviderError("Codex CLI failed")
    return output.strip()


class CodexSubscription:
    def __init__(self, *, allow_probe=False):
        self._allowed = allow_probe is True

    @property
    def model(self):
        return Model("codex_subscription", "cli-default")

    def request(self, decision: DecisionRequest) -> ProviderReply:
        if not self._allowed or decision.prompt_version != "probe-v1" or decision.observation.position:
            raise ProviderError("Expected an opted-in probe-v1 with a flat position")
        self._allowed = False
        with TemporaryDirectory() as directory:
            if _run(["login", "status"], directory) != "Logged in using ChatGPT":
                raise ProviderError("Expected ChatGPT login")
            schema = Path(directory) / "schema.json"
            answer = Path(directory) / "answer.json"
            schema.write_text(json.dumps(SCHEMA))
            prompt = ("Historical simulation only. No tools. Use only these completed bars. "
                      "Choose buy, sell or hold and give one short reason.\n"
                      + json.dumps(asdict(decision), allow_nan=False))
            _run(["exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                  "--skip-git-repo-check", "--sandbox", "read-only", "--no-subagents",
                  "--disable", "apps", "--disable", "plugins", "--disable", "shell_tool",
                  "-c", 'web_search="disabled"', "-c", 'forced_login_method="chatgpt"',
                  "--output-schema", str(schema), "--output-last-message", str(answer), "-"],
                 directory, prompt)
            try:
                content = answer.read_text().strip()
                data = json.loads(content)
            except (OSError, ValueError):
                raise ProviderError("Missing or invalid Codex response") from None
            if (not isinstance(data, dict) or set(data) != {"action", "reason"}
                    or data["action"] not in SCHEMA["properties"]["action"]["enum"]
                    or not isinstance(data["reason"], str) or not data["reason"].strip()):
                raise ProviderError("Unexpected Codex probe response")
            return ProviderReply(self.model, content)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-probe", action="store_true", required=True)
    args = parser.parse_args()
    try:
        bars = historical_bars("MES", date(2024, 1, 3))
        request = DecisionRequest(Observation(bars[:5], 0, 0), "probe-v1")
        print(CodexSubscription(allow_probe=args.allow_probe).request(request).content)
    except (ProviderError, OSError, ValueError) as exc:
        parser.error(str(exc))
