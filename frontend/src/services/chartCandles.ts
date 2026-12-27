import type { Candle } from "./api";

function median(values: number[]): number | undefined {
  if (values.length === 0) {
    return undefined;
  }

  const sorted = [...values].sort((left, right) => left - right);
  const middle = Math.floor(sorted.length / 2);

  if (sorted.length % 2 === 0) {
    return (sorted[middle - 1] + sorted[middle]) / 2;
  }

  return sorted[middle];
}

/** The cursor is an index in the original sequence, before any row is
 * removed. Even the median used for spike detection must see only this prefix. */
export function visibleChartCandles(source: Candle[], visibleIndex?: number): Candle[] {
  const candles = visibleIndex === undefined ? source : source.slice(0, Math.max(0, visibleIndex + 1));
  const structurallyValid = candles.filter((candle) => {
    const values = [candle.open, candle.high, candle.low, candle.close, candle.volume];
    if (values.some((value) => !Number.isFinite(value))) {
      return false;
    }

    if (candle.open <= 0 || candle.high <= 0 || candle.low <= 0 || candle.close <= 0) {
      return false;
    }

    if (candle.high < candle.low) {
      return false;
    }

    return true;
  });

  if (structurallyValid.length <= 2) {
    return structurallyValid;
  }

  const medianClose = median(structurallyValid.map((candle) => candle.close));
  if (!medianClose || !Number.isFinite(medianClose) || medianClose <= 0) {
    return structurallyValid;
  }

  const lowerBound = medianClose * 0.2;
  const upperBound = medianClose * 5;

  const withoutPriceSpikes = structurallyValid.filter((candle) => {
    if (
      candle.open < lowerBound ||
      candle.open > upperBound ||
      candle.high < lowerBound ||
      candle.high > upperBound ||
      candle.low < lowerBound ||
      candle.low > upperBound ||
      candle.close < lowerBound ||
      candle.close > upperBound
    ) {
      return false;
    }

    // If a bar spans more than 100% of price in one step, it's almost certainly junk.
    return (candle.high - candle.low) / candle.close <= 1;
  });

  return withoutPriceSpikes.length > 0 ? withoutPriceSpikes : structurallyValid;
}
