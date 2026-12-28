#!/usr/bin/env python3

import os
import sys
import unittest
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, os.path.dirname(__file__))

from services import backtest_engine as engine
from services.backtest_engine import _session_end_flags, run_backtest, run_backtest_batch


def _bars(
    *,
    high: float,
    low: float,
    close: float,
    signal: int = 1,
) -> pd.DataFrame:
    index = pd.to_datetime(
        [
            "2024-01-02T09:30:00",
            "2024-01-02T09:31:00",
            "2024-01-02T09:32:00",
        ]
    )
    return pd.DataFrame(
        {
            "open": [100.0, 100.0, 100.0],
            "high": [100.0, high, 100.0],
            "low": [100.0, low, 100.0],
            "close": [100.0, close, 100.0],
            "signal": [signal, 0, 0],
        },
        index=index,
    )


class BacktestEngineBracketTests(unittest.TestCase):
    def test_synthetic_open_uses_only_previous_range_in_single_and_batch(self):
        kwargs = dict(execution_mode="synthetic_quotes", tick_size=.25, spread_ticks=1,
                      volatile_bar_threshold_ticks=10, volatile_bar_extra_ticks=2)
        for previous_high, current_high, expected in [(101, 101, 100.25), (101, 110, 100.25), (110, 101, 100.50)]:
            frame = _bars(high=current_high, low=100, close=100)
            frame.loc[frame.index[0], "high"] = previous_high
            for native in (True, False):
                with self.subTest(native=native, previous=previous_high, current=current_high), patch(
                    "services.backtest_engine._CPP_AVAILABLE", native and engine._CPP_AVAILABLE
                ), patch("services.backtest_engine._CPP_BATCH_AVAILABLE", native and engine._CPP_BATCH_AVAILABLE):
                    single = run_backtest(frame, **kwargs)
                    batch, = run_backtest_batch(frame, [frame.signal.to_numpy()], **kwargs)
                    self.assertEqual(single["trades"][0]["entry_price"], expected)
                    self.assertEqual(batch["trades"][0]["entry_price"], expected)
                    for result in (single, batch):
                        self.assertEqual(result["trades"][0]["entry_time"], frame.index[1].isoformat())

    def test_trade_records_carry_position_size(self):
        df = _bars(high=101.0, low=99.0, close=100.0)

        result = run_backtest(
            df,
            initial_balance=100.0,
            position_size=3.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
        )

        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["quantity"], 3.0)

    def test_stale_kernel_cannot_price_synthetic_opens(self):
        frame = _bars(high=110, low=100, close=100)
        kwargs = dict(execution_mode="synthetic_quotes", volatile_bar_threshold_ticks=10, volatile_bar_extra_ticks=2)
        with patch.object(engine, "_CPP_CAUSAL_QUOTES", False), patch.object(
            engine, "_core", create=True
        ) as kernel:
            single = run_backtest(frame, **kwargs)
            batch, = run_backtest_batch(frame, [frame.signal.to_numpy()], **kwargs)
        self.assertEqual(single["trades"][0]["entry_price"], 100.25)
        self.assertEqual(single, batch)
        kernel.run_backtest_kernel.assert_not_called()
        kernel.run_backtest_batch.assert_not_called()

    def test_stop_loss_wins_when_one_bar_hits_both_levels(self):
        df = _bars(high=105.0, low=95.0, close=102.0)

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            stop_loss_ticks=4.0,
            take_profit_ticks=4.0,
        )

        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["exit_price"], 96.0)
        self.assertEqual(result["trades"][0]["pnl"], -4.0)
        self.assertEqual(result["equity_curve"], [100.0, 96.0, 96.0])

    def test_take_profit_can_close_inside_entry_bar(self):
        df = _bars(high=104.0, low=99.0, close=103.0)

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            take_profit_ticks=4.0,
        )

        self.assertEqual(len(result["trades"]), 1)
        self.assertEqual(result["trades"][0]["exit_price"], 104.0)
        self.assertEqual(result["trades"][0]["pnl"], 4.0)
        self.assertEqual(result["equity_curve"], [100.0, 104.0, 104.0])

    def test_bracketed_runs_use_cpp_path(self):
        df = _bars(high=104.0, low=99.0, close=103.0)
        sentinel = {"trades": [], "equity_curve": []}

        with patch("services.backtest_engine._CPP_AVAILABLE", True), patch(
            "services.backtest_engine._run_cpp",
            return_value=sentinel,
        ) as run_cpp:
            result = run_backtest(
                df,
                initial_balance=100.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=1.0,
                slippage_ticks=0.0,
                take_profit_ticks=4.0,
            )

        run_cpp.assert_called_once()
        self.assertIs(result, sentinel)

    def test_synthetic_quote_mode_changes_fills_vs_bar_mode(self):
        df = _bars(high=104.0, low=99.0, close=100.0)

        bar_mode = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            execution_mode="bar",
        )
        quote_mode = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            execution_mode="synthetic_quotes",
            spread_ticks=2,
        )

        self.assertEqual(bar_mode["trades"][0]["entry_price"], 100.0)
        self.assertEqual(bar_mode["trades"][0]["exit_price"], 100.0)
        self.assertEqual(bar_mode["trades"][0]["pnl"], 0.0)
        self.assertEqual(quote_mode["trades"][0]["entry_price"], 101.0)
        self.assertEqual(quote_mode["trades"][0]["exit_price"], 99.0)
        self.assertEqual(quote_mode["trades"][0]["pnl"], -2.0)

    def test_synthetic_quote_runs_use_cpp_path(self):
        df = _bars(high=104.0, low=99.0, close=100.0)
        sentinel = {"trades": [], "equity_curve": []}

        with patch("services.backtest_engine._CPP_AVAILABLE", True), patch(
            "services.backtest_engine._run_cpp",
            return_value=sentinel,
        ) as run_cpp:
            result = run_backtest(
                df,
                initial_balance=100.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=1.0,
                slippage_ticks=0.0,
                execution_mode="synthetic_quotes",
                spread_ticks=2,
            )

        run_cpp.assert_called_once()
        self.assertIs(result, sentinel)

    def test_missing_high_low_falls_back_to_python_for_quote_mode(self):
        df = _bars(high=104.0, low=99.0, close=100.0).drop(columns=["high", "low"])

        with patch("services.backtest_engine._CPP_AVAILABLE", True), patch(
            "services.backtest_engine._run_cpp",
            side_effect=AssertionError("C++ path needs high/low for quote mode"),
        ):
            result = run_backtest(
                df,
                initial_balance=100.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=1.0,
                slippage_ticks=0.0,
                execution_mode="synthetic_quotes",
                spread_ticks=2,
            )

        self.assertEqual(result["trades"][0]["entry_price"], 101.0)

    def test_missing_high_low_rejects_tick_brackets(self):
        df = _bars(high=104.0, low=99.0, close=100.0).drop(columns=["high", "low"])

        with self.assertRaises(KeyError):
            run_backtest(
                df,
                initial_balance=100.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=1.0,
                slippage_ticks=0.0,
                stop_loss_ticks=4.0,
            )


