import { DATABENTO_SYMBOLS } from "../constants.ts";

type ContractTerms = { tick_size?: number | null; tick_value?: number | null };

/** Symbol metadata and backtests quote USD per tick. Saved replays use USD per point. */
export function contractPricing(symbol: string, source?: ContractTerms, fallback?: ContractTerms) {
  const root = symbol.trim().toUpperCase().split(/[._]/)[0];
  const listed = DATABENTO_SYMBOLS.find((item) => item.key === root);
  const tickSize = source?.tick_size ?? fallback?.tick_size ?? listed?.tickSize ?? 0.25;
  const tickValue = source?.tick_value ?? fallback?.tick_value ?? listed?.tickValue;
  if (!Number.isFinite(tickSize) || tickSize <= 0 || tickValue == null || !Number.isFinite(tickValue) || tickValue <= 0) {
    throw new Error(`Missing or invalid contract pricing for ${symbol}.`);
  }
  return { tickSize, tickValue, dollarsPerPoint: tickValue / tickSize };
}
