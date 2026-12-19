import unittest
from dataclasses import FrozenInstanceError

from agent_gym import Bar, DEMO, momentum, replay


class ReplayTests(unittest.TestCase):
    def test_future_prices_do_not_change_decision_inputs(self):
        def capture(bars):
            seen = []
            list(replay(bars, lambda view: seen.append(view) or momentum(view)))
            return seen

        original = capture(DEMO)
        self.assertEqual(original, capture(DEMO[:-1] + (Bar(1, 2),)))
        self.assertEqual([v.history for v in original], [DEMO[:i] for i in range(1, len(DEMO))])
        with self.assertRaises(FrozenInstanceError):
            original[0].history[0].close = 0

    def test_gap_belongs_to_existing_position(self):
        bars = (Bar(10, 10), Bar(20, 23), Bar(21, 50))
        for entry, sign in [("buy", 1), ("sell", -1)]:
            actions = iter([entry, "exit"])
            first, last = replay(bars, lambda _: next(actions))
            self.assertEqual(first.reward, sign * 3)
            self.assertEqual(last.reward, sign * -2)
            self.assertEqual(last.equity, sign)
            self.assertEqual(last.position, 0)

    def test_rejects_invalid_actions(self):
        for sequence in [["exit"], ["buy", "buy"], ["sell", "buy"], ["unknown"], [None]]:
            with self.subTest(sequence=sequence), self.assertRaises(ValueError):
                actions = iter(sequence)
                list(replay(DEMO, lambda _: next(actions)))

    def test_reference_trace(self):
        steps = list(replay(DEMO, momentum))
        self.assertEqual([s.reward for s in steps], [0, 1, -2, -1, 2, -1, -2])
        self.assertEqual(steps[-1].equity, -3)
        self.assertEqual(list(replay(DEMO[:1], momentum)), [])
