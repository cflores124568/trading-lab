/** Synchronize immutable, ordered chart data without rebuilding a replay's
 * growing prefix. Corrections and rewinds always take the full-data path. */
export function createSeriesSynchronizer<T>(target: {
  setData: (data: T[]) => void;
  update: (point: T) => void;
}, samePoint: (left: T, right: T) => boolean = Object.is) {
  let previousSource: readonly T[] | undefined;
  let previousCount = 0;
  return (source: readonly T[], visibleCount = source.length) => {
    const count = Math.max(0, Math.min(source.length, Math.floor(visibleCount)));
    // Prefix filtering can produce a new array on each step. Append only
    // when the already displayed points survived the new filter unchanged.
    let append = previousSource !== undefined && count >= previousCount;
    if (append && previousSource && source !== previousSource) {
      for (let index = 0; index < previousCount; index++) {
        if (!samePoint(previousSource[index], source[index])) {
          append = false;
          break;
        }
      }
    }
    if (append) {
      for (let index = previousCount; index < count; index++) target.update(source[index]);
    } else {
      target.setData(source.slice(0, count));
    }
    previousSource = source;
    previousCount = count;
  };
}

/** Upper bound keeps unrevealed candles out of indicator series during replay. */
export function visiblePointCount(points: readonly { time: number }[], cutoff: number): number {
  let low = 0;
  let high = points.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (points[mid].time <= cutoff) low = mid + 1;
    else high = mid;
  }
  return low;
}
