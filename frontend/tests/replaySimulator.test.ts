import test from "node:test";
import assert from "node:assert/strict";

import {
  clampReplayIndex,
  findJumpTarget,
  getCandleTime,
  getReplayIndexFromProgress,
  getReplayProgress,
  getTradeEntryIndices,
  sanitizeReplayMetrics,
  simulateReplaySession,
  type ReplayAction,
} from "../src/services/replaySimulator.ts";
import { formatCandleTime } from "../src/services/tradeFormatting.ts";
import type { Candle, PropFirmRules, Trade } from "../src/services/api.ts";
import { buildReplayExecutionAnalytics } from "../src/services/executionAnalytics.ts";
import { getMffuDrawdown } from "../src/services/mffuDrawdown.ts";
import { mffuContractLimit } from "../src/services/mffuContracts.ts";
import { contractPricing } from "../src/services/contractPricing.ts";
import { assessMffuEvidence, evaluationStatus } from "../src/services/mffuEvidence.ts";

function makeCandles(count: number): Candle[] {
  return Array.from({ length: count }, (_, index) => ({
    time: (1_700_000_000 + index * 60) as Candle["time"],
    open: 100 + index,
    high: 101 + index,
    low: 99 + index,
    close: 100 + index,
    volume: 1_000 + index,
  }));
}

function makeDailyCandles(count: number): Candle[] {
  const start = 1_704_067_200;
  return Array.from({ length: count }, (_, index) => ({
    time: (start + index * 86_400) as Candle["time"],
    open: 100 + index,
    high: 101 + index,
    low: 99 + index,
    close: 100 + index,
    volume: 1_000 + index,
  }));
}

const rules: PropFirmRules = {
  name: "Replay Test",
  account_size: 100_000,
  daily_loss_limit: 0.05,
  max_drawdown: 0.1,
  profit_target: 0.1,
  consistency_rule: false,
  consistency_threshold: 0.3,
  drawdown_type: "intraday",
  min_trading_days: null,
};

test("MFFU floor trails observed session closes and caps at starting balance plus $100", () => {
  const times = ["2026-01-05T19:00:00Z", "2026-01-05T20:00:00Z", "2026-01-06T00:00:00Z"].map((time) => Date.parse(time) / 1000);
  const breached = getMffuDrawdown([50_000, 51_000, 48_900], times, 50_000, .04);
  assert.equal(breached.floor, 49_000);
  assert.equal(breached.breachIndex, 2);
  const capped = getMffuDrawdown([50_000, 53_000, 50_200], times, 50_000, .04);
  assert.equal(capped.floor, 50_100);
  assert.equal(capped.breached, false);
  assert.equal(getMffuDrawdown([50_000, 54_000], [], 50_000, .04).incomplete, true);
  assert.equal(getMffuDrawdown([10_000, 11_000, 9_600], times, 10_000, .05, true).floor, 9_500);
});

test("Builder soft pause blocks later entries until the next futures session", () => {
  const times = ["2026-01-05T19:00:00Z", "2026-01-05T19:01:00Z", "2026-01-05T19:02:00Z", "2026-01-06T00:00:00Z", "2026-01-06T00:01:00Z"];
  const candles = times.map((time, i) => ({time: (Date.parse(time) / 1000) as Candle["time"], open: i ? 90 : 100, high: i ? 90 : 100, low: i ? 90 : 100, close: i ? 90 : 100, volume: 1}));
  const builder: PropFirmRules = {...rules, account_size: 1000, daily_loss_limit: .005, daily_loss_mode: "soft_pause", max_drawdown: .5, evaluation_model: "mffu_eod"};
  const actions: ReplayAction[] = [
    {id: "a", barIndex: 0, type: "buy", createdAt: 0},
    {id: "b", barIndex: 2, type: "buy", createdAt: 1},
    {id: "c", barIndex: 3, type: "buy", createdAt: 2},
  ];
  const result = simulateReplaySession({candles, currentIndex: 4, actions, initialBalance: 1000, commission: 0, tickValue: 1, tickSize: 1, propFirmRules: builder});
  assert.equal(result.propEvaluation.daily_loss_breached, false);
  assert.ok(result.executionEvents.some((event) => event.bar_index === 2 && event.type === "ignored" && event.reason?.includes("paused")));
  assert.equal(result.position?.entry_bar_index, 3);
});

test("MFFU Studio contract restrictions reject minis and cap micros", () => {
  const studio: PropFirmRules = {...rules, max_mini_contracts: 0, max_micro_contracts: 5};
  assert.equal(mffuContractLimit("MES.c.0", studio), 5);
  assert.throws(() => mffuContractLimit("ES.c.0", studio));
  assert.throws(() => mffuContractLimit("unknown", studio));
  assert.throws(() => simulateReplaySession({candles: makeCandles(3), currentIndex: 2, actions: [], initialBalance: 100_000, positionSize: 6, symbol: "MNQ.c.0", propFirmRules: studio}));
});

