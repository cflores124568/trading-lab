import test from "node:test";
import assert from "node:assert/strict";
import { barSeconds, candleAt, createChartLinks, overlappingBars } from "../src/services/chartLinks.ts";

test("linked crosshairs use the containing candle and skip missing intervals", () => {
  const bars = [{ time: 900 }, { time: 1800 }, { time: 4500 }];
  const seconds = barSeconds("15m");
  assert.equal(candleAt(bars, seconds, 1500), bars[0]);
  assert.equal(candleAt(bars, seconds, 1800), bars[1]);
  assert.equal(candleAt(bars, seconds, 2700), undefined);
  assert.equal(candleAt(bars, seconds, 600), undefined);
  assert.equal(candleAt(bars, seconds, 5400), undefined);
});

test("navigation uses overlapping bars and excludes an adjacent window", () => {
  const bars = [{ time: 900 }, { time: 1800 }, { time: 2700 }];
  assert.deepEqual(overlappingBars(bars, 900, { start: 1200, end: 2700 }), { from: 900, to: 1800 });
  assert.equal(overlappingBars(bars, 900, { start: 3600, end: 4500 }), undefined);
  assert.equal(overlappingBars(bars, 900, { start: 0, end: 900 }), undefined);
});

test("only user control transfers navigation and disconnect clears the cursor", () => {
  const links = createChartLinks();
  const events: string[] = [];
  const pane = (id: string) => ({
    window: () => ({ start: 900, end: 1800 }),
    navigate: () => events.push(id),
    crosshair: (time?: number) => events.push(id + String(time)),
  });
  const remove = links.connect("A", pane("A"), true);
  links.connect("B", pane("B"), false);
  links.navigate("B");
  links.takeControl("B");
  links.navigate("B");
  links.hover("A", 900);
  remove();
  links.navigate("B");
  assert.deepEqual(events, ["B", "A", "B900", "Bundefined"]);
});

test("loaded panes link even when the selected pane has no candles", () => {
  const links = createChartLinks();
  const window = { start: 1800, end: 2700 };
  const navigated: unknown[] = [];
  links.connect("A", {
    window: () => ({ start: 900, end: 1800 }),
    navigate: (range) => navigated.push(range),
    crosshair: () => {},
  }, false);
  links.connect("B", { window: () => window, navigate: () => {}, crosshair: () => {} }, false);
  assert.deepEqual(navigated, [window]);
});