class BacktestSizingTests(unittest.TestCase):
    def test_fractional_position_size_is_rejected(self):
        with self.assertRaises(ValueError):
            run_backtest(
                _bars(high=101.0, low=99.0, close=100.0),
                position_size=1.5,
                commission=0.0,
                tick_size=1.0,
                tick_value=10.0,
                slippage_ticks=0.0,
            )

    def test_risk_sizing_rounds_down_to_whole_contracts(self):
        result = run_backtest(
            _bars(high=101.0, low=99.0, close=100.0),
            initial_balance=1_000.0,
            sizing_mode="risk_percent",
            risk_per_trade_pct=10.0,
            stop_loss_ticks=4.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=10.0,
            slippage_ticks=0.0,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["quantity"], 2)
        self.assertEqual(trade["initial_risk"], 80.0)
        self.assertEqual(trade["risk_budget"], 100.0)
        self.assertFalse(trade["risk_exceeded"])
        self.assertEqual(trade["r_multiple"], 0.0)

    def test_risk_sizing_floors_at_one_and_flags_budget(self):
        result = run_backtest(
            _bars(high=101.0, low=99.0, close=100.0),
            initial_balance=1_000.0,
            sizing_mode="risk_percent",
            risk_per_trade_pct=1.0,
            stop_loss_ticks=4.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=10.0,
            slippage_ticks=0.0,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["quantity"], 1)
        self.assertEqual(trade["initial_risk"], 40.0)
        self.assertEqual(trade["risk_budget"], 10.0)
        self.assertTrue(trade["risk_exceeded"])

    def test_risk_sizing_honors_max_contracts(self):
        result = run_backtest(
            _bars(high=101.0, low=99.0, close=100.0),
            initial_balance=10_000.0,
            sizing_mode="risk_percent",
            risk_per_trade_pct=100.0,
            max_position_size=3,
            stop_loss_ticks=4.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=10.0,
            slippage_ticks=0.0,
        )

        self.assertEqual(result["trades"][0]["quantity"], 3)

    def test_risk_sizing_requires_a_stop(self):
        with self.assertRaises(ValueError):
            run_backtest(
                _bars(high=101.0, low=99.0, close=100.0),
                sizing_mode="risk_percent",
                risk_per_trade_pct=1.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=10.0,
                slippage_ticks=0.0,
            )

    def test_fixed_sizing_reports_initial_risk_and_r_multiple(self):
        df = _bars(high=103.0, low=99.0, close=102.0)
        df.loc[df.index[-1], "close"] = 102.0
        result = run_backtest(
            df,
            initial_balance=1_000.0,
            position_size=2,
            stop_loss_ticks=4.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=10.0,
            slippage_ticks=0.0,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["quantity"], 2)
        self.assertEqual(trade["initial_risk"], 80.0)
        self.assertEqual(trade["pnl"], 40.0)
        self.assertEqual(trade["r_multiple"], 0.5)

    def test_commission_is_charged_per_contract(self):
        result = run_backtest(
            _bars(high=101.0, low=99.0, close=100.0),
            initial_balance=1_000.0,
            position_size=2,
            commission=5.0,
            tick_size=1.0,
            tick_value=10.0,
            slippage_ticks=0.0,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["commission"], 10.0)
        self.assertEqual(trade["pnl"], -10.0)