test("MFFU replay is inconclusive when an intrabar loss could precede recovery", () => {
  const times = ["2026-01-05T20:58:00Z", "2026-01-05T20:59:00Z"];
  const candles = times.map((time, i) => ({time: (Date.parse(time) / 1000) as Candle["time"], open: 5000, high: i ? 8000 : 5000, low: i ? 2500 : 5000, close: i ? 8000 : 5000, volume: 1}));
  const mffu: PropFirmRules = {...rules, account_size: 50_000, daily_loss_limit: null, max_drawdown: .04, profit_target: .05, consistency_rule: false, min_trading_days: null, evaluation_model: "mffu_eod"};
  const actions: ReplayAction[] = [{id: "a", barIndex: 0, type: "buy", createdAt: 0}, {id: "b", barIndex: 1, type: "exit", createdAt: 1}];
  const result = simulateReplaySession({candles, currentIndex: 1, actions, initialBalance: 50_000, commission: 0, tickValue: 1, tickSize: 1, interval: "1min", propFirmRules: mffu});
  assert.equal(result.propEvaluation.drawdown_breached, false);
  assert.equal(result.propEvaluation.passed, false);
  assert.equal(evaluationStatus(result.propEvaluation), "Inconclusive");
  assert.equal((result.propEvaluation.details.mffu_evidence as {first_intrabar_rule: string}).first_intrabar_rule, "maximum_loss");
});

test("MFFU evidence flags the 2025 mourning day for equity indices, not gold", () => {
  const candle = {...makeCandles(1)[0], time: (Date.parse("2025-01-09T14:00:00Z") / 1000) as Candle["time"]};
  const policy: PropFirmRules = {...rules, evaluation_model: "mffu_eod"};
  for (const symbol of ["ES", "MES.c.0", "NQH25", "MNQ"]) {
    assert.ok(assessMffuEvidence([candle], [], [100_000], 100_000, policy, "1min", 1, symbol).reasons.includes("cme_equity_early_close_2025_01_09"));
  }
  for (const symbol of ["GC", "MGC"]) {
    assert.ok(!assessMffuEvidence([candle], [], [100_000], 100_000, policy, "1min", 1, symbol).reasons.includes("cme_equity_early_close_2025_01_09"));
  }
});

test("MFFU holiday evidence uses the shared list for every supported ticker", () => {
  const candle = {...makeCandles(1)[0], time: (Date.parse("2024-11-28T15:00:00Z") / 1000) as Candle["time"]};
  const policy: PropFirmRules = {...rules, evaluation_model: "mffu_eod"};
  const trade = {trade_id: 1, entry_time: "2024-11-28T15:00:00Z", exit_time: "2024-11-28T15:00:00Z", side: "buy" as const, quantity: 1, entry_price: candle.close, exit_price: candle.close, pnl: 0, status: "closed" as const, commission: 0};
  for (const symbol of ["ES", "MES", "NQ", "MNQ", "GC", "MGC"]) {
    assert.ok(assessMffuEvidence([candle], [trade], [100_000], 100_000, policy, "1min", 1, symbol).reasons.includes("holiday_trading_requires_rule_review"));
  }
  const outside = {...candle, time: (Date.parse("2026-01-05T15:00:00Z") / 1000) as Candle["time"]};
  const later = {...trade, entry_time: "2026-01-05T15:00:00Z", exit_time: "2026-01-05T15:00:00Z"};
  assert.ok(assessMffuEvidence([outside], [later], [100_000], 100_000, policy, "1min", 1, "ES").reasons.includes("holiday_calendar_outside_coverage"));
});

test("MFFU session evidence checks the 4:10 Eastern close and missing bars", () => {
  const times = ["2026-01-05T21:09:00Z", "2026-01-05T23:00:00Z"];
  const candles = times.map((time) => ({time: (Date.parse(time) / 1000) as Candle["time"], open: 5000, high: 5000, low: 5000, close: 5000, volume: 1}));
  const mffu: PropFirmRules = {...rules, account_size: 50_000, max_drawdown: .04, evaluation_model: "mffu_eod"};
  assert.equal(assessMffuEvidence(candles, [], [50_000, 50_000], 50_000, mffu, "1min", 1).incomplete, false);
  assert.ok(assessMffuEvidence(candles, [], [50_000, 50_000], 50_000, mffu, "15min", 1).reasons.includes("missing_or_unaligned_session_close"));
  const summer = ["2026-03-09T20:09:00Z", "2026-03-09T22:00:00Z"].map((time) => ({time: (Date.parse(time) / 1000) as Candle["time"], open: 5000, high: 5000, low: 5000, close: 5000, volume: 1}));
  const daylight = assessMffuEvidence(summer, [], [50_000, 50_000], 50_000, mffu, "1min", 1);
  assert.equal(daylight.incomplete, false);
  assert.equal(daylight.partial_first_session, true);
  assert.equal(daylight.partial_final_session, true);
});

test("MFFU replay counts sessions across the 6 p.m. Eastern rollover", () => {
  const times = ["2026-01-05T20:30:00Z", "2026-01-05T20:31:00Z", "2026-01-05T23:00:00Z", "2026-01-05T23:01:00Z"];
  const candles = times.map((time, i) => ({time: (Date.parse(time) / 1000) as Candle["time"], open: 100 + i, high: 100 + i, low: 100 + i, close: 100 + i, volume: 1}));
  const mffu: PropFirmRules = {...rules, account_size: 50_000, daily_loss_limit: null, max_drawdown: .04, consistency_rule: false, min_trading_days: 2, evaluation_model: "mffu_eod"};
  const actions: ReplayAction[] = [{id: "a", barIndex: 0, type: "buy", createdAt: 0}, {id: "b", barIndex: 1, type: "exit", createdAt: 1}, {id: "c", barIndex: 2, type: "buy", createdAt: 2}];
  const result = simulateReplaySession({candles, currentIndex: 3, actions, initialBalance: 50_000, commission: 0, tickValue: 1, tickSize: 1, interval: "1min", propFirmRules: mffu});
  assert.equal(result.propEvaluation.details.trading_days_completed, 2);
});

