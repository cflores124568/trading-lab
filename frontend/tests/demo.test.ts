import test from "node:test";
import assert from "node:assert/strict";
import { entry, replay, syntheticSession } from "../src/demo/session.ts";

test("demo generates reproducible minute bars on the tick grid", () => {
  const bars = syntheticSession();
  assert.deepEqual(bars, syntheticSession());
  assert.equal(bars.length, 390);
  for (const [i, bar] of bars.entries()) {
    assert.equal(Number(bar.time) - Number(bars[0].time), i * 60);
    assert.ok(bar.low <= Math.min(bar.open, bar.close));
    assert.ok(bar.high >= Math.max(bar.open, bar.close));
    for (const n of [bar.open, bar.close, bar.low, bar.high]) assert.ok(Number.isInteger(n * 4));
  }
});

for (const long of [true, false]) {
  test(`demo ${long ? "long" : "short"} closes with correct dollar P&L and cancels brackets`, () => {
    const bars = syntheticSession();
    const actions = entry(89, long, bars[89].close, 12, 24, 0);
    const initial = replay(bars, 89, actions);
    assert.equal(initial.activeOrders.length, 2);
    assert.deepEqual(initial, replay(bars.slice(0, 90), 89, actions));
    const closed = replay(bars, 90, [...actions, {id:"2", type:"flatten", createdAt:2, barIndex:90}]);
    assert.equal(closed.position, null);
    assert.equal(closed.activeOrders.length, 0);
    const [trade] = closed.trades;
    assert.equal(closed.totalPnl, (trade.exit_price - trade.entry_price) * (long ? 2 : -2) - 1);
    const automatic = replay(bars, 389, actions);
    assert.equal(automatic.trades.length, 1);
    assert.equal(automatic.activeOrders.length, 0);
    assert.equal(replay(bars, 89, []).totalPnl, 0);
  });
}
