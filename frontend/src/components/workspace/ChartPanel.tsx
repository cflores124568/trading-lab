import type { ChartLinks } from "../../services/chartLinks";
import { createEffect, createMemo, createResource, createSignal, onCleanup, Show } from "solid-js";
import {
  Copy,
  Ellipsis,
  Expand,
  GripVertical,
  Minimize2,
  RefreshCw,
  SlidersHorizontal,
  Trash2,
} from "lucide-solid";
import ChartIndicatorToggleBar from "../ChartIndicatorToggleBar";
import PriceChart from "../PriceChart";
import {
  normalizePriceChartIndicatorSettings,
  type PriceChartIndicatorSettings,
} from "../../services/chartIndicators";
import {
  BACKTEST_INTERVALS,
  DATABENTO_SYMBOLS,
  DEFAULT_INTERVAL,
  DEFAULT_PERIOD,
  getBackendInterval,
  LIVE_CHART_INTERVALS,
  PERIODS,
  YFINANCE_SYMBOLS,
} from "../../constants";
import {
  fetchCandles,
  fetchDbSymbolRange,
  fetchYfinanceCandles,
  type Candle,
} from "../../services/api";
import {
  MAX_PANEL_TITLE_LENGTH,
  normalizePanelTitle,
  type ChartPanelConfig,
  type ChartPanelQuery,
} from "./chartPanelTypes";

interface Props {
  links?: ChartLinks;
  panel: ChartPanelConfig;
  selected: boolean;
  canRemove: boolean;
  canDuplicate: boolean;
  canReorder: boolean;
  expanded?: boolean;
  onTitleChange: (title: string) => void;
  onQueryChange: (query: ChartPanelQuery) => void;
  onRemove: () => void;
  onDuplicate: () => void;
  onToggleExpand: () => void;
  onReorderDragStart: (event: DragEvent) => void;
  onReorderDragEnd: () => void;
}

type LiveChartPanelQuery = Extract<ChartPanelQuery, { mode: "live" }>;
type HistoricalChartPanelQuery = Extract<ChartPanelQuery, { mode: "historical" }>;

const field =
  "app-input w-full text-sm";

function summarizeQuery(query: ChartPanelQuery): string {
  if (query.mode === "live") {
    return `Recent ${query.period} snapshot`;
  }

  return `${query.startDate || "Earliest"} – ${query.endDate || "Latest"}`;
}

function getLiveInterval(value: string): string {
  return LIVE_CHART_INTERVALS.find((interval) => interval.value === value)?.value ?? DEFAULT_INTERVAL.value;
}

function toLiveQuery(query: ChartPanelQuery): ChartPanelQuery {
  return {
    mode: "live",
    symbol: query.symbol,
    interval: getLiveInterval(query.interval),
    period: DEFAULT_PERIOD.value,
    indicators: normalizePriceChartIndicatorSettings(query.indicators),
  };
}

function toHistoricalQuery(query: ChartPanelQuery): ChartPanelQuery {
  const today = new Date().toISOString().slice(0, 10);
  const monthStart = new Date(Date.now() - 30 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10);

  return {
    mode: "historical",
    symbol: query.symbol,
    interval: query.interval,
    startDate: monthStart,
    endDate: today,
    indicators: normalizePriceChartIndicatorSettings(query.indicators),
  };
}

function shiftDays(date: string, days: number): string {
  const next = new Date(`${date}T00:00:00Z`);
  next.setUTCDate(next.getUTCDate() + days);
  return next.toISOString().slice(0, 10);
}

function fetchKey(query: ChartPanelQuery): string {
  return query.mode === "live"
    ? `live|${query.symbol}|${query.interval}|${query.period}`
    : `historical|${query.symbol}|${query.interval}|${query.startDate ?? ""}|${query.endDate ?? ""}`;
}