test("replay helpers clamp indices and progress consistently", () => {
  assert.equal(clampReplayIndex(-10, 12), 0);
  assert.equal(clampReplayIndex(30, 12), 11);
  assert.equal(getReplayProgress(5, 11), 0.5);
  assert.equal(getReplayIndexFromProgress(0.5, 11), 5);
});

test("trade jump targets resolve nearest next and previous indices", () => {
  const targets = [4, 10, 22];
  assert.equal(findJumpTarget(4, targets, "next"), 10);
  assert.equal(findJumpTarget(18, targets, "prev"), 10);
  assert.equal(findJumpTarget(30, targets, "next"), null);
});

test("backend trade times land on their candle in any browser timezone", () => {
  const original = process.env.TZ;
  const candles = [0, 60, 120].map((offset) => ({
    time: Date.UTC(2023, 0, 3, 14, 30) / 1000 + offset, open: 1, high: 1, low: 1, close: 1, volume: 1,
  })) as Candle[];
  const trades = [{ entry_time: "2023-01-03T14:31:00+00:00" }] as Trade[];
  try {
    for (const zone of ["UTC", "America/Los_Angeles", "Asia/Tokyo"]) {
      process.env.TZ = zone;
      assert.deepEqual(getTradeEntryIndices(candles, trades), [1]);
      assert.equal(Date.parse(getCandleTime(candles[1])), Date.parse(trades[0].entry_time));
    }
  } finally {
    if (original === undefined) delete process.env.TZ;
    else process.env.TZ = original;
  }
});

test("daily candles show their trading date in any browser timezone", () => {
  const original = process.env.TZ;
  const day = Date.UTC(2023, 6, 5) / 1000;
  const expected = new Date(2023, 6, 5).toLocaleDateString();
  try {
    for (const zone of ["America/Los_Angeles", "UTC", "Asia/Tokyo"]) {
      process.env.TZ = zone;
      assert.equal(formatCandleTime([{ time: day }, { time: day + 86_400 }], day), expected);
      assert.equal(formatCandleTime([{ time: day }, { time: day + 300 }], day), new Date(day * 1000).toLocaleString());
    }
  } finally {
    if (original === undefined) delete process.env.TZ;
    else process.env.TZ = original;
  }
});

test("manual replay session closes and reverses positions correctly", () => {
  const candles = makeCandles(6);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 1, type: "buy", createdAt: 1 },
    { id: "b", barIndex: 3, type: "sell", createdAt: 2 },
    { id: "c", barIndex: 5, type: "exit", createdAt: 3 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 5,
    actions,
    initialBalance: 100_000,
    commission: 5,
    tickValue: 10,
    propFirmRules: rules,
  });

  assert.equal(session.trades.length, 2);
  assert.equal(session.trades[0].side, "buy");
  assert.equal(session.trades[0].quantity, 1);
  assert.equal(session.trades[0].entry_price, 101.25);
  assert.equal(session.trades[0].exit_price, 103);
  assert.equal(session.trades[0].pnl, 12.5);
  assert.equal(session.trades[1].side, "sell");
  assert.equal(session.trades[1].quantity, 1);
  assert.equal(session.trades[1].entry_price, 103);
  assert.equal(session.trades[1].exit_price, 105.25);
  assert.equal(session.trades[1].pnl, -27.5);
  assert.equal(session.position, null);
  assert.equal(session.balance, 99_985);
  assert.equal(session.metrics.total_trades, 2);
});

test("open positions remain mark-to-market when replay has not exited", () => {
  const candles = makeCandles(4);
  const actions: ReplayAction[] = [{ id: "a", barIndex: 1, type: "buy", createdAt: 1 }];

  const session = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    commission: 5,
    tickValue: 10,
    propFirmRules: rules,
  });

  assert.equal(session.trades.length, 0);
  assert.equal(session.position?.side, "buy");
  assert.equal(session.position?.quantity, 1);
  assert.equal(session.unrealizedPnl, 12.5);
  assert.equal(session.totalPnl, 12.5);
  assert.equal(session.equityCurve.at(-1), 100_012.5);
});

test("breach with an open position auto-flattens on the breach bar", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100, high: 100.25, low: 98.5, close: 99, volume: 1 },
    { time: 3 as Candle["time"], open: 99, high: 99.25, low: 97.75, close: 98, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "ignored-after-breach", barIndex: 2, type: "hit_bid", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: {
      ...rules,
      daily_loss_limit: 0.0001,
      max_drawdown: 0.0001,
    },
  });

  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].exit_price, 99);
  assert.equal(session.trades[0].pnl, -12.5);
  assert.equal(session.balance, 99_987.5);
  assert.equal(session.position, null);
  assert.equal(session.currentQuote?.reference, 99);
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "flatten" && event.reason === "Prop firm breach forced liquidation.",
    ),
    true,
  );
  assert.equal(session.executionEvents.some((event) => event.bar_index === 2), false);
  assert.equal(session.propEvaluation.daily_loss_breached, true);
});

test("breach with no open position just locks the replay session", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100, high: 100.25, low: 89.5, close: 90, volume: 1 },
    { time: 3 as Candle["time"], open: 90, high: 90.25, low: 89.75, close: 90, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "flatten-1", barIndex: 1, type: "flatten", createdAt: 2 },
    { id: "ignored-after-breach", barIndex: 2, type: "hit_bid", createdAt: 3 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: {
      ...rules,
      daily_loss_limit: 0.0001,
      max_drawdown: 0.0001,
    },
  });

  assert.equal(session.trades.length, 1);
  assert.equal(session.position, null);
  assert.equal(session.currentQuote?.reference, 90);
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "flatten" && event.reason === "Prop firm breach forced liquidation.",
    ),
    false,
  );
  assert.equal(session.executionEvents.some((event) => event.bar_index === 2), false);
  assert.equal(session.propEvaluation.daily_loss_breached, true);
});

