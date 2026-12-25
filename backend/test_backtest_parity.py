#!/usr/bin/env python3

"""Parity harness: the C++ kernel must match the Python oracle exactly.

The Python loop in `backtest_engine._run_python` is the reference
implementation. This test throws a deterministic tick-aligned random walk at
both engines across every execution mode combo and demands identical trades
and equity curves, down to the float. If this fails after touching
`backtest_core.cpp`, the kernel drifted — fix the C++, not the test.
"""

import os
import sys
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))

from services.backtest_engine import (
    _CPP_AVAILABLE,
    _CPP_BATCH_AVAILABLE,
    _CPP_CLOSE_ONLY,
    _run_cpp,
    _run_python,
    run_backtest,
    run_backtest_batch,
)

TICK = 0.25
N_BARS = 4000


def _random_walk_bars() -> pd.DataFrame:
    # Everything stays on the 0.25 tick grid so both engines work with exactly
    # representable floats and parity can be checked with == instead of tolerances.
    rng = np.random.RandomState(42)
    steps = rng.randint(-8, 9, size=N_BARS)
    closes = 20_000.0 + TICK * np.cumsum(steps)
    opens = np.roll(closes, 1)
    opens[0] = closes[0]
    highs = np.maximum(opens, closes) + TICK * rng.randint(0, 16, size=N_BARS)
    lows = np.minimum(opens, closes) - TICK * rng.randint(0, 16, size=N_BARS)

    signals = np.zeros(N_BARS, dtype=int)
    signal_idx = rng.choice(N_BARS, size=400, replace=False)
    signals[signal_idx] = rng.choice([-1, 1], size=400)

    atr = pd.Series(highs - lows).rolling(14, min_periods=1).mean().to_numpy()

    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "signal": signals,
            "atr_14": atr,
        },
        index=pd.date_range("2024-01-02 09:30", periods=N_BARS, freq="1min"),
    )


@unittest.skipUnless(_CPP_AVAILABLE, "compiled backtest_core module not available")
class KernelParityTests(unittest.TestCase):
    # (execution_mode, stop_loss_ticks, take_profit_ticks)
    MODE_COMBOS = [
        ("bar", None, None),
        ("bar", 20.0, None),
        ("bar", None, 30.0),
        ("bar", 20.0, 30.0),
        ("synthetic_quotes", None, None),
        ("synthetic_quotes", 20.0, 30.0),
    ]

    def test_cpp_matches_python_oracle_in_every_mode(self):
        df = _random_walk_bars()

        for execution_mode, stop_ticks, tp_ticks in self.MODE_COMBOS:
            with self.subTest(mode=execution_mode, stop=stop_ticks, tp=tp_ticks):
                common = dict(
                    initial_balance=100_000.0,
                    position_size=2.0,
                    commission=5.0,
                    tick_size=TICK,
                    tick_value=12.5,
                    slippage_ticks=1.0,
                )
                spread = dict(
                    spread_ticks=2,
                    volatile_bar_threshold_ticks=12,
                    volatile_bar_extra_ticks=1,
                )

                cpp = _run_cpp(
                    df,
                    *common.values(),
                    stop_loss_ticks=stop_ticks,
                    take_profit_ticks=tp_ticks,
                    use_synthetic_quotes=execution_mode == "synthetic_quotes",
                    **spread,
                )
                oracle = _run_python(
                    df,
                    *common.values(),
                    stop_loss_ticks=stop_ticks,
                    take_profit_ticks=tp_ticks,
                    execution_mode=execution_mode,
                    **spread,
                )

                self.assertGreater(len(oracle["trades"]), 10, "oracle produced too few trades to prove anything")
                self.assertEqual(len(cpp["trades"]), len(oracle["trades"]))
                for cpp_trade, py_trade in zip(cpp["trades"], oracle["trades"]):
                    for field in ("entry_time", "exit_time", "side", "quantity", "entry_price", "exit_price", "pnl", "exit_reason"):
                        self.assertEqual(cpp_trade[field], py_trade[field], f"trade field '{field}' drifted")

                self.assertEqual(cpp["equity_curve"], oracle["equity_curve"])

    def test_cpp_matches_python_oracle_for_dynamic_exits(self):
        df = _random_walk_bars()

        cases = [
            ("bar", dict(stop_loss_atr=1.0, take_profit_atr=2.0)),
            ("bar", dict(stop_loss_ticks=20.0, trailing_stop_ticks=12.0)),
            ("bar", dict(stop_loss_atr=1.5, trailing_stop_atr=2.0,
                         trailing_activation_r=1.0, breakeven_at_r=1.0)),
            ("bar", dict(stop_loss_ticks=20.0, time_stop_bars=17)),
            ("bar", dict(stop_loss_ticks=20.0, take_profit_ticks=30.0,
                         exit_at_session_end=True)),
            ("synthetic_quotes", dict(stop_loss_atr=2.0, trailing_stop_atr=1.5,
                                      trailing_activation_r=0.5, breakeven_at_r=1.0,
                                      time_stop_bars=30, exit_at_session_end=True)),
        ]

        for execution_mode, policy in cases:
            with self.subTest(mode=execution_mode, policy=policy):
                common = dict(
                    initial_balance=100_000.0,
                    position_size=2.0,
                    commission=5.0,
                    tick_size=TICK,
                    tick_value=12.5,
                    slippage_ticks=1.0,
                )
                spread = dict(
                    spread_ticks=2,
                    volatile_bar_threshold_ticks=12,
                    volatile_bar_extra_ticks=1,
                )
                stop_ticks = policy.get("stop_loss_ticks")
                tp_ticks = policy.get("take_profit_ticks")
                exit_policy = {
                    key: value
                    for key, value in policy.items()
                    if key not in ("stop_loss_ticks", "take_profit_ticks")
                }

                cpp = _run_cpp(
                    df,
                    *common.values(),
                    stop_loss_ticks=stop_ticks,
                    take_profit_ticks=tp_ticks,
                    use_synthetic_quotes=execution_mode == "synthetic_quotes",
                    exit_policy=exit_policy,
                    **spread,
                )
                oracle = _run_python(
                    df,
                    *common.values(),
                    stop_loss_ticks=stop_ticks,
                    take_profit_ticks=tp_ticks,
                    execution_mode=execution_mode,
                    exit_policy=exit_policy,
                    **spread,
                )

                self.assertGreater(len(oracle["trades"]), 10, "oracle produced too few trades to prove anything")
                self.assertEqual(len(cpp["trades"]), len(oracle["trades"]))
                for cpp_trade, py_trade in zip(cpp["trades"], oracle["trades"]):
                    for field in ("entry_time", "exit_time", "side", "quantity", "entry_price", "exit_price", "pnl", "exit_reason"):
                        self.assertEqual(cpp_trade[field], py_trade[field], f"trade field '{field}' drifted")

                self.assertEqual(cpp["equity_curve"], oracle["equity_curve"])

    def test_cpp_matches_python_oracle_for_risk_sizing(self):
        df = _random_walk_bars()
        common = dict(
            initial_balance=100_000.0,
            position_size=2,
            commission=5.0,
            tick_size=TICK,
            tick_value=12.5,
            slippage_ticks=1.0,
        )
        sizing = dict(
            sizing_mode="risk_percent",
            risk_per_trade_pct=2.0,
            max_position_size=5,
        )

        cpp = _run_cpp(
            df,
            *common.values(),
            stop_loss_ticks=20.0,
            take_profit_ticks=30.0,
            **sizing,
        )
        oracle = _run_python(
            df,
            *common.values(),
            20.0,
            30.0,
            "bar",
            2,
            12,
            1,
            **sizing,
        )

        self.assertGreater(len(oracle["trades"]), 10)
        self.assertEqual(len(cpp["trades"]), len(oracle["trades"]))
        for cpp_trade, py_trade in zip(cpp["trades"], oracle["trades"]):
            for field in (
                "entry_time", "exit_time", "side", "quantity", "entry_price",
                "exit_price", "pnl", "exit_reason", "initial_risk",
                "risk_budget", "r_multiple", "risk_exceeded", "commission",
            ):
                self.assertEqual(cpp_trade[field], py_trade[field], f"trade field '{field}' drifted")
        self.assertEqual(cpp["equity_curve"], oracle["equity_curve"])