export default function ChartPanel(props: Props) {
  const query = createMemo(() => props.panel.query);
  // The store merges query updates into the same object, so `query` keeps its
  // identity and never refetches on its own. Snapshot it whenever a field the
  // fetch depends on changes; indicator toggles don't reload the bars.
  const fetchQuery = createMemo((): ChartPanelQuery => ({ ...props.panel.query }), undefined, {
    equals: (prev, next) => fetchKey(prev) === fetchKey(next),
  });
  const [titleDraft, setTitleDraft] = createSignal(props.panel.title);
  const [showControls, setShowControls] = createSignal(false);
  let settings!: HTMLDialogElement;
  const openSettings = (trigger: HTMLButtonElement) => {
    const rect = trigger.getBoundingClientRect();
    const width = Math.min(384, window.innerWidth - 24);
    settings.style.setProperty("--settings-left", Math.max(12, Math.min(rect.right - width, window.innerWidth - width - 12)) + "px");
    settings.style.setProperty("--settings-top", Math.max(12, Math.min(rect.bottom + 6, window.innerHeight - 460)) + "px");
    settings.showModal();
    setShowControls(true);
  };
  const [showMenu, setShowMenu] = createSignal(false);
  let menuRoot: HTMLDivElement | undefined;
  let menuButton: HTMLButtonElement | undefined;

  createEffect(() => {
    setTitleDraft(props.panel.title);
  });

  createEffect(() => {
    if (!showMenu()) {
      return;
    }

    const closeMenu = (event: PointerEvent) => {
      if (!menuRoot?.contains(event.target as Node)) {
        setShowMenu(false);
      }
    };

    window.addEventListener("pointerdown", closeMenu);
    onCleanup(() => window.removeEventListener("pointerdown", closeMenu));
  });

  const [candles, { refetch }] = createResource<Candle[], ChartPanelQuery>(fetchQuery, async (nextQuery) => {
    if (nextQuery.mode === "live") {
      const selectedInterval =
        LIVE_CHART_INTERVALS.find((interval) => interval.value === nextQuery.interval) ??
        LIVE_CHART_INTERVALS[0];
      return fetchYfinanceCandles(
        nextQuery.symbol,
        selectedInterval.yfinanceInterval,
        nextQuery.period,
      );
    }

    if (
      nextQuery.startDate &&
      nextQuery.endDate &&
      nextQuery.startDate > nextQuery.endDate
    ) {
      throw new Error("Start date must be before end date.");
    }

    const selectedInterval =
      BACKTEST_INTERVALS.find((interval) => interval.value === nextQuery.interval) ??
      DEFAULT_INTERVAL;

    const bars = await fetchCandles({
      symbol: nextQuery.symbol,
      interval: getBackendInterval(selectedInterval),
      startDate: nextQuery.startDate || undefined,
      endDate: nextQuery.endDate || undefined,
      limit: 50_000,
    });

    return bars;
  });

  const [latestBar] = createResource(
    () => !candles.loading && !candles.error && candles()?.length === 0 && query().mode === "historical"
      ? query().symbol : false,
    async (symbol) => {
      const range = await fetchDbSymbolRange(symbol).catch(() => null);
      return range?.end_date?.slice(0, 10);
    },
  );
  const useLatestWindow = () => {
    const current = query();
    const latest = latestBar();
    if (current.mode !== "historical" || !latest || latestBar.loading) return;
    const days = current.startDate && current.endDate
      ? Math.round((Date.parse(current.endDate) - Date.parse(current.startDate)) / 86_400_000)
      : 7;
    // Thirty days of even 1m bars fit below the 50,000-bar limit. Leave the
    // upper bound open so the query includes intraday bars on the final day.
    const recentDays = Number.isFinite(days) ? Math.min(30, Math.max(0, days)) : 7;
    props.onQueryChange({ ...current, startDate: shiftDays(latest, -recentDays), endDate: undefined });
  };

  const panelSummary = createMemo(() => summarizeQuery(query()));
  const liveQuery = createMemo<LiveChartPanelQuery | null>(() => {
    const nextQuery = query();
    return nextQuery.mode === "live" ? nextQuery : null;
  });
  const historicalQuery = createMemo<HistoricalChartPanelQuery | null>(() => {
    const nextQuery = query();
    return nextQuery.mode === "historical" ? nextQuery : null;
  });
  const indicatorSettings = createMemo(() =>
    normalizePriceChartIndicatorSettings(query().indicators),
  );
  const panelStateLabel = createMemo(() => {
    if (candles.loading) {
      return "Loading";
    }

    if (candles.error) {
      return "Issue";
    }

    const count = candles()?.length ?? 0;
    return count > 0 ? `${count.toLocaleString()} bars` : "Empty";
  });
  const panelStateTone = createMemo(() => {
    if (candles.loading) {
      return "border-amber-700/70 bg-amber-950/70 text-amber-200";
    }

    if (candles.error) {
      return "border-red-800 bg-red-950/60 text-red-200";
    }

    return "border-green-800/70 bg-green-950/40 text-green-200";
  });

  const setMode = (mode: "live" | "historical") => {
    const current = query();
    props.onQueryChange(mode === "live" ? toLiveQuery(current) : toHistoricalQuery(current));
  };

  const updateQuery = (nextQuery: ChartPanelQuery | ((current: ChartPanelQuery) => ChartPanelQuery)) => {
    const current = query();
    props.onQueryChange(typeof nextQuery === "function" ? nextQuery(current) : nextQuery);
  };
  const toggleIndicator = (key: keyof PriceChartIndicatorSettings) => {
    updateQuery((current) => {
      const settings = normalizePriceChartIndicatorSettings(current.indicators);
      return {
        ...current,
        indicators: {
          ...settings,
          [key]: !settings[key],
        },
      };
    });
  };
  const commitTitle = () => {
    const nextTitle = normalizePanelTitle(titleDraft(), props.panel.title);
    setTitleDraft(nextTitle);
    props.onTitleChange(nextTitle);
  };

  return (
    <section
      class="workspace-panel app-panel flex h-full min-h-0 flex-col overflow-hidden"
      aria-label={`${query().symbol} ${query().interval}${props.selected ? ", active panel" : ""}`}
      style={{ "border-radius": "0" }}
    >
      <div class="workspace-panel-header shrink-0">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="workspace-panel-identity min-w-0 flex-1">
            <div class="flex min-w-0 flex-wrap items-center gap-1.5">
              <Show when={props.canReorder}>
                <button
                  type="button"
                  draggable
                  title="Drag to reorder panel"
                  aria-label="Drag to reorder panel"
                  class="workspace-panel-action workspace-panel-grip"
                  onDragStart={props.onReorderDragStart}
                  onDragEnd={props.onReorderDragEnd}
                >
                  <GripVertical size={15} />
                </button>
              </Show>
              <h3 class="truncate text-sm font-semibold text-stone-100">{query().symbol} · {query().interval}</h3>
              <Show when={!/^(?:[A-Z0-9]+ \d+[mhdw]|Chart \d+)$/.test(props.panel.title)}>
                <span class="truncate text-xs text-stone-400">{props.panel.title}</span>
              </Show>
              <span class={`rounded-sm border px-2 py-1 text-[11px] font-medium ${panelStateTone()}`}>
                {panelStateLabel()}
              </span>

            </div>
            <p class="workspace-panel-summary mt-1 truncate text-xs" title={panelSummary()}>{panelSummary()}</p>
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              aria-label={`Configure ${query().symbol} · ${query().interval}`}
              aria-haspopup="dialog"
              aria-expanded={showControls()}
              class="workspace-panel-action"
              onClick={(event) => openSettings(event.currentTarget)}
            >
              <SlidersHorizontal size={14} />
              Settings
            </button>
            <button type="button" class="workspace-panel-action" title={props.expanded ? "Collapse panel" : "Expand panel"}
              aria-label={props.expanded ? "Collapse panel" : "Expand panel"} aria-expanded={!!props.expanded}
              onClick={props.onToggleExpand}>
              {props.expanded ? <Minimize2 size={15} /> : <Expand size={15} />}
            </button>

            <div ref={menuRoot} class="relative" onKeyDown={(event) => {
              if (event.key === "Escape" && showMenu()) {
                event.stopPropagation();
                setShowMenu(false);
                menuButton?.focus();
              }
            }}>
              <button
                ref={menuButton}
                type="button"
                title="Panel actions"
                aria-label="Panel actions"
                aria-expanded={showMenu()}
                class="workspace-panel-action"
                onClick={() => setShowMenu((current) => !current)}
              >
                <Ellipsis size={15} />
              </button>

              <Show when={showMenu()}>
                <div class="workspace-panel-menu absolute right-0 top-[calc(100%+0.5rem)] z-30 w-48 rounded-sm border border-white/10 bg-[#0b0b0b] p-2 shadow-2xl shadow-black/40">
                  <button type="button" class="flex w-full items-center gap-2 rounded-sm px-3 py-2 text-left text-sm text-stone-200 hover:bg-white/[0.05]" disabled={candles.loading} onClick={() => { setShowMenu(false); refetch(); }}><RefreshCw size={15} /> Refresh candles</button>
                  <button
                    type="button"
                    class="flex w-full items-center gap-2 rounded-sm px-3 py-2 text-left text-sm text-stone-200 transition-colors hover:bg-stone-900 disabled:cursor-not-allowed disabled:text-stone-600"
                    onClick={() => {
                      setShowMenu(false);
                      props.onDuplicate();
                    }}
                    disabled={!props.canDuplicate}
                  >
                    <Copy size={15} />
                    Duplicate panel
                  </button>
                  <Show when={props.canRemove}>
                    <button
                      type="button"
                      class="flex w-full items-center gap-2 rounded-sm px-3 py-2 text-left text-sm text-red-300 transition-colors hover:bg-red-950/40"
                      onClick={() => {
                        setShowMenu(false);
                        props.onRemove();
                      }}
                    >
                      <Trash2 size={15} />
                      Remove panel
                    </button>
                  </Show>
                </div>
              </Show>
            </div>
          </div>
        </div>
      </div>

      <dialog ref={settings} aria-label={`Configure ${query().symbol} · ${query().interval}`}
        onClose={() => setShowControls(false)}
        onKeyDown={(event) => { if (event.key === "Escape") event.stopPropagation(); }}
        onClick={(event) => {
          if (event.target !== settings) return;
          const bounds = settings.getBoundingClientRect();
          if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) settings.close();
        }}
        class="fixed inset-x-0 bottom-0 top-auto mx-auto mb-0 max-h-[85dvh] w-full max-w-none overflow-auto rounded-t-xl border border-stone-700 bg-stone-950 p-4 text-stone-100 shadow-xl backdrop:bg-black/25 sm:inset-auto sm:left-[var(--settings-left)] sm:top-[var(--settings-top)] sm:m-0 sm:max-h-[min(440px,85dvh)] sm:w-96 sm:rounded-lg">
        <div class="mb-4 flex items-center justify-between">
          <h3 class="font-semibold">{query().symbol} · {query().interval}</h3>
          <button type="button" class="app-button-compact-secondary" onClick={() => settings.close()}>Done</button>
        </div>
        <div class="grid grid-cols-2 gap-3">
            <Show
              when={query().mode === "live"}
              fallback={
                <>
                  <label class="space-y-1">
                    <span class="block text-xs text-stone-500">Market</span>
                    <select
                      class={field}
                      value={query().symbol}
                      onChange={(event) =>
                        updateQuery((current) => ({ ...current, symbol: event.currentTarget.value }))
                      }
                    >
                      {DATABENTO_SYMBOLS.map((symbol) => (
                        <option value={symbol.key}>{symbol.label}</option>
                      ))}
                    </select>
                  </label>

                  <label class="space-y-1">
                    <span class="block text-xs text-stone-500">Timeframe</span>
                    <select
                      class={field}
                      value={query().interval}
                      onChange={(event) =>
                        updateQuery((current) => ({ ...current, interval: event.currentTarget.value }))
                      }
                    >
                      {BACKTEST_INTERVALS.map((interval) => (
                        <option value={interval.value}>{interval.label}</option>
                      ))}
                    </select>
                  </label>

                  <label class="space-y-1">
                    <span class="block text-xs text-stone-500">Start Date</span>
                    <input
                      type="date"
                      class={field}
                      value={historicalQuery()?.startDate ?? ""}
                      onInput={(event) =>
                        updateQuery((current) =>
                          current.mode === "historical"
                            ? { ...current, startDate: event.currentTarget.value }
                            : current,
                        )
                      }
                    />
                  </label>

                  <label class="space-y-1">
                    <span class="block text-xs text-stone-500">End Date</span>
                    <input
                      type="date"
                      class={field}
                      value={historicalQuery()?.endDate ?? ""}
                      onInput={(event) =>
                        updateQuery((current) =>
                          current.mode === "historical"
                            ? { ...current, endDate: event.currentTarget.value }
                            : current,
                        )
                      }
                    />
                  </label>
                </>
              }
            >
              <>
                <label class="space-y-1">
                  <span class="block text-xs text-stone-500">Market</span>
                  <select
                    class={field}
                    value={query().symbol}
                    onChange={(event) =>
                      updateQuery((current) => ({ ...current, symbol: event.currentTarget.value }))
                    }
                  >
                    {YFINANCE_SYMBOLS.map((symbol) => (
                      <option value={symbol.key}>{symbol.label}</option>
                    ))}
                  </select>
                </label>

                <label class="space-y-1">
                  <span class="block text-xs text-stone-500">Timeframe</span>
                  <select
                    class={field}
                    value={query().interval}
                    onChange={(event) =>
                      updateQuery((current) => ({ ...current, interval: event.currentTarget.value }))
                    }
                  >
                    {LIVE_CHART_INTERVALS.map((interval) => (
                      <option value={interval.value}>{interval.label}</option>
                    ))}
                  </select>
                </label>

                <label class="space-y-1">
                  <span class="block text-xs text-stone-500">Lookback</span>
                  <select
                    class={field}
                    value={liveQuery()?.period ?? DEFAULT_PERIOD.value}
                    onChange={(event) =>
                      updateQuery((current) =>
                        current.mode === "live"
                          ? { ...current, period: event.currentTarget.value }
                          : current,
                      )
                    }
                  >
                    {PERIODS.map((period) => (
                      <option value={period.value}>{period.label}</option>
                    ))}
                  </select>
                </label>
              </>
            </Show>
            <label class="space-y-1">
              <span class="block text-xs text-stone-400">Data source</span>
              <select class={field} value={query().mode} onChange={(event) => setMode(event.currentTarget.value as "live" | "historical")}>
                <option value="live">Snapshot</option><option value="historical">Historical</option>
              </select>
            </label>
            <label class="space-y-1 col-span-2">
              <span class="block text-xs text-stone-500">Panel title</span>
              <input
                type="text"
                class={field}
                value={titleDraft()}
                maxLength={MAX_PANEL_TITLE_LENGTH}
                placeholder="NQ 15m"
                onInput={(event) => setTitleDraft(event.currentTarget.value)}
                onBlur={commitTitle}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    commitTitle();
                    event.currentTarget.blur();
                  }

                  if (event.key === "Escape") {
                    setTitleDraft(props.panel.title);
                    event.currentTarget.blur();
                  }
                }}
              />
            </label>

          </div>

          <div class="mt-3 border-t border-stone-800 pt-3">
            <ChartIndicatorToggleBar
              settings={indicatorSettings()}
              onToggle={toggleIndicator}
              compact
            />
          </div>
      </dialog>

      <Show
        when={candles.error}
        fallback={
          <Show when={!candles.loading || (!candles.error && (candles.latest?.length ?? 0) > 0)} fallback={<div role="status" aria-label="Loading candles" class="app-skeleton min-h-0 flex-1 rounded-none" />}>
            <Show when={!candles.error && (candles()?.length ?? 0) > 0}>
            <div class="min-h-0 flex-1" aria-busy={candles.loading}>
              <PriceChart
                links={candles.loading ? undefined : props.links}
                panelId={props.panel.id}
                selected={props.selected}
                interval={query().interval}
                candles={candles.error ? [] : candles() ?? []}
                datasetKey={fetchKey(query())}
                initialVisibleBars={150}
                indicators={indicatorSettings()}
                indicatorLegend="compact"
                class="h-full"
              />
            </div>
            </Show>
          </Show>
        }
      >
        {(error) => (
          <div class="flex min-h-0 flex-1 overflow-auto px-6 py-4 text-center">
            <div class="m-auto space-y-2">
              <p class="text-sm font-semibold text-red-300">Chart request failed</p>
              <p class="max-w-sm break-words text-xs text-stone-400">{error().message}</p>
              <button class="app-button-compact-secondary" onClick={() => refetch()}>Retry chart</button>
            </div>
          </div>
        )}
      </Show>

      <Show when={!candles.loading && !candles.error && (candles()?.length ?? 0) === 0}>
        <div class="min-h-0 flex-1 overflow-auto px-4 py-5">
          <p role="status" class="text-sm font-semibold text-stone-100">No {query().symbol} bars for this window</p>
          <Show when={query().mode === "historical" && !latestBar.loading && latestBar()} fallback={
            <p class="mt-1 text-sm text-stone-400">Choose a different window or timeframe in Settings.</p>
          }>
            <p class="mt-1 text-sm text-stone-400">Latest available bar · {latestBar()}</p>
            <button type="button" class="app-button-compact-secondary mt-3" onClick={useLatestWindow}>
              Use latest available window
            </button>
          </Show>
        </div>
      </Show>
    </section>
  );
}