test("replay session carries configured position size through fills", () => {
  const candles = makeCandles(4);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 1, type: "lift_ask", createdAt: 1 },
    { id: "b", barIndex: 3, type: "flatten", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    positionSize: 3,
    commission: 0,
    tickValue: 10,
    propFirmRules: rules,
  });

  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].quantity, 3);
  assert.equal(session.trades[0].pnl, 52.5);
  assert.equal(session.balance, 100_052.5);
  assert.equal(session.position, null);
});

test("replay session remembers the first bar where the eval really passes", () => {
  const candles = makeDailyCandles(4);
  const actions: ReplayAction[] = [
    { id: "day-1-entry", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "day-1-exit", barIndex: 1, type: "flatten", createdAt: 2 },
    { id: "day-2-entry", barIndex: 2, type: "lift_ask", createdAt: 3 },
    { id: "day-2-exit", barIndex: 3, type: "flatten", createdAt: 4 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 20,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: {
      ...rules,
      profit_target: 0.0002,
      consistency_rule: true,
      consistency_threshold: 0.5,
      min_trading_days: 2,
    },
  });

  assert.equal(session.propEvaluation.passed, true);
  assert.equal(session.propEvaluation.min_trading_days_passed, true);
  assert.equal(session.propEvaluation.consistency_passed, true);
  assert.deepEqual(session.firstPass, {
    barIndex: 3,
    time: new Date(Number(candles[3].time) * 1000).toISOString(),
    equity: 100_030,
  });
});

test("saved replay metrics stay JSON-safe after an all-win run", () => {
  const candles = makeCandles(4);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "b", barIndex: 3, type: "flatten", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.metrics.profit_factor, Number.POSITIVE_INFINITY);

  const sanitized = sanitizeReplayMetrics(session.metrics);
  assert.equal(sanitized.profit_factor, null);
  assert.equal(JSON.parse(JSON.stringify(sanitized)).profit_factor, null);
});

test("synthetic taker actions fill at ask and bid", () => {
  const candles = makeCandles(3);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "b", barIndex: 2, type: "flatten", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.trades[0].entry_price, 100.25);
  assert.equal(session.trades[0].exit_price, 102);
  assert.equal(session.trades[0].pnl, 17.5);
  assert.equal(session.currentQuote?.bid, 102);
  assert.equal(session.currentQuote?.ask, 102.25);
});

test("execution analytics summarize taker slippage and short-term markout", () => {
  const candles = makeCandles(4);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "b", barIndex: 2, type: "flatten", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  const analytics = buildReplayExecutionAnalytics({
    candles,
    trades: session.trades,
    executionEvents: session.executionEvents,
    tickSize: 0.25,
    executionConfig: {
      tickSize: 0.25,
      spreadTicks: 1,
      volatileBarThresholdTicks: 0,
      volatileBarExtraTicks: 0,
      restingFillMode: "touch",
    },
  });

  assert.equal(analytics.summary.takerEntries, 1);
  assert.equal(analytics.summary.takerExits, 1);
  assert.equal(analytics.summary.makerEntries, 0);
  assert.equal(analytics.summary.avgEntrySlippageTicks, 1);
  assert.equal(analytics.summary.avgExitSlippageTicks, 0);
  assert.equal(analytics.summary.avgOneBarMarkoutTicks, 3);
  assert.equal(analytics.summary.avgMaeTicks, 5);
  assert.equal(analytics.summary.avgMfeTicks, 11);
});

test("volatile bars can widen the synthetic spread", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 102.25, low: 99.75, close: 100.75, volume: 1 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 0,
    actions: [],
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    volatileBarThresholdTicks: 8,
    volatileBarExtraTicks: 2,
    propFirmRules: rules,
  });

  assert.equal(session.currentQuote?.base_spread_ticks, 1);
  assert.equal(session.currentQuote?.bar_range_ticks, 10);
  assert.equal(session.currentQuote?.volatility_spread_ticks, 2);
  assert.equal(session.currentQuote?.spread_ticks, 3);
  assert.equal(session.currentQuote?.is_volatile, true);
  assert.equal(session.currentQuote?.bid, 100.5);
  assert.equal(session.currentQuote?.ask, 101.25);
});

test("resting buy fills only on a later bar touch", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 100, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 101, low: 100.25, close: 100.75, volume: 1 },
    { time: 3 as Candle["time"], open: 100.75, high: 101, low: 99.75, close: 100.5, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "order-1", barIndex: 0, type: "join_bid", createdAt: 1 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position?.entry_price, 100);
  assert.equal(session.position?.entry_bar_index, 2);
  assert.equal(session.executionEvents.some((event) => event.type === "resting_filled"), true);
});

test("penetrate mode ignores an exact touch and waits for a trade-through", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 100, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.25, high: 100.75, low: 100, close: 100.5, volume: 1 },
    { time: 3 as Candle["time"], open: 100.5, high: 100.75, low: 99.75, close: 100.25, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "order-1", barIndex: 0, type: "join_bid", createdAt: 1 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    restingFillMode: "penetrate",
    propFirmRules: rules,
  });

  assert.equal(session.position?.entry_bar_index, 2);
  assert.equal(session.position?.entry_price, 100);
});