@unittest.skipUnless(_CPP_BATCH_AVAILABLE, "compiled batch entry point not available")
class BatchParityTests(unittest.TestCase):
    def test_batch_matches_python_oracle_per_run(self):
        df = _random_walk_bars()
        base_signals = df["signal"].to_numpy()

        # A handful of distinct signal variants, like a small parameter grid
        # would produce over one shared dataset.
        rng = np.random.RandomState(11)
        signal_arrays = [np.roll(base_signals, shift) for shift in (0, 3, 7, 13)]
        signal_arrays += [base_signals * rng.choice([0, 1], size=N_BARS) for _ in range(4)]

        for execution_mode, policy in [
            ("bar", {}),
            ("bar", {"stop_loss_ticks": 20.0, "take_profit_ticks": 30.0}),
            ("synthetic_quotes", {}),
            ("synthetic_quotes", {"stop_loss_ticks": 20.0, "take_profit_ticks": 30.0}),
            ("bar", {
                "stop_loss_atr": 1.0,
                "trailing_stop_atr": 1.5,
                "breakeven_at_r": 1.0,
                "time_stop_bars": 17,
                "exit_at_session_end": True,
            }),
        ]:
            stop_ticks = policy.get("stop_loss_ticks")
            tp_ticks = policy.get("take_profit_ticks")
            exit_policy = {
                key: value
                for key, value in policy.items()
                if key not in ("stop_loss_ticks", "take_profit_ticks")
            }
            with self.subTest(mode=execution_mode, policy=policy):
                config = dict(
                    initial_balance=100_000.0,
                    position_size=2.0,
                    commission=5.0,
                    tick_size=TICK,
                    tick_value=12.5,
                    slippage_ticks=1.0,
                    stop_loss_ticks=stop_ticks,
                    take_profit_ticks=tp_ticks,
                    spread_ticks=2,
                    volatile_bar_threshold_ticks=12,
                    volatile_bar_extra_ticks=1,
                    atr_period=14,
                    **exit_policy,
                )

                batch = run_backtest_batch(
                    df.drop(columns=["signal"]),
                    signal_arrays,
                    execution_mode=execution_mode,
                    **config,
                )

                self.assertEqual(len(batch), len(signal_arrays))
                for run_index, signals in enumerate(signal_arrays):
                    oracle = _run_python(
                        df.assign(signal=signals),
                        config["initial_balance"],
                        config["position_size"],
                        config["commission"],
                        config["tick_size"],
                        config["tick_value"],
                        config["slippage_ticks"],
                        stop_ticks,
                        tp_ticks,
                        execution_mode,
                        config["spread_ticks"],
                        config["volatile_bar_threshold_ticks"],
                        config["volatile_bar_extra_ticks"],
                        exit_policy=exit_policy,
                        atr_period=14,
                    )
                    self.assertEqual(
                        batch[run_index]["trades"], oracle["trades"],
                        f"run {run_index} trades drifted",
                    )
                    self.assertEqual(batch[run_index]["equity_curve"], oracle["equity_curve"])

    def test_batch_matches_python_oracle_for_risk_sizing(self):
        df = _random_walk_bars()
        base_signals = df["signal"].to_numpy()
        signal_arrays = [base_signals, np.roll(base_signals, shift=7)]
        sizing = dict(
            sizing_mode="risk_percent",
            risk_per_trade_pct=2.0,
            max_position_size=5,
        )

        batch = run_backtest_batch(
            df.drop(columns=["signal"]),
            signal_arrays,
            initial_balance=100_000.0,
            position_size=2,
            commission=5.0,
            tick_size=TICK,
            tick_value=12.5,
            slippage_ticks=1.0,
            stop_loss_ticks=20.0,
            take_profit_ticks=30.0,
            **sizing,
        )

        for run_index, signals in enumerate(signal_arrays):
            oracle = _run_python(
                df.assign(signal=signals),
                100_000.0,
                2,
                5.0,
                TICK,
                12.5,
                1.0,
                20.0,
                30.0,
                "bar",
                2,
                12,
                1,
                **sizing,
            )
            self.assertEqual(len(batch[run_index]["trades"]), len(oracle["trades"]))
            for batch_trade, py_trade in zip(batch[run_index]["trades"], oracle["trades"]):
                for field in ("quantity", "pnl", "initial_risk", "risk_budget", "r_multiple", "risk_exceeded"):
                    self.assertEqual(batch_trade[field], py_trade[field], f"trade field '{field}' drifted")
            self.assertEqual(batch[run_index]["equity_curve"], oracle["equity_curve"])


