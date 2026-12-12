import { visiblePointCount } from "./chartSeriesSync.ts";

type WindowRange = { start: number; end: number };

export function barSeconds(interval: string) {
  const units: Record<string, number> = { m: 60, min: 60, h: 3600, d: 86400, w: 604800 };
  const match = /^(\d+)(min|m|h|d|w)$/.exec(interval);
  return match ? Number(match[1]) * units[match[2]] : 0;
}

// Bar timestamps mark the open. Never carry Friday's close into a weekend gap.
export function candleAt<T extends { time: number }>(bars: readonly T[], seconds: number, time: number) {
  const bar = bars[visiblePointCount(bars, time) - 1];
  return bar && time < bar.time + seconds ? bar : undefined;
}

export function overlappingBars<T extends number>(bars: readonly { time: T }[], seconds: number, range: WindowRange) {
  const first = visiblePointCount(bars, range.start - seconds);
  const last = visiblePointCount(bars, range.end - 1) - 1;
  if (last < first) return undefined;
  return { from: bars[first].time, to: bars[last].time };
}

interface LinkedPane {
  window: () => WindowRange | undefined;
  navigate: (range: WindowRange) => void;
  crosshair: (time?: number) => void;
}

export function createChartLinks() {
  const panes = new Map<string, LinkedPane>();
  let driver: string | undefined;
  let hovering: string | undefined;
  let lastWindow: WindowRange | undefined;

  function navigate(id: string) {
    if (driver !== id) return;
    const range = panes.get(id)?.window();
    if (!range) return;
    lastWindow = range;
    for (const [key, pane] of panes) {
      if (key !== id) pane.navigate(range);
    }
  }

  function hover(id: string, time?: number) {
    if (time === undefined && hovering !== id) return;
    hovering = time === undefined ? undefined : id;
    for (const [key, pane] of panes) {
      if (key !== id) pane.crosshair(time);
    }
  }

  return {
    connect(id: string, pane: LinkedPane, active: boolean) {
      panes.set(id, pane);
      // The selected pane may be empty or still loading. As soon as two
      // other panes have data, they can link without waiting for it.
      if (!lastWindow && (active || panes.size > 1)) {
        driver = id;
        navigate(id);
      } else if (lastWindow) {
        pane.navigate(lastWindow);
      }
      return () => {
        panes.delete(id);
        if (hovering === id) hover(id);
        if (driver === id) driver = undefined;
        if (!panes.size) lastWindow = undefined;
      };
    },
    // Only explicit user input transfers control. Programmatic updates may
    // report their range asynchronously after the calling stack has returned.
    takeControl(id: string) { driver = id; },
    navigate,
    hover,
  };
}

export type ChartLinks = ReturnType<typeof createChartLinks>;