test("touch-plus-1-bar arms on first touch and fills on a later touched bar", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 100, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.25, high: 100.75, low: 100, close: 100.5, volume: 1 },
    { time: 3 as Candle["time"], open: 100.5, high: 100.75, low: 100.25, close: 100.5, volume: 1 },
    { time: 4 as Candle["time"], open: 100.5, high: 100.75, low: 99.75, close: 100.25, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "order-1", barIndex: 0, type: "join_bid", createdAt: 1 },
  ];

  const armedSession = simulateReplaySession({
    candles,
    currentIndex: 1,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    restingFillMode: "touch_plus_1_bar",
    propFirmRules: rules,
  });
  assert.equal(armedSession.position, null);
  assert.equal(armedSession.activeOrder?.first_touch_bar_index, 1);

  const filledSession = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    restingFillMode: "touch_plus_1_bar",
    propFirmRules: rules,
  });
  assert.equal(filledSession.position?.entry_bar_index, 3);
  assert.equal(filledSession.position?.entry_price, 100);
});

test("resting orders can be canceled before a later touch", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 100, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.75, high: 101, low: 100.5, close: 100.75, volume: 1 },
    { time: 3 as Candle["time"], open: 100.75, high: 101, low: 99.75, close: 100.5, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "order-1", barIndex: 0, type: "join_bid", createdAt: 1 },
    { id: "cancel-1", barIndex: 1, type: "cancel", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position, null);
  assert.equal(session.activeOrder, null);
  assert.equal(session.executionEvents.some((event) => event.type === "resting_canceled"), true);
});

test("resting orders can be replaced with a new child order", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 100, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.75, high: 101, low: 100.5, close: 100.75, volume: 1 },
    { time: 3 as Candle["time"], open: 100.75, high: 101, low: 99.5, close: 100.25, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "order-1", barIndex: 0, type: "join_bid", createdAt: 1 },
    { id: "order-2", barIndex: 1, type: "replace", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position?.entry_bar_index, 2);
  assert.equal(session.position?.entry_price, 100.75);
  assert.equal(session.activeOrder, null);
  assert.equal(
    session.executionEvents.some(
      (event) =>
        event.type === "resting_replaced" &&
        event.order_id === "order-2" &&
        event.replaced_order_id === "order-1",
    ),
    true,
  );
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_filled" && event.order_id === "order-2",
    ),
    true,
  );
});

test("resting exits close the open replay trade as maker fills", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 101.5, low: 100.25, close: 101, volume: 1 },
    { time: 3 as Candle["time"], open: 101, high: 101.5, low: 100.75, close: 101.25, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "exit-1", barIndex: 1, type: "rest_exit", createdAt: 2 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position, null);
  assert.equal(session.activeOrder, null);
  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].side, "buy");
  assert.equal(session.trades[0].entry_price, 100.25);
  assert.equal(session.trades[0].exit_price, 101.25);
  assert.equal(session.executionEvents.some((event) => event.type === "resting_filled" && event.action === "rest_exit"), true);

  const analytics = buildReplayExecutionAnalytics({
    candles,
    trades: session.trades,
    executionEvents: session.executionEvents,
    tickSize: 0.25,
    executionConfig: {
      tickSize: 0.25,
      spreadTicks: 1,
      volatileBarThresholdTicks: 0,
      volatileBarExtraTicks: 0,
      restingFillMode: "touch",
    },
  });

  assert.equal(analytics.summary.takerEntries, 1);
  assert.equal(analytics.summary.makerExits, 1);
  assert.equal(analytics.summary.takerExits, 0);
});

test("bracket targets close the replay trade and cancel the sibling stop", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 100.75, low: 100.25, close: 100.5, volume: 1 },
    { time: 3 as Candle["time"], open: 100.5, high: 102.5, low: 100.25, close: 102, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "bracket-1", barIndex: 1, type: "attach_bracket", createdAt: 2, stopPrice: 99.75, targetPrice: 102 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position, null);
  assert.equal(session.activeOrders.length, 0);
  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].exit_price, 102);
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_filled" && event.action === "bracket_target",
    ),
    true,
  );
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_canceled" && event.order_id === "bracket-1_stop",
    ),
    true,
  );
});

test("bracket stops close the replay trade when price breaks the stop", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 100.75, low: 100.25, close: 100.5, volume: 1 },
    { time: 3 as Candle["time"], open: 100.5, high: 100.75, low: 99.5, close: 99.75, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "bracket-1", barIndex: 1, type: "attach_bracket", createdAt: 2, stopPrice: 99.75, targetPrice: 102 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position, null);
  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].exit_price, 99.75);
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_filled" && event.action === "bracket_stop",
    ),
    true,
  );
});

test("moving an active bracket replaces the legs and keeps later stop fills honest", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 101.5, low: 100.25, close: 101, volume: 1 },
    { time: 3 as Candle["time"], open: 101, high: 101.25, low: 98.5, close: 99, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "bracket-1", barIndex: 0, type: "attach_bracket", createdAt: 2, stopPrice: 95, targetPrice: 103 },
    { id: "bracket-2", barIndex: 1, type: "attach_bracket", createdAt: 3, stopPrice: 99, targetPrice: 103 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position, null);
  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].exit_price, 99);
  assert.equal(
    session.executionEvents.some(
      (event) =>
        event.type === "resting_canceled" &&
        event.order_id === "bracket-1_stop" &&
        event.reason === "Bracket moved.",
    ),
    true,
  );
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_filled" && event.order_id === "bracket-2_stop",
    ),
    true,
  );
});

test("a bracket leg can be canceled without canceling its sibling", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 100.75, low: 100.25, close: 100.5, volume: 1 },
    { time: 3 as Candle["time"], open: 100.5, high: 102.5, low: 100.25, close: 102, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "bracket-1", barIndex: 0, type: "attach_bracket", createdAt: 2, stopPrice: 99.75, targetPrice: 102 },
    { id: "cancel-stop", barIndex: 1, type: "cancel", createdAt: 3, bracketRole: "stop" },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 1,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.activeOrders.length, 1);
  assert.equal(session.activeOrders[0].bracket_role, "target");
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_canceled" && event.order_id === "bracket-1_stop",
    ),
    true,
  );
});

