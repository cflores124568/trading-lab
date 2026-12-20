import type { Candle, PropFirmRules } from "../services/api";
import { simulateReplaySession, type ReplayAction } from "../services/replaySimulator.ts";

// Repeatable fictional prices in quarter-point ticks. No market data files.
export function syntheticSession(): Candle[] {
  let seed = 42;
  function random() {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 2 ** 32;
  }
  let price = 83200;
  return Array.from({ length: 390 }, (_, i) => {
    const open = price;
    const volatility = 16 + 25 * Math.exp(-i / 72) + 9 * Math.cos(i / 28);
    price += Math.round((random() + random() - 1) * volatility + 4 * Math.cos(i / 12));
    return {
      time: (Date.UTC(2025, 0, 6, 14, 30 + i) / 1000) as Candle["time"],
      open: open / 4, close: price / 4,
      high: (Math.max(open, price) + Math.ceil(random() * volatility / 3)) / 4,
      low: (Math.min(open, price) - Math.ceil(random() * volatility / 3)) / 4,
      volume: Math.round(volatility * (25 + random() * 85)),
    };
  });
}

export const rules: PropFirmRules = {
  name: "Practice", account_size: 50000, daily_loss_limit: 0.01,
  max_drawdown: 0.02, drawdown_type: "intraday", profit_target: 0.01,
  consistency_rule: false, consistency_threshold: 0.3, min_trading_days: null,
};

export function replay(candles: Candle[], currentIndex: number, actions: ReplayAction[]) {
  return simulateReplaySession({
    candles, currentIndex, actions, initialBalance: rules.account_size,
    propFirmRules: rules, symbol: "MNQ", interval: "1min",
    tickSize: 0.25, tickValue: 2, spreadTicks: 1, commission: 1,
  });
}

export function entry(index: number, long: boolean, price: number, stop: number, target: number, id: number): ReplayAction[] {
  const sign = long ? 1 : -1;
  return [
    { id: String(id), createdAt: id, barIndex: index, type: long ? "lift_ask" : "hit_bid" },
    { id: String(id + 1), createdAt: id + 1, barIndex: index, type: "attach_bracket",
      stopPrice: price - sign * stop, targetPrice: price + sign * target },
  ];
}