class CloseOnlySignalTests(unittest.TestCase):
    """A signal of 2 or -2 closes the opposite position and never opens one."""

    def frame(self):
        df = _random_walk_bars()
        weaken = np.random.RandomState(5).rand(N_BARS) < 0.4
        return df.assign(signal=np.where(weaken, df["signal"] * 2, df["signal"]))

    def test_close_only_signals_never_open_a_position(self):
        df = self.frame()
        opened = df.index[1:][df["signal"].abs().to_numpy()[:-1] == 1]
        trades = _run_python(df, 100_000.0, 1, 5.0, TICK, 12.5, 1.0, None, None, "bar", 1, 12, 1)["trades"]
        self.assertTrue({t["entry_time"] for t in trades} <= {at.isoformat() for at in opened})
        weak = {at.isoformat() for at in df.index[1:][df["signal"].abs().to_numpy()[:-1] == 2]}
        self.assertTrue(weak & {t["exit_time"] for t in trades if t["exit_reason"] == "signal_flip"})

    @unittest.skipUnless(_CPP_CLOSE_ONLY, "compiled kernel predates close-only signals")
    def test_kernel_matches_python_oracle(self):
        df = self.frame()
        for mode in ("bar", "synthetic_quotes"):
            for brackets in ((None, None), (20.0, 30.0)):
                with self.subTest(mode=mode, brackets=brackets):
                    args = (100_000.0, 1, 5.0, TICK, 12.5, 1.0, *brackets)
                    oracle = _run_python(df, *args, mode, 1, 12, 1)
                    self.assertEqual(_run_cpp(df, *args, mode == "synthetic_quotes", 1, 12, 1), oracle)
                    batch, = run_backtest_batch(df, [df["signal"].to_numpy()], *args, mode, 1, 12, 1)
                    self.assertEqual(batch, oracle)

    def test_an_older_kernel_is_not_given_close_only_signals(self):
        df = self.frame()
        with patch("services.backtest_engine._CPP_CLOSE_ONLY", False), \
                patch("services.backtest_engine._core", create=True) as kernel:
            expected = _run_python(df, 100_000, 1, 5.0, TICK, 12.5, 1.0, None, None, "bar", 1, 12, 1)
            self.assertEqual(run_backtest(df, execution_mode="bar"), expected)
            self.assertEqual(run_backtest_batch(df, [df["signal"].to_numpy()], execution_mode="bar"), [expected])
        kernel.run_backtest_kernel.assert_not_called()
        kernel.run_backtest_batch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