test("same-bar bracket ambiguity chooses the stop first", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 100.5, low: 99.75, close: 100, volume: 1 },
    { time: 2 as Candle["time"], open: 100.5, high: 100.75, low: 100.25, close: 100.5, volume: 1 },
    { time: 3 as Candle["time"], open: 100.5, high: 102.5, low: 99.5, close: 101, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "buy-1", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "bracket-1", barIndex: 1, type: "attach_bracket", createdAt: 2, stopPrice: 99.75, targetPrice: 102 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 2,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.trades.length, 1);
  assert.equal(session.trades[0].exit_price, 99.75);
  assert.equal(
    session.executionEvents.some(
      (event) => event.type === "resting_filled" && event.action === "bracket_stop",
    ),
    true,
  );
});

test("same-bar resting ambiguity chooses no fill", () => {
  const candles: Candle[] = [
    { time: 1 as Candle["time"], open: 100, high: 101, low: 99, close: 100, volume: 1 },
  ];
  const actions: ReplayAction[] = [
    { id: "order-1", barIndex: 0, type: "join_bid", createdAt: 1 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 0,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 10,
    tickSize: 0.25,
    spreadTicks: 1,
    propFirmRules: rules,
  });

  assert.equal(session.position, null);
  assert.equal(session.activeOrder?.status, "pending");
});

test("replay enforces minimum trading days before passing prop eval", () => {
  const candles = makeDailyCandles(6);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 0, type: "buy", createdAt: 1 },
    { id: "b", barIndex: 1, type: "exit", createdAt: 2 },
    { id: "c", barIndex: 2, type: "buy", createdAt: 3 },
    { id: "d", barIndex: 3, type: "exit", createdAt: 4 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 3,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 400,
    propFirmRules: {
      ...rules,
      profit_target: 0.005,
      min_trading_days: 3,
    },
  });

  const details = session.propEvaluation.details as {
    trading_days_completed: number;
    daily_pnls: Record<string, number>;
  };

  assert.equal(session.trades.length, 2);
  assert.equal(session.propEvaluation.profit_target_hit, true);
  assert.equal(session.propEvaluation.min_trading_days_passed, false);
  assert.equal(session.propEvaluation.passed, false);
  assert.equal(details.trading_days_completed, 2);
  assert.deepEqual(details.daily_pnls, {
    "2024-01-02": 300,
    "2024-01-04": 300,
  });
});

test("replay passes minimum trading days after enough closed trade dates", () => {
  const candles = makeDailyCandles(6);
  const actions: ReplayAction[] = [
    { id: "a", barIndex: 0, type: "buy", createdAt: 1 },
    { id: "b", barIndex: 1, type: "exit", createdAt: 2 },
    { id: "c", barIndex: 2, type: "buy", createdAt: 3 },
    { id: "d", barIndex: 3, type: "exit", createdAt: 4 },
    { id: "e", barIndex: 4, type: "buy", createdAt: 5 },
    { id: "f", barIndex: 5, type: "exit", createdAt: 6 },
  ];

  const session = simulateReplaySession({
    candles,
    currentIndex: 5,
    actions,
    initialBalance: 100_000,
    commission: 0,
    tickValue: 400,
    propFirmRules: {
      ...rules,
      profit_target: 0.009,
      min_trading_days: 3,
    },
  });

  assert.equal(session.trades.length, 3);
  assert.equal(session.propEvaluation.min_trading_days_passed, true);
  assert.equal(session.propEvaluation.profit_target_hit, true);
  assert.equal(session.propEvaluation.passed, true);
});

const riskReplay = {
  candles: makeCandles(6),
  currentIndex: 2,
  actions: [
    { id: "entry", barIndex: 0, type: "lift_ask", createdAt: 1 },
    { id: "exit", barIndex: 2, type: "flatten", createdAt: 2 },
  ] as ReplayAction[],
  initialBalance: 100_000,
  positionSize: 1,
  sizingMode: "risk_percent" as const,
  riskPerTradePct: 1,
  stopLossTicks: 8,
  commission: 5,
  tickValue: 50, // ES dollars per point; one tick is $12.50.
  tickSize: 0.25,
  propFirmRules: rules,
};

test("risk sizing floors whole contracts and includes round-trip commission in R", () => {
  const session = simulateReplaySession(riskReplay);
  const trade = session.trades[0];
  assert.equal(trade.quantity, 9); // floor($1,000 / ($100 + $5))
  assert.equal(trade.commission, 45);
  assert.equal(trade.initial_risk, 945);
  assert.equal(trade.risk_budget, 1_000);
  assert.equal(trade.risk_exceeded, false);
  assert.equal(trade.pnl, 742.5);
  assert.equal(trade.r_multiple, 0.7857);
  assert.equal(session.metrics.avg_r_multiple, 0.7857);
  assert.equal(session.metrics.total_r, 0.7857);
  assert.equal(session.metrics.r_profit_factor, 0.7857);
  assert.equal(session.metrics.risk_budget_exceeded_trades, 0);
  assert.equal(sanitizeReplayMetrics(session.metrics).total_r, 0.7857);
});

