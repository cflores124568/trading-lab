import type { Trade } from "./api";

function formatTradeQuantity(quantity?: number | null): string {
  if (quantity === null || quantity === undefined || Number.isNaN(quantity)) {
    return "1";
  }

  if (Number.isInteger(quantity)) {
    return String(quantity);
  }

  return quantity.toFixed(2).replace(/\.00$/, "");
}

export function formatTradeLabel(side: Trade["side"], quantity?: number | null): string {
  return `${side.toUpperCase()} ${formatTradeQuantity(quantity)}`;
}

/**
 * Daily and weekly candles are labeled with a trading date at midnight UTC.
 * Shown in local time, that date would be a day early anywhere west of London.
 */
export function formatCandleTime(
  candles: readonly { time: unknown }[],
  time: number,
  options?: Intl.DateTimeFormatOptions,
): string {
  const date = new Date(time * 1000);
  return candles.every((candle) => Number(candle.time) % 86_400 === 0)
    ? date.toLocaleDateString(undefined, { timeZone: "UTC" })
    : date.toLocaleString(undefined, options);
}
