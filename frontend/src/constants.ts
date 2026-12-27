/*Source of truth for all symbol and interval lists
 *
 * I used 2 distinct symbol tables because the two data sources use
 *  different identifiers:
 *
 *   DATABENTO_SYMBOLS: used by the backtest pipeline.
 *                        Keys match the parquet filenames on disk: (NQ_c_0.parquet)
 *
 *  YFINANCE_SYMBOLS: used only by the live Dashboard chart preview.
 *                        Yahoo Finance tickers (NQ=F) are NOT valid for backtesting
 *
 * Don't mix them. If you add a new instrument, add it to both tables
 * (or just DATABENTO_SYMBOLS if you don't need a live chart for it)
 */


export interface DatabentoSymbol {
  label:  string;
  key: string;   // base symbol 
  continuous: string;   // must follow Databento continuous format: (NQ.c.0)
  parquet: string;   // filename must end in .parquet: (NQ_c_0.parquet)
  tickSize: number;
  tickValue: number; // USD per tick per contract
  exchange: string;
  note?: string;
}

export const DATABENTO_SYMBOLS: DatabentoSymbol[] = [
  { label: "NQ  · Nasdaq 100", key: "NQ",  continuous: "NQ.c.0",  parquet: "NQ_c_0.parquet", tickSize: 0.25, tickValue: 5.00, exchange: "CME"},
  { label: "MNQ · Micro Nasdaq 100", key: "MNQ", continuous: "MNQ.c.0", parquet: "MNQ_c_0.parquet", tickSize: 0.25, tickValue: 0.50, exchange: "CME"},
  { label: "ES  · S&P 500", key: "ES",  continuous: "ES.c.0",  parquet: "ES_c_0.parquet", tickSize: 0.25, tickValue: 12.50, exchange: "CME"},
  { label: "MES · Micro S&P 500", key: "MES", continuous: "MES.c.0", parquet: "MES_c_0.parquet", tickSize: 0.25, tickValue: 1.25, exchange: "CME"},
  { label: "GC  · Gold", key: "GC",  continuous: "GC.c.0",  parquet: "GC_c_0.parquet",  tickSize: 0.10, tickValue: 10.00, exchange: "COMEX", note: "There are only 88,130 bars from 2019-01-02 2026-03-19 since GC volume trades on COMEX, not Globex. Ill have to find GC elsewhere"},
  { label: "MGC · Micro Gold", key: "MGC", continuous: "MGC.c.0", parquet: "MGC_c_0.parquet", tickSize: 0.10, tickValue: 1.00, exchange: "COMEX" },
];

export const DEFAULT_DATABENTO_SYMBOL = DATABENTO_SYMBOLS[0]; 

//For live chart preview only
export interface YFinanceSymbol {
  label: string;
  key: string;  
  ticker: string;  
}

export const YFINANCE_SYMBOLS: YFinanceSymbol[] = [
  { label: "NQ  · Nasdaq 100", key: "NQ", ticker: "NQ=F" },
  { label: "MNQ · Micro Nasdaq 100", key: "MNQ", ticker: "MNQ=F"},
  { label: "ES  · S&P 500", key: "ES",  ticker: "ES=F"},
  { label: "MES · Micro S&P 500", key: "MES", ticker: "MES=F" },
  { label: "GC  · Gold", key: "GC", ticker: "GC=F"},
  { label: "MGC · Micro Gold", key: "MGC", ticker: "MGC=F"},
];

export const DEFAULT_YFINANCE_SYMBOL = YFINANCE_SYMBOLS[0];

// Intervals 
// resampleRule: pandas rule passed to data_loader.py resample_ohlcv().
//      null = grouped by futures trading day, 18:00 to 17:00 New York (daily+).
// yfinanceInterval: what yfinance accepts. null = not supported by yfinance.
// maxLiveDays: yfinance history cap. null = N/A (backtest-only interval).

export interface Interval {
  label: string;
  value: string;
  resampleRule: string | null;
  yfinanceInterval: string | null;
  maxLiveDays: number | null;
}

export const INTERVALS: Interval[] = [
  { label: "1 min", value: "1m", resampleRule: "1min", yfinanceInterval: "1m", maxLiveDays: 7 },
  { label: "5 min", value: "5m", resampleRule: "5min", yfinanceInterval: "5m", maxLiveDays: 60 },
  { label: "10 min", value: "10m", resampleRule: "10min", yfinanceInterval: null, maxLiveDays: null },
  { label: "15 min", value: "15m", resampleRule: "15min", yfinanceInterval: "15m", maxLiveDays: 60 },
  { label: "30 min", value: "30m", resampleRule: "30min", yfinanceInterval: "30m", maxLiveDays: 60 },
  { label: "1 hour", value: "1h", resampleRule: "1h", yfinanceInterval: "1h", maxLiveDays: 730  },
  { label: "4 hour", value: "4h", resampleRule: "4h", yfinanceInterval: null, maxLiveDays: null },
  { label: "Daily",  value: "1d", resampleRule: null, yfinanceInterval: "1d", maxLiveDays: null },
  { label: "Weekly", value: "1w", resampleRule: null, yfinanceInterval: "1wk", maxLiveDays: null },
];