test("ES and MES retain their own contract values without changing instruments", () => {
  const es = simulateReplaySession(riskReplay).trades[0];
  const mes = simulateReplaySession({ ...riskReplay, tickValue: 5 }).trades[0];
  assert.equal(es.quantity, 9);
  assert.equal(es.initial_risk, 945);
  assert.equal(mes.quantity, 66); // floor($1,000 / ($10 + $5))
  assert.equal(mes.initial_risk, 990);
});

test("the one-contract minimum flags open and closed positions over budget", () => {
  const config = { ...riskReplay, riskPerTradePct: 0.001 };
  const open = simulateReplaySession({ ...config, currentIndex: 0 });
  assert.equal(open.position?.quantity, 1);
  assert.equal(open.position?.initial_risk, 105);
  assert.equal(open.position?.risk_budget, 1);
  assert.equal(open.position?.risk_exceeded, true);
  const closed = simulateReplaySession(config);
  assert.equal(closed.trades[0].quantity, 1);
  assert.equal(closed.trades[0].risk_exceeded, true);
  assert.equal(closed.metrics.risk_budget_exceeded_trades, 1);
});

test("risk sizing honors an optional whole-contract cap", () => {
  const trade = simulateReplaySession({ ...riskReplay, maxPositionSize: 3 }).trades[0];
  assert.equal(trade.quantity, 3);
  assert.equal(trade.initial_risk, 315);
  assert.equal(trade.risk_exceeded, false);
});

test("fixed sizing reports R only when a usable initial stop exists", () => {
  const fixed = { ...riskReplay, sizingMode: "fixed" as const, riskPerTradePct: null, positionSize: 3 };
  const withStop = simulateReplaySession(fixed).trades[0];
  assert.equal(withStop.quantity, 3);
  assert.equal(withStop.initial_risk, 315);
  assert.equal(withStop.risk_budget, undefined);
  assert.equal(withStop.risk_exceeded, false);
  assert.equal(withStop.r_multiple, 0.7857);
  const without = simulateReplaySession({ ...fixed, stopLossTicks: null });
  assert.equal(without.trades[0].initial_risk, undefined);
  assert.equal(without.metrics.total_r, null);
  assert.equal(without.metrics.avg_r_multiple, null);
  assert.equal(without.metrics.r_profit_factor, null);
});

test("fractional contracts and invalid risk configuration are rejected", () => {
  for (const positionSize of [0, -1, 1.5, NaN, Infinity]) {
    assert.throws(() => simulateReplaySession({ ...riskReplay, positionSize }), /whole number/);
  }
  for (const maxPositionSize of [0, 1.5, Infinity]) {
    assert.throws(() => simulateReplaySession({ ...riskReplay, maxPositionSize }), /whole number/);
  }
  for (const riskPerTradePct of [0, -1, 101, NaN, Infinity]) {
    assert.throws(() => simulateReplaySession({ ...riskReplay, riskPerTradePct }), /Risk per trade/);
  }
  assert.throws(() => simulateReplaySession({ ...riskReplay, stopLossTicks: null }), /initial stop/);
  assert.throws(() => simulateReplaySession({ ...riskReplay, stopLossAtr: 2 }), /not both/);
});

test("reversals size from equity after closing the prior trade", () => {
  const session = simulateReplaySession({
    ...riskReplay,
    initialBalance: 1_000,
    riskPerTradePct: 100,
    actions: [
      { id: "long", barIndex: 0, type: "lift_ask", createdAt: 1 },
      { id: "reverse", barIndex: 2, type: "hit_bid", createdAt: 2 },
    ],
  });
  assert.equal(session.trades[0].quantity, 9);
  assert.equal(session.balance, 1_742.5);
  assert.equal(session.position?.side, "sell");
  assert.equal(session.position?.quantity, 16);
  assert.equal(session.position?.risk_budget, 1_742.5);
  assert.equal(session.activeOrders.length, 1);
  assert.equal(session.activeOrder?.side, "buy");
  assert.equal(session.activeOrder?.quantity, 16);
});

test("configured long and short stops execute at approximately minus one R", () => {
  for (const type of ["lift_ask", "hit_bid"] as const) {
    const session = simulateReplaySession({
      ...riskReplay,
      currentIndex: 1,
      candles: [
        ...makeCandles(1),
        { ...makeCandles(2)[1], high: 103, low: 98 },
      ],
      actions: [{ id: "entry", barIndex: 0, type, createdAt: 1 }],
    });
    assert.equal(session.trades.length, 1);
    assert.equal(session.trades[0].pnl, -945);
    assert.equal(session.trades[0].r_multiple, -1);
    assert.equal(session.position, null);
    assert.equal(session.activeOrders.length, 0);
    assert.equal(session.metrics.r_profit_factor, 0);
  }
});

test("moving a bracket does not rewrite initial risk or the R denominator", () => {
  const session = simulateReplaySession({
    ...riskReplay,
    candles: [makeCandles(1)[0], makeCandles(2)[1], { ...makeCandles(3)[2], low: 98 }],
    actions: [
      { id: "entry", barIndex: 0, type: "lift_ask", createdAt: 1 },
      { id: "move", barIndex: 1, type: "attach_bracket", stopPrice: 99, targetPrice: 110, createdAt: 2 },
    ],
  });
  assert.equal(session.trades[0].exit_price, 99);
  assert.equal(session.trades[0].initial_risk, 945);
  assert.equal(session.trades[0].r_multiple, -0.6429);
});

