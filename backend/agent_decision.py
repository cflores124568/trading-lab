"""Shared trading decision format. Provider replies are untrusted until they parse here."""

from dataclasses import dataclass
import json

ACTIONS = ("buy", "sell", "hold", "exit")


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    stop: float | None = None


class InvalidDecision(ValueError):
    """The reply cannot be used. Place no order and never guess what it meant."""


def parse_decision(content: str, position: int) -> Decision:
    """Accept only {"action", "stop", "reason"}. Risk rules judge the trade separately.

    Entries need a stop price. Holding a position may move it. Otherwise it is ignored.
    """
    try:
        data = json.loads(content)
    except (TypeError, ValueError, RecursionError):
        raise InvalidDecision("Reply is not JSON") from None
    if not isinstance(data, dict) or set(data) != {"action", "stop", "reason"}:
        raise InvalidDecision("Expected exactly action, stop and reason")
    action, stop, reason = data["action"], data["stop"], data["reason"]
    if action not in ACTIONS:
        raise InvalidDecision(f"Expected action to be one of {', '.join(ACTIONS)}")
    if not isinstance(reason, str) or not reason.strip():
        raise InvalidDecision("Expected a written reason")
    if action == "exit" and not position:
        raise InvalidDecision("Nothing to exit while flat")
    if stop is not None:
        if type(stop) not in (int, float) or not 0 < stop < 1e9:
            raise InvalidDecision("Expected stop to be a price or null")
        stop = float(stop)
    if action in ("buy", "sell") and stop is None:
        raise InvalidDecision("Every entry needs a stop price")
    if action == "exit" or (action == "hold" and not position):
        stop = None
    return Decision(action, reason.strip(), stop)
