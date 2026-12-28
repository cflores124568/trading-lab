from datetime import datetime, timezone
from unittest.mock import patch

import unittest

import pandas as pd

from schemas import ResearchCampaignQueueRequest
from services import backtest_engine, data_loader, db, paper_risk_service, paper_runner_service
from services import research_search_worker as worker
from services.backtest_service import _trade_happened_by
from services.execution_model import normalize_symbol_root
from services.indicators import add_all_indicators


class SessionInputs(unittest.TestCase):
    def test_offset_cutoff(self):
        assert not _trade_happened_by("2024-01-10T15:00Z", "2024-01-10T10:05-05:00")
        assert _trade_happened_by("2024-01-10T15:00Z", "2024-01-10T16:00+01:00")

    def test_offset_hours(self):
        hours = dict(session_start_utc="14:30", session_end_utc="16:00")
        for value in ("2024-01-10T15:00Z", "2024-01-10T10:00-05:00"):
            assert paper_risk_service._session_hours_check(value, hours).passed

    def test_first_bar(self):
        bars = [dict(time="2024-01-10T14:30Z", open=100, high=101, low=99, close=100, volume=10)]
        for strategy in ("orb", "vwap_mean_reversion"):
            assert paper_runner_service._compute_strategy_signal(dict(strategy_type=strategy, interval="5min"), bars) == 0

    def test_partial_session(self):
        flags = backtest_engine._session_end_flags
        assert not flags(pd.date_range("2024-01-10T14:30Z", periods=3, freq="min")).any()
        with self.assertRaisesRegex(ValueError, "intraday"):
            flags(pd.date_range("2024-01-10T14:30Z", periods=3, freq="D").as_unit("us"))
        for month in ("01", "07"):
            bars = pd.DatetimeIndex([f"2024-{month}-10 16:45", f"2024-{month}-10 16:55"], tz="America/New_York")
            assert flags(bars, "5min").tolist() == [0, 1]

    def test_contract_roots(self):
        assert normalize_symbol_root("MNQZ26") == "MNQ"
        assert normalize_symbol_root("M2KH27") == "M2K"

    def test_effective_search(self):
        now = datetime.now(timezone.utc)
        campaign = dict(symbol="MNQZ26", interval="5min", partitions=[
            dict(partition_name="development", start_time=now, end_time=now)])
        plan = dict(strategy_type="orb", strategy_params={}, execution_config={"stop_loss_ticks": 8})
        with patch.object(worker, "load_from_db", return_value={"dataset_id": "test"}), \
             patch.object(worker, "get_dataset", return_value={}), \
             patch.object(worker, "build_backtest_result", return_value=dict(metrics={}, prop_firm_eval={}, run_config={})) as build:
            worker.execute_search_plan(campaign, plan)
            request = build.call_args.args[1]
            self.assertEqual((request.stop_loss_ticks, request.tick_size, request.tick_value), (8, .25, .5))
            plan["execution_config"]["tick_value"] = 20
            with self.assertRaisesRegex(ValueError, "tick_value must match"):
                worker.execute_search_plan(campaign, plan)
            build.assert_called_once()

    def test_unsupported_setting(self):
        with self.assertRaisesRegex(ValueError, "bad_stop"):
            ResearchCampaignQueueRequest(strategy_type="orb", execution_config={"bad_stop": 8},
                                         trial_budget=1, wall_clock_budget_seconds=60)

    def test_date_bound_and_native_resolution(self):
        end = "2024-01-10"
        assert pd.Timestamp(db.candle_range("5min", end=end)[2][-1]) == pd.Timestamp(end + "T23:59:59.999999Z")
        index = pd.date_range(end, periods=25, freq="h", tz="UTC", name="ts")
        df = pd.DataFrame({key: range(25) for key in ("open", "high", "low", "close", "volume")}, index=index)
        with patch.object(data_loader, "get_dataset", return_value={"df": df, "info": {"interval": "1h"}}):
            self.assertEqual(len(data_loader.get_candles("test", end_date=end)), 24)
            self.assertEqual(len(data_loader.get_candles("test", end_date=end + "T00:00:00Z")), 1)
            with self.assertRaises(ValueError):
                data_loader.get_candles("test", "1min")

    def test_product_specific_early_close(self):
        bars = pd.DatetimeIndex(["2024-11-28 12:55", "2024-11-28 14:25", "2024-11-28 16:55"],
                                tz="America/New_York")
        for unit in ("us", "ns"):
            flags = backtest_engine._session_end_flags
            self.assertEqual(flags(bars.as_unit(unit), "5min", "MNQZ24").tolist(), [1, 0, 0])
            self.assertEqual(flags(bars.as_unit(unit), "5min", "GC").tolist(), [0, 1, 0])

    def test_vwap_anchors(self):
        times = pd.DatetimeIndex(["2024-01-09 22:59", "2024-01-09 23:00", "2024-01-10 00:00",
                                  "2024-01-10 14:30", "2024-01-10 14:35"], tz="UTC")
        frame = pd.DataFrame({k: [100., 110., 120., 130., 140.] for k in ("open", "high", "low", "close")},
                             index=times)
        frame["volume"] = 1
        frame.attrs["bar_interval"] = "5min"
        generic = add_all_indicators(frame.copy(), {}, strategy_type="ema_crossover")
        self.assertEqual(generic.vwap.tolist(), [100, 105, 120, 125, 130])
        session = add_all_indicators(frame.copy(), {}, strategy_type="vwap_mean_reversion")
        self.assertTrue(session.vwap.iloc[:3].isna().all())
        self.assertEqual(session.vwap.iloc[3:].tolist(), [130, 135])