test("ATR warmup blocks early entries and ignores future candle ranges", () => {
  const candles = makeCandles(7);
  const args = {
    ...riskReplay, candles, currentIndex: 3, stopLossTicks: null, stopLossAtr: 1, atrPeriod: 2,
    actions: [
      { id: "too-early", barIndex: 1, type: "lift_ask", createdAt: 1 },
      { id: "ready", barIndex: 3, type: "lift_ask", createdAt: 2 },
    ] as ReplayAction[],
  };
  const session = simulateReplaySession(args);
  assert.equal(session.executionEvents.filter((event) => event.type === "ignored").length, 1);
  assert.equal(session.position?.entry_bar_index, 3);
  assert.equal(session.position?.quantity, 9);
  assert.equal(session.position?.initial_risk, 945);
  const futureChanged = candles.map((candle, index) => index > 3 ? { ...candle, high: 10_000, low: 1 } : candle);
  assert.deepEqual(simulateReplaySession({ ...args, candles: futureChanged }), session);
});

test("resting ATR entries keep their submitted size and stop basis until filled", () => {
  const candles = makeCandles(5);
  // The fill bar is volatile; its range must not alter the submitted stop basis.
  candles[4] = { ...candles[4], low: 102.5, high: 130 };
  const args = {
    ...riskReplay, candles, currentIndex: 4, stopLossTicks: null, stopLossAtr: 1, atrPeriod: 2,
    actions: [{ id: "maker", barIndex: 3, type: "join_bid", createdAt: 1 }] as ReplayAction[],
  };
  const pending = simulateReplaySession({ ...args, currentIndex: 3 });
  assert.equal(pending.activeOrder?.quantity, 9);
  const filled = simulateReplaySession(args);
  assert.equal(filled.position?.quantity, 9);
  assert.equal(filled.position?.initial_risk, 945);
  assert.equal(filled.activeOrder?.price, 101);
  assert.equal(filled.activeOrder?.bracket_role, "stop");
  assert.deepEqual(simulateReplaySession(JSON.parse(JSON.stringify(args))), filled);
});

test("fixed ATR entries also wait for a usable protective stop", () => {
  const session = simulateReplaySession({
    ...riskReplay, sizingMode: "fixed", riskPerTradePct: null,
    stopLossTicks: null, stopLossAtr: 1, atrPeriod: 2, currentIndex: 1,
    actions: [{ id: "warmup", barIndex: 1, type: "lift_ask", createdAt: 1 }],
  });
  assert.equal(session.position, null);
  assert.equal(session.executionEvents[0].type, "ignored");
});

test("replacing a resting risk entry recalculates size from the new ATR basis", () => {
  const candles = makeCandles(7);
  // ATR at index 3 is 6 instead of 2, so the replacement risks $305 per contract.
  candles[3] = { ...candles[3], high: 108, low: 98 };
  candles[4] = { ...candles[4], low: 103.25 };
  const session = simulateReplaySession({
    ...riskReplay, candles, currentIndex: 4,
    stopLossTicks: null, stopLossAtr: 1, atrPeriod: 2,
    actions: [
      { id: "maker", barIndex: 3, type: "join_bid", createdAt: 1 },
      { id: "new-price", barIndex: 4, type: "replace", createdAt: 2 },
    ],
  });
  // Bar 4's low is above the original bid, so only a replacement is submitted.
  assert.equal(session.position, null);
  assert.equal(session.activeOrder?.id, "new-price");
  assert.equal(session.activeOrder?.quantity, 3);
});

test("mixed replay results aggregate R gains and losses independently of dollar size", () => {
  const session = simulateReplaySession({
    ...riskReplay, currentIndex: 3,
    actions: [
      { id: "long", barIndex: 0, type: "lift_ask", createdAt: 1 },
      { id: "short", barIndex: 2, type: "hit_bid", createdAt: 2 },
    ],
  });
  assert.equal(session.trades.length, 2);
  assert.equal(session.trades[0].r_multiple, 0.7857);
  assert.equal(session.trades[1].r_multiple, -1);
  assert.equal(session.metrics.total_r, -0.2143);
  assert.equal(session.metrics.avg_r_multiple, -0.1072);
  assert.equal(session.metrics.r_profit_factor, 0.7857);
});

test("symbol and backtest tick terms produce identical dollar moves and round-trip fees", () => {
  for (const [symbol, tick_size, tick_value, gross] of [
    ["MNQ", .25, .5, 2], ["ES", .25, 12.5, 50], ["GC", .1, 10, 100], ["MGC", .1, 1, 10],
  ] as const) {
    const pricing = contractPricing(symbol, { tick_size, tick_value });
    assert.deepEqual(contractPricing(symbol + ".c.0"), pricing);
    assert.equal(pricing.dollarsPerPoint, gross);
    const run = (points: number, quantity: number, commission: number) => simulateReplaySession({
      candles: [100, 100 + tick_size + points].map((close, i) => ({
        open: close, high: close, low: close, close, time: (1704897000 + i * 60) as Candle["time"], volume: 1,
      })),
      currentIndex: 1, symbol, tickSize: pricing.tickSize, tickValue: pricing.dollarsPerPoint,
      initialBalance: 100000, positionSize: quantity, commission, spreadTicks: 1, propFirmRules: rules,
      actions: [
        { id: "enter", barIndex: 0, type: "buy", createdAt: 1 },
        { id: "close", barIndex: 1, type: "exit", createdAt: 2 },
      ],
    });
    const winner = run(1, 1, 0);
    assert.equal(winner.realizedPnl, gross, symbol);
    const flat = run(0, 2, 5);
    assert.equal(flat.trades[0].commission, 10);
    assert.equal(flat.realizedPnl, -10);
  }
  assert.equal(contractPricing("MNQ", { tick_size: .25, tick_value: .75 }).dollarsPerPoint, 3);
  assert.throws(() => contractPricing("MNQ", { tick_size: 0, tick_value: 1 }));
});