// Live chart uses yfinance: only intervals Yahoo Finance supports.
// Backtest uses stored CSV: all intervals are valid via resample_ohlcv().
export const LIVE_CHART_INTERVALS = INTERVALS.filter((i): i is Interval & { yfinanceInterval: string} => i.yfinanceInterval !== null);
export const BACKTEST_INTERVALS = INTERVALS; //Databento supports all intervals 😈

export const DEFAULT_INTERVAL = INTERVALS.find(i => i.value === "15m")!;

// Recent periods for live chart
//Not used for backtesting
export interface Period {
  label: string;
  value: string;
  days:  number;
}

export const PERIODS: Period[] = [
  { label: "7 days", value: "7d",   days:  7 },
  { label: "30 days", value: "30d", days: 30 },
  { label: "60 days", value: "60d", days: 60 },
];

export const DEFAULT_PERIOD = PERIODS[1]; 

// Returns coorrect interval string for backend such that
// /api/data/load-symbol always recieves the form "min" vs "m"
export const getBackendInterval = (interval: Interval): string => {
  return interval.resampleRule ?? interval.value;
}

export const STRATEGIES = [
  { label: "MA Crossover", value: "ma_crossover" },
  { label: "EMA Crossover", value: "ema_crossover"},
  { label: "RSI Overbought", value: "rsi_overbought"},
  { label: "Bollinger Bands", value: "bollinger_bands" },
  { label: "Opening Range Breakout", value: "orb" },
  { label: "VWAP Mean Reversion", value: "vwap_mean_reversion" },
] as const;

export type StrategyValue = typeof STRATEGIES[number]["value"];

const SHARED_RESEARCH_PARAMS = [
  { key: "trend_ema_period", label: "Trend EMA (0 off)", default: 0, min: 0, step: 1 },
  { key: "min_atr_percent", label: "Min ATR % (0 off)", default: 0, min: 0, step: 0.1 },
  { key: "vwap_bias", label: "VWAP bias (0/1)", default: 0, min: 0, step: 1 },
  { key: "cooldown_bars", label: "Cooldown bars", default: 0, min: 0, step: 1 },
] as const;

const SESSION_PARAMS = [
  { key: "session_start", label: "Session start (HHMM, New York)", default: 930, min: 0, step: 1 },
  { key: "session_end", label: "Entry cutoff (HHMM, New York)", default: 1600, min: 0, step: 1 },
] as const;

export function isSessionStrategy(strategy: StrategyValue): boolean {
  return strategy === "orb" || strategy === "vwap_mean_reversion";
}

export const SESSION_STRATEGY_NOTE =
  "Times use New York with daylight saving: 930 = 9:30 a.m., 1600 = 4 p.m. Use intraday bars aligned to session open. Existing exit rules apply; entry cutoff does not flatten positions and VWAP is not an automatic take-profit target.";

export const STRATEGY_PARAMS: Record<
  StrategyValue,
  { key: string; label: string; default: number; min?: number; step?: number }[]
> = {
  ma_crossover:    [
    { key: "fast_period", label: "Fast period", default: 9, min: 1, step: 1 },
    { key: "slow_period", label: "Slow period", default: 21, min: 1, step: 1 },
    ...SHARED_RESEARCH_PARAMS,
  ],
  ema_crossover:   [
    { key: "fast_period", label: "Fast period", default: 9, min: 1, step: 1 },
    { key: "slow_period", label: "Slow period", default: 21, min: 1, step: 1 },
    ...SHARED_RESEARCH_PARAMS,
  ],
  rsi_overbought:  [
    { key: "rsi_period", label: "RSI period", default: 14, min: 1, step: 1 },
    { key: "overbought", label: "Overbought", default: 70, min: 1, step: 1 },
    { key: "oversold", label: "Oversold", default: 30, min: 1, step: 1 },
    ...SHARED_RESEARCH_PARAMS,
  ],
  bollinger_bands: [
    { key: "bb_period", label: "BB period", default: 20, min: 1, step: 1 },
    { key: "std_dev", label: "Std deviation", default: 2, min: 0.1, step: 0.1 },
    ...SHARED_RESEARCH_PARAMS,
  ],
  orb: [
    { key: "opening_range_minutes", label: "Opening range (minutes)", default: 15, min: 1, step: 1 },
    { key: "breakout_buffer_percent", label: "Breakout buffer (%)", default: 0, min: 0, step: 0.01 },
    ...SESSION_PARAMS,
    ...SHARED_RESEARCH_PARAMS,
  ],
  vwap_mean_reversion: [
    { key: "entry_deviation_percent", label: "Distance from VWAP (%)", default: 0.1, min: 0.001, step: 0.01 },
    { key: "warmup_minutes", label: "VWAP warmup (minutes)", default: 15, min: 0, step: 1 },
    ...SESSION_PARAMS,
    ...SHARED_RESEARCH_PARAMS.filter((param) => param.key !== "vwap_bias"),
  ],
};