class BacktestEngineDynamicExitTests(unittest.TestCase):
    def _frame(self, rows, index):
        return pd.DataFrame(rows, index=pd.to_datetime(index))

    def test_atr_stop_sizes_from_prior_bar_atr(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1, "atr_14": 2.0},
                {"open": 100.0, "high": 103.0, "low": 97.0, "close": 100.0, "signal": 0, "atr_14": 2.0},
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 0, "atr_14": 2.0},
            ],
            ["2024-01-02T09:30:00", "2024-01-02T09:31:00", "2024-01-02T09:32:00"],
        )

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            stop_loss_atr=1.0,
            atr_period=14,
        )

        self.assertEqual(result["trades"][0]["exit_price"], 98.0)
        self.assertEqual(result["trades"][0]["exit_reason"], "stop_loss")

    def test_atr_target_sizes_from_prior_bar_atr(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1, "atr_14": 2.0},
                {"open": 100.0, "high": 105.0, "low": 99.0, "close": 100.0, "signal": 0, "atr_14": 2.0},
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 0, "atr_14": 2.0},
            ],
            ["2024-01-02T09:30:00", "2024-01-02T09:31:00", "2024-01-02T09:32:00"],
        )

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            take_profit_atr=2.0,
            atr_period=14,
        )

        self.assertEqual(result["trades"][0]["exit_price"], 104.0)
        self.assertEqual(result["trades"][0]["exit_reason"], "take_profit")

    def test_trailing_stop_moves_from_completed_bar_extreme(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1},
                {"open": 100.0, "high": 106.0, "low": 99.0, "close": 105.0, "signal": 0},
                {"open": 105.0, "high": 107.0, "low": 100.0, "close": 101.0, "signal": 0},
                {"open": 101.0, "high": 102.0, "low": 90.0, "close": 95.0, "signal": 0},
                {"open": 95.0, "high": 95.0, "low": 95.0, "close": 95.0, "signal": 0},
            ],
            pd.date_range("2024-01-02T09:30:00", periods=5, freq="1min"),
        )

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            stop_loss_ticks=4.0,
            trailing_stop_ticks=2.0,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["exit_price"], 104.0)
        self.assertEqual(trade["pnl"], 4.0)
        self.assertEqual(trade["exit_reason"], "trailing_stop")

    def test_breakeven_moves_stop_to_entry_after_one_r(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1},
                {"open": 100.0, "high": 105.0, "low": 99.0, "close": 103.0, "signal": 0},
                {"open": 103.0, "high": 104.0, "low": 99.0, "close": 100.0, "signal": 0},
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 0},
            ],
            pd.date_range("2024-01-02T09:30:00", periods=4, freq="1min"),
        )

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            stop_loss_ticks=4.0,
            breakeven_at_r=1.0,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["exit_price"], 100.0)
        self.assertEqual(trade["pnl"], 0.0)
        self.assertEqual(trade["exit_reason"], "breakeven_stop")

    def test_time_stop_exits_on_nth_bar_close(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1},
                {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "signal": 0},
                {"open": 100.0, "high": 106.0, "low": 100.0, "close": 105.0, "signal": 0},
                {"open": 105.0, "high": 106.0, "low": 104.0, "close": 105.0, "signal": 0},
            ],
            pd.date_range("2024-01-02T09:30:00", periods=4, freq="1min"),
        )

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            time_stop_bars=2,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["exit_time"], "2024-01-02T09:32:00")
        self.assertEqual(trade["exit_price"], 105.0)
        self.assertEqual(trade["pnl"], 5.0)
        self.assertEqual(trade["exit_reason"], "time_stop")

    def test_session_close_flattens_before_overnight_gap(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1},
                {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "signal": 0},
                {"open": 100.0, "high": 106.0, "low": 100.0, "close": 105.0, "signal": 0},
                {"open": 105.0, "high": 106.0, "low": 104.0, "close": 105.0, "signal": 0},
                {"open": 105.0, "high": 105.0, "low": 105.0, "close": 105.0, "signal": 0},
                {"open": 105.0, "high": 105.0, "low": 105.0, "close": 105.0, "signal": 0},
            ],
            [
                "2024-01-02T21:56:00",
                "2024-01-02T21:57:00",
                "2024-01-02T21:58:00",
                "2024-01-02T21:59:00",
                "2024-01-03T09:30:00",
                "2024-01-03T09:31:00",
            ],
        )

        result = run_backtest(
            df,
            initial_balance=100.0,
            commission=0.0,
            tick_size=1.0,
            tick_value=1.0,
            slippage_ticks=0.0,
            exit_at_session_end=True,
        )

        trade = result["trades"][0]
        self.assertEqual(trade["exit_time"], "2024-01-02T21:59:00")
        self.assertEqual(trade["exit_price"], 105.0)
        self.assertEqual(trade["exit_reason"], "session_close")

    def test_atr_exits_require_atr_column(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1},
                {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "signal": 0},
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 0},
            ],
            pd.date_range("2024-01-02T21:56:00", periods=3, freq="1min"),
        )

        with self.assertRaises(KeyError):
            run_backtest(
                df,
                initial_balance=100.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=1.0,
                stop_loss_atr=1.0,
            )

    def test_session_flags_follow_the_regular_new_york_close(self):
        index = pd.DatetimeIndex(
            [
                "2024-01-02T16:58:00",
                "2024-01-02T16:59:00",
                "2024-01-02T18:00:00",
                "2024-01-02T18:01:00",
                "2024-01-03T16:59:00",
            ],
            tz="America/New_York",
        )

        self.assertEqual(_session_end_flags(index).tolist(), [0, 1, 0, 0, 1])

    def test_session_close_rejects_daily_bars(self):
        df = self._frame(
            [
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 1},
                {"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "signal": 0},
                {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "signal": 0},
            ],
            ["2024-01-02", "2024-01-03", "2024-01-04"],
        )

        with self.assertRaises(ValueError):
            run_backtest(
                df,
                initial_balance=100.0,
                commission=0.0,
                tick_size=1.0,
                tick_value=1.0,
                exit_at_session_end=True,
            )


class SoftPauseTests(unittest.TestCase):
    def test_pause_closes_position_skips_rest_of_session_and_resumes(self):
        index = pd.to_datetime(["2026-01-05T19:00:00Z", "2026-01-05T19:01:00Z", "2026-01-05T19:02:00Z", "2026-01-05T19:03:00Z", "2026-01-06T00:00:00Z", "2026-01-06T00:01:00Z"])
        frame = pd.DataFrame({"open": [100, 100, 100, 90, 90, 90], "close": [100, 100, 90, 90, 90, 90], "signal": [1] * 6}, index=index)
        args = dict(initial_balance=1000, commission=0, tick_size=1, tick_value=1, slippage_ticks=0, daily_loss_soft_limit=5)
        result = run_backtest(frame, **args)
        self.assertEqual(len(result["trades"]), 2)
        self.assertEqual(result["trades"][0]["exit_reason"], "daily_soft_pause")
        self.assertEqual(result["trades"][0]["exit_time"], index[2].isoformat())
        self.assertEqual(result["trades"][1]["entry_time"], index[4].isoformat())
        batch = run_backtest_batch(frame, [frame["signal"].to_numpy()], **args)
        self.assertEqual(batch[0], result)


if __name__ == "__main__":
    unittest.main()
