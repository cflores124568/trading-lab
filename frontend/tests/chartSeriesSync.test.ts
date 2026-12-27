import assert from "node:assert/strict";
import test from "node:test";
import { createSeriesSynchronizer, visiblePointCount } from "../src/services/chartSeriesSync.ts";
import { visibleChartCandles } from "../src/services/chartCandles.ts";
import type { Candle } from "../src/services/api";

test("replay advances append newly revealed points without exposing future bars", () => {
  const source = Array.from({ length: 50_000 }, (_, time) => ({ time, value: time * 2 }));
  const replacements: typeof source[] = [];
  const updates: typeof source = [];
  const sync = createSeriesSynchronizer({ setData: (data: typeof source) => replacements.push(data), update: (point: typeof source[number]) => updates.push(point) });
  sync(source, 100);
  sync(source, 101);
  sync(source, 105);
  sync(source, 105);
  assert.equal(replacements.length, 1);
  assert.equal(replacements[0].length, 100);
  assert.deepEqual(updates.map((point) => point.time), [100, 101, 102, 103, 104]);
});

test("rewinds, corrected data and empty windows replace the visible prefix", () => {
  const source = [{ time: 1, value: 10 }, { time: 2, value: 20 }, { time: 3, value: 30 }];
  let shown: typeof source = [];
  const sync = createSeriesSynchronizer({ setData: (data: typeof source) => { shown = data; }, update: (point: typeof source[number]) => shown.push(point) });
  sync(source);
  sync(source, 1);
  assert.deepEqual(shown, [source[0]]);
  const corrected = [{ time: 1, value: 99 }, source[1]];
  sync(corrected);
  assert.deepEqual(shown, corrected);
  sync(corrected, 0);
  assert.deepEqual(shown, []);
  sync(corrected, 10);
  assert.deepEqual(shown, corrected);
  assert.equal(corrected.length, 2);
});

test("indicator cutoff includes the current candle and excludes future values", () => {
  const points = [{ time: 10 }, { time: 20 }, { time: 30 }];
  assert.equal(visiblePointCount([], 20), 0);
  assert.equal(visiblePointCount(points, 5), 0);
  assert.equal(visiblePointCount(points, 20), 2);
  assert.equal(visiblePointCount(points, 29), 2);
  assert.equal(visiblePointCount(points, Infinity), 3);
});

function candles(closes: number[]): Candle[] {
  return closes.map((close, i) => ({
    time: (i + 1) as Candle["time"], open: close, high: close, low: close, close, volume: 1,
  }));
}

test("chart updates append stable prefixes and replace rows when the visible median changes", () => {
  const source = candles([100, 1000, 101, 102]);
  const updates: Candle[] = [];
  const replacements: Candle[][] = [];
  const sync = createSeriesSynchronizer<Candle>({
    setData: (data) => replacements.push(data), update: (point) => updates.push(point),
  });
  for (let i = 0; i < source.length; ++i) sync(visibleChartCandles(source, i));
  assert.deepEqual(updates.map((bar) => bar.time), [2, 4]);
  assert.deepEqual(replacements.map((bars) => bars.map((bar) => bar.time)), [[1], [1, 3]]);
});

test("replay filters only the revealed prefix and keeps the original cursor after removing rows", () => {
  const bars = candles([100, 1000, 101, 102]);
  assert.deepEqual(visibleChartCandles(bars, 1), bars.slice(0, 2));
  assert.deepEqual(visibleChartCandles(bars, 2).map((bar) => bar.time), [1, 3]);
  assert.deepEqual(visibleChartCandles(bars).map((bar) => bar.time), [1, 3, 4]);
  const invalid = candles([100, 0, 101, 102]);
  assert.deepEqual(visibleChartCandles(invalid, 1), invalid.slice(0, 1));
  assert.deepEqual(visibleChartCandles(invalid, -1), []);
  assert.deepEqual(visibleChartCandles([], 0), []);
});

test("future candles cannot alter the median filter at the current cursor", () => {
  const bars = candles([100, 101, 102, 1000, 1001, 1002, 1003]);
  for (let index = 0; index < bars.length; index++) {
    assert.deepEqual(visibleChartCandles(bars, index), visibleChartCandles(bars.slice(0, index + 1)));
  }
});
