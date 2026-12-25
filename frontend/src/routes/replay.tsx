import { A, useNavigate, useParams, useSearchParams } from "@solidjs/router";
import {
  batch,
  createEffect,
  createMemo,
  createResource,
  createSignal,
  For,
  type JSX,
  onCleanup,
  Show,
} from "solid-js";
import {
  Activity,
  Archive,
  CalendarDays,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CircleX,
  DollarSign,
  Eye,
  History,
  Plus,
  Rocket,
  Settings2,
  ShieldCheck,
  Target,
  TrendingDown,
  TriangleAlert,
} from "lucide-solid";
import AppShell from "../components/AppShell";
import ChartIndicatorToggleBar from "../components/ChartIndicatorToggleBar";
import FirmLogo from "../components/FirmLogo";
import { firmLogoSrc, firmOf, stripFirmPrefix } from "../utils/firmLogo";
import EquityCurve from "../components/EquityCurve";
import PriceChart, {
  type PriceChartBracket,
  type PriceChartBracketLeg,
  type PriceChartMarker,
  type PriceChartRestingOrder,
} from "../components/PriceChart";
import {
  ReplayChartStrip,
  ReplayExecutionActions,
  ReplayPnLStrip,
  ReplayTimelineControls,
} from "../components/ReplayControls";
import {
  BACKTEST_INTERVALS,
  DATABENTO_SYMBOLS,
  getBackendInterval,
  type Interval,
} from "../constants";
import {
  createReplaySession,
  fetchBacktest,
  fetchBacktestCandles,
  fetchCandles,
  fetchPropPresets,
  fetchReplaySession,
  fetchSymbols,
  updateReplaySession,
  type BacktestResult,
  type Candle,
  type PropFirmEvaluation,
  type PropFirmRules,
  type ReplaySessionPayload,
  type ReplaySessionSourceBacktest,
  type SymbolInfo,
  type Trade,
} from "../services/api";
import {
  clampReplayIndex,
  findJumpTarget,
  getReplayIndexFromProgress,
  getReplayProgress,
  simulateReplaySession,
  type ReplayAction,
  type ReplaySizingMode,
} from "../services/replaySimulator";
import {
  captureReplaySnapshot,
  getReplaySaveState,
  getReplaySessionStatus,
  restoreReplayReview,
  type ReplaySnapshot,
} from "../services/replaySessionState";
import {
  defaultPriceChartIndicatorSettings,
  type PriceChartIndicatorSettings,
} from "../services/chartIndicators";
import WorkspaceLaunchControl from "../components/workspace/WorkspaceLaunchControl";
import {
  loadActiveWorkspaceContext,
  type WorkspaceLaunchIntent,
} from "../components/workspace/workspacePersistence";
import {
  defaultExecutionConfigForSymbol,
  normalizeRestingFillMode,
} from "../services/executionModel";
import { buildReplayExecutionAnalytics } from "../services/executionAnalytics";
import { formatCandleTime, formatTradeLabel } from "../services/tradeFormatting";
import PropPresetSelect from "../components/PropPresetSelect";
import MffuCatalog from "../components/MffuCatalog";
import { mffuContractLimit } from "../services/mffuContracts";
import { evaluationStatus, evidenceSummary } from "../services/mffuEvidence";

const field =
  "app-input w-full text-sm disabled:opacity-40";
const label = "block mb-1 text-xs text-stone-400";
const section = "app-panel app-panel-section space-y-4";
const SESSION_LIMIT = 10_000;

const tickValueBySymbol = Object.fromEntries(
  DATABENTO_SYMBOLS.map((symbol) => [symbol.key, symbol.tickValue]),
) as Record<string, number>;

type ReplayLaunchConfig = {
  mode: "standalone" | "backtest";
  symbol: SymbolInfo;
  interval: Interval;
  propFirmRules: PropFirmRules;
  startDate?: string;
  endDate?: string;
  commission: number;
  tickValue: number;
  tickSize: number;
  positionSize: number;
  sizingMode: ReplaySizingMode;
  riskPerTradePct?: number | null;
  maxPositionSize?: number | null;
  stopLossTicks?: number | null;
  stopLossAtr?: number | null;
  atrPeriod: number;
  spreadTicks: number;
  volatileBarThresholdTicks: number;
  volatileBarExtraTicks: number;
  restingFillMode: "touch" | "penetrate" | "touch_plus_1_bar";
  sourceBacktest?: ReplaySessionSourceBacktest | null;
  candleSource: { kind: "db" } | { kind: "backtest"; backtestId: string };
};

function formatCurrency(value: number): string {
  return `${value >= 0 ? "+" : "-"}$${Math.abs(value).toFixed(2)}`;
}

function formatBreachTime(value: string | null | undefined): string {
  if (!value) {
    return "unknown time";
  }

  return new Date(value).toLocaleString();
}

function formatReplayPassLabel(value: { time: string; barIndex: number; equity: number } | null): string {
  if (!value) {
    return "Eval passed.";
  }

  return `Eval passed at ${formatBreachTime(value.time)} on bar ${value.barIndex + 1} with $${value.equity.toFixed(2)} equity.`;
}

function formatTradePnl(value: number): string {
  return `${value >= 0 ? "+" : ""}$${value.toFixed(2)}`;
}

function formatTicks(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }
  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}t`;
}

function markerTimeFromIso(value: string): number {
  return Math.floor(new Date(value).getTime() / 1000);
}

function createReplayAction(
  type: ReplayAction["type"],
  barIndex: number,
  fields: Partial<Pick<ReplayAction, "price" | "stopPrice" | "targetPrice" | "orderId" | "bracketRole">> = {},
): ReplayAction {
  return {
    id: `${type}_${barIndex}_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
    type,
    barIndex,
    createdAt: Date.now(),
    ...fields,
  };
}

type PropEvalAccountState = "breached" | "passed" | "needs_more_days" | "in_progress" | "inconclusive";

function propEvalTone(state: PropEvalAccountState): string {
  if (state === "breached") {
    return "border-red-700 bg-red-950";
  }

  if (state === "passed") {
    return "border-green-600 bg-green-950/60";
  }

  if (state === "needs_more_days" || state === "inconclusive") {
    return "border-amber-600/70 bg-amber-950/40";
  }

  return "border-green-700/60 bg-green-950/50";
}

function formatUsd(value: number): string {
  const sign = value < 0 ? "-" : "";
  return `${sign}$${Math.abs(value).toFixed(0)}`;
}

function formatPct(value: number, digits = 2): string {
  return `${(value * 100).toFixed(digits)}%`;
}

function formatProgressPct(value: number): string {
  if (!Number.isFinite(value)) {
    return "0.0%";
  }

  return `${(Math.min(Math.max(value, 0), 1) * 100).toFixed(1)}%`;
}

type ReplayBreachInfo = {
  rule: "daily_loss" | "drawdown";
  label: string;
  time: string | null;
  equity: number | null;
};

function getReplayBreachInfo(evaluation: PropFirmEvaluation | null | undefined): ReplayBreachInfo | null {
  if (!evaluation) {
    return null;
  }

  const details = evaluation.details as Record<string, unknown>;
  const firstRule = typeof details.first_breach_rule === "string" ? details.first_breach_rule : null;
  const dailyLossTime = typeof details.daily_loss_breach_time === "string" ? details.daily_loss_breach_time : null;
  const dailyLossEquity =
    typeof details.daily_loss_breach_equity === "number" ? details.daily_loss_breach_equity : null;
  const drawdownTime = typeof details.drawdown_breach_time === "string" ? details.drawdown_breach_time : null;
  const drawdownEquity =
    typeof details.drawdown_breach_equity === "number" ? details.drawdown_breach_equity : null;

  if (evaluation.daily_loss_breached && (firstRule === "daily_loss" || !evaluation.drawdown_breached)) {
    return {
      rule: "daily_loss",
      label: "Daily loss limit breached",
      time: dailyLossTime,
      equity: dailyLossEquity,
    };
  }

  if (evaluation.drawdown_breached || firstRule === "drawdown") {
    return {
      rule: "drawdown",
      label: "Max drawdown breached",
      time: drawdownTime,
      equity: drawdownEquity,
    };
  }

  return null;
}

function clampProgress(value: number): number {
  if (!Number.isFinite(value)) {
    return 0;
  }

  return Math.min(Math.max(value, 0), 1);
}

function PropEvalProgressRow(props: {
  label: string;
  value: string;
  detail: string;
  progress: number;
  tone?: "good" | "warn" | "bad" | "default";
}) {
  const tone = () => props.tone ?? "default";
  const fillClass = () => {
    if (tone() === "good") return "bg-green-400";
    if (tone() === "warn") return "bg-amber-300";
    if (tone() === "bad") return "bg-red-400";
    return "bg-stone-300";
  };

  return (
    <li class="space-y-1.5">
      <div class="flex items-start justify-between gap-3">
        <div>
          <span class="block text-stone-400">{props.label}</span>
          <span class="block text-xs text-stone-500">{props.detail}</span>
        </div>
        <span class="app-data text-right text-stone-200">{props.value}</span>
      </div>
      <div class="h-1.5 overflow-hidden rounded-full bg-stone-900">
        <div
          class={`h-full rounded-full ${fillClass()}`}
          style={{ width: `${clampProgress(props.progress) * 100}%` }}
        />
      </div>
    </li>
  );
}

function findPresetByPropFirm(presets: PropFirmRules[], propFirm: string): PropFirmRules | null {
  const cleanedFirm = propFirm.trim().toLowerCase();
  if (!cleanedFirm) {
    return null;
  }

  return presets.find((preset) => preset.name.toLowerCase().includes(cleanedFirm)) ?? null;
}

function findInterval(value: string): Interval {
  return (
    BACKTEST_INTERVALS.find(
      (interval) =>
        interval.value === value || getBackendInterval(interval).toLowerCase() === value.toLowerCase(),
    ) ?? BACKTEST_INTERVALS.find((interval) => interval.value === "15m")!
  );
}

function defaultSessionName(config: ReplayLaunchConfig): string {
  const range =
    config.startDate || config.endDate
      ? `${config.startDate || "earliest"} to ${config.endDate || "latest"}`
      : "full range";
  const sourceLabel = config.sourceBacktest
    ? ` vs ${config.sourceBacktest.backtest_id.slice(0, 8)}`
    : "";
  return `${config.symbol.symbol} ${config.interval.label} replay${sourceLabel} (${range})`;
}

function formatDailyLossLimit(limit: number | null | undefined): string {
  if (limit == null || limit === 0) {
    return "Off";
  }

  return `${Number((limit * 100).toFixed(2))}%`;
}

function buildSourceBacktest(backtest: BacktestResult): ReplaySessionSourceBacktest {
  return {
    backtest_id: backtest.backtest_id,
    symbol: backtest.symbol ?? backtest.replay_context?.symbol ?? undefined,
    interval: backtest.replay_context?.interval ?? undefined,
    start_date: backtest.replay_context?.start_date ?? undefined,
    end_date: backtest.replay_context?.end_date ?? undefined,
    strategy_type: backtest.strategy.type,
  };
}

function resolveReplaySymbolInfo(args: {
  symbol: string;
  loadedSymbols?: SymbolInfo[];
  startDate?: string;
  endDate?: string;
}): SymbolInfo {
  const matched = args.loadedSymbols?.find((item) => item.symbol === args.symbol);
  if (matched) {
    return matched;
  }

  return {
    symbol: args.symbol,
    full_name: `${args.symbol} saved source`,
    exchange: "Saved",
    tick_size: 0.25,
    tick_value: tickValueBySymbol[args.symbol] ?? 1,
    rows: 0,
    start_date: args.startDate ?? "",
    end_date: args.endDate ?? "",
  };
}

function PropEvalPanel(props: {
  title: string;
  evaluation: PropFirmEvaluation;
  children?: JSX.Element;
}) {
  const breached = () =>
    props.evaluation.daily_loss_breached || props.evaluation.drawdown_breached;
  const minTradingDaysPassed = () => props.evaluation.min_trading_days_passed ?? true;

  const details = () => props.evaluation.details as Record<string, unknown>;
  const profitPct = () => Number(details().actual_profit_pct ?? 0);
  const profitTargetPct = () => Number(details().profit_target_pct ?? 0);
  const drawdownPct = () => Number(details().actual_drawdown_pct ?? 0);
  const drawdownLimitPct = () => Number(details().max_drawdown_limit_pct ?? 0);
  const accountSize = () => Number(details().account_size ?? 0);
  const profitUsd = () => accountSize() * profitPct();
  const profitTargetUsd = () => accountSize() * profitTargetPct();
  const profitProgress = () =>
    profitTargetPct() > 0 ? profitPct() / profitTargetPct() : props.evaluation.profit_target_hit ? 1 : 0;
  const bestDayPct = () => Number(details().best_day_profit_pct ?? 0);
  const consistencyThreshold = () => {
    const value = details().consistency_threshold;
    return typeof value === "number" ? value : null;
  };
  const dailyPnls = () => details().daily_pnls as Record<string, number> | undefined;
  const bestDayUsd = () => {
    const values = Object.values(dailyPnls() ?? {}).filter((value) => Number.isFinite(value));
    return values.length > 0 ? Math.max(...values) : 0;
  };
  const consistencyTargetProfitUsd = () => {
    const threshold = consistencyThreshold();
    if (!threshold || bestDayUsd() <= 0) {
      return 0;
    }

    return bestDayUsd() / threshold;
  };
  const consistencyProgress = () => {
    if (!consistencyThreshold()) {
      return props.evaluation.consistency_passed ? 1 : 0;
    }
    if (props.evaluation.consistency_passed) {
      return 1;
    }
    const targetProfit = consistencyTargetProfitUsd();
    return targetProfit > 0 ? profitUsd() / targetProfit : 0;
  };
  const consistencyDetail = () => {
    const threshold = consistencyThreshold();
    if (!threshold) {
      return "Consistency rule is missing a threshold.";
    }

    if (props.evaluation.consistency_passed) {
      return `Best day is inside the ${formatPct(threshold, 0)} cap.`;
    }

    const targetProfit = consistencyTargetProfitUsd();
    const needed = Math.max(0, targetProfit - profitUsd());
    return targetProfit > 0
      ? `Need about ${formatUsd(needed)} more outside the best day.`
      : `Best day needs to stay under ${formatPct(threshold, 0)} of total profit.`;
  };
  const tradingDaysCompleted = () => Number(details().trading_days_completed ?? 0);
  const tradingDaysRequired = () => {
    const value = details().min_trading_days_required;
    return typeof value === "number" ? value : null;
  };
  const tradingDaysProgress = () => {
    const required = tradingDaysRequired();
    return required ? tradingDaysCompleted() / required : 1;
  };
  const accountState = (): PropEvalAccountState => {
    if (breached()) {
      return "breached";
    }
    if (evaluationStatus(props.evaluation) === "Inconclusive") return "inconclusive";
    if (props.evaluation.passed) {
      return "passed";
    }
    if (props.evaluation.profit_target_hit && (!props.evaluation.consistency_passed || !minTradingDaysPassed())) {
      return "needs_more_days";
    }
    return "in_progress";
  };
  const stateLabel = () => {
    if (accountState() === "breached") return "Breached";
    if (accountState() === "passed") return "Passed";
    if (accountState() === "inconclusive") return "Inconclusive";
    if (accountState() === "needs_more_days") return "Needs More Days";
    return "Account Alive";
  };
  const stateDetail = () => {
    if (accountState() === "breached") {
      return "A hard risk rule tripped, so this account should stop here.";
    }
    if (accountState() === "passed") {
      return "Profit target, consistency, min days, and risk rules are all clean.";
    }
    if (accountState() === "inconclusive") return evidenceSummary(props.evaluation);
    if (accountState() === "needs_more_days") {
      return "The account is still valid. Save it and keep trading until consistency and min days line up.";
    }
    return "No hard breach yet. Keep building this same account toward the full eval.";
  };

  return (
    <div class={`rounded-lg border p-4 ${propEvalTone(accountState())}`}>
      <div class="mb-2 flex items-center gap-2">
        {accountState() === "breached" ? (
          <CircleX size={18} class="text-red-400" />
        ) : accountState() === "needs_more_days" || accountState() === "inconclusive" ? (
          <TriangleAlert size={18} class="text-amber-300" />
        ) : (
          <CircleCheck size={18} class="text-green-400" />
        )}
        <div>
          <p class="font-semibold">
            {props.title}: {stateLabel()}
          </p>
          <p class="text-xs text-stone-400">{stateDetail()}</p>
          <Show when={accountState() !== "inconclusive" && evidenceSummary(props.evaluation)}>{(message) => <p class="text-xs text-amber-300">{message()}</p>}</Show>
        </div>
      </div>

      <ul class="mt-3 space-y-3 text-sm text-stone-300">
        <PropEvalProgressRow
          label="Profit target"
          value={`${formatUsd(profitUsd())} / ${formatUsd(profitTargetUsd())}`}
          detail={`${formatProgressPct(profitProgress())} reached`}
          progress={profitProgress()}
          tone={props.evaluation.profit_target_hit ? "good" : "default"}
        />
        <PropEvalProgressRow
          label="Consistency"
          value={
            consistencyThreshold()
              ? `${formatPct(bestDayPct())} / ${formatPct(consistencyThreshold()!, 0)}`
              : "Off"
          }
          detail={consistencyDetail()}
          progress={consistencyProgress()}
          tone={
            consistencyThreshold() === null || props.evaluation.consistency_passed
              ? "good"
              : accountState() === "needs_more_days"
                ? "warn"
                : "default"
          }
        />
        <PropEvalProgressRow
          label="Trading days"
          value={
            tradingDaysRequired()
              ? `${tradingDaysCompleted()} / ${tradingDaysRequired()}`
              : `${tradingDaysCompleted()} day${tradingDaysCompleted() === 1 ? "" : "s"}`
          }
          detail={
            tradingDaysRequired()
              ? minTradingDaysPassed()
                ? "Minimum trading-day rule is satisfied."
                : "Keep the same saved account going on another trading day."
              : "No minimum trading-day rule on this account."
          }
          progress={tradingDaysProgress()}
          tone={minTradingDaysPassed() ? "good" : "warn"}
        />
        <PropEvalProgressRow
          label="Drawdown used"
          value={accountState() === "inconclusive" ? "Unverified" : `${formatPct(drawdownPct())} / ${formatPct(drawdownLimitPct(), 0)}`}
          detail={
            props.evaluation.drawdown_breached
              ? "Max drawdown breached."
              : accountState() === "inconclusive"
                ? "The available bars cannot verify drawdown."
              : `${formatProgressPct(drawdownLimitPct() > 0 ? drawdownPct() / drawdownLimitPct() : 0)} of drawdown limit used.`
          }
          progress={accountState() === "inconclusive" ? 0 : drawdownLimitPct() > 0 ? drawdownPct() / drawdownLimitPct() : 0}
          tone={props.evaluation.drawdown_breached ? "bad" : accountState() === "inconclusive" ? "warn" : "good"}
        />
      </ul>

      <Show when={breached()}>
        <ul class="mt-2 space-y-1 text-sm text-red-300">
          <Show when={props.evaluation.daily_loss_breached}>
            <li class="flex items-center gap-1.5">
              <TriangleAlert size={13} /> Daily loss limit breached
            </li>
          </Show>
          <Show when={props.evaluation.drawdown_breached}>
            <li class="flex items-center gap-1.5">
              <TriangleAlert size={13} /> Max drawdown breached
            </li>
          </Show>
        </ul>
      </Show>

      <Show when={props.children}>
        <div class="mt-4 border-t border-current/20 pt-3">{props.children}</div>
      </Show>
    </div>
  );
}

function ReplayStatCard(props: {
  label: string;
  value: string;
  tone?: "default" | "good" | "bad";
  caption?: JSX.Element;
  accessory?: JSX.Element;
  detail?: string;
}) {
  return (
    <div class="rounded-2xl border border-stone-800 bg-stone-950/70 px-4 py-4">
      <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
          <p class="text-xs uppercase tracking-[0.18em] text-stone-500">{props.label}</p>
          <p
            class={`mt-2 font-mono text-2xl font-semibold ${
              props.tone === "good"
                ? "text-green-300"
                : props.tone === "bad"
                  ? "text-red-300"
                  : "text-stone-100"
            }`}
          >
            {props.value}
          </p>
          <Show when={props.caption}>
            <div>{props.caption}</div>
          </Show>
        </div>

        <Show when={props.accessory}>
          <div class="mt-0.5 shrink-0">{props.accessory}</div>
        </Show>
      </div>

      <Show when={props.detail}>
        <p class="mt-2 text-xs text-stone-500">{props.detail}</p>
      </Show>
    </div>
  );
}

function ReplayWinRateDonut(props: {
  wins: number;
  losses: number;
  flats: number;
  total: number;
}) {
  const wins = Math.max(props.wins, 0);
  const losses = Math.max(props.losses, 0);
  const flats = Math.max(props.flats, 0);
  const total = Math.max(props.total, wins + losses + flats);
  const hasTrades = total > 0;
  const winStop = hasTrades ? wins / total : 0;
  const lossStop = hasTrades ? (wins + losses) / total : 0;
  const donutBackground = hasTrades
    ? `conic-gradient(
        rgba(74, 222, 128, 0.95) 0turn ${winStop}turn,
        rgba(248, 113, 113, 0.95) ${winStop}turn ${lossStop}turn,
        rgba(120, 113, 108, 0.75) ${lossStop}turn 1turn
      )`
    : "conic-gradient(rgba(120, 113, 108, 0.55) 0turn 1turn)";
  const donutLabel = hasTrades
    ? `${wins} winning trades, ${losses} losing trades${flats > 0 ? `, ${flats} flat trades` : ""}`
    : "No closed trades yet";

  return (
    <div
      class="relative h-14 w-14 rounded-full border border-stone-700/80 bg-stone-900/80 p-[5px] shadow-[inset_0_1px_0_rgba(255,255,255,0.05)]"
      role="img"
      aria-label={donutLabel}
    >
      <div class="h-full w-full rounded-full" style={{ background: donutBackground }} />
      <div class="absolute inset-[13px] rounded-full border border-stone-800 bg-stone-950/95 shadow-[inset_0_1px_0_rgba(255,255,255,0.04)]" />
    </div>
  );
}

function ReplayAccordionSection(props: {
  index: string;
  title: string;
  subtitle?: string;
  meta?: JSX.Element;
  icon?: JSX.Element;
  open: boolean;
  onToggle: () => void;
  children?: JSX.Element;
}) {
  return (
    <section class="app-panel app-panel-section self-start space-y-4">
      <button
        type="button"
        class="flex w-full items-start justify-between gap-4 rounded-2xl border border-stone-800/80 bg-stone-950/55 px-4 py-3 text-left transition-colors hover:border-stone-700 hover:bg-stone-950/80"
        aria-expanded={props.open}
        aria-label={`${props.open ? "Collapse" : "Expand"} ${props.title.toLowerCase()} section`}
        onClick={props.onToggle}
      >
        <div class="flex items-start gap-3">
          <Show when={props.icon}>
            <span class="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-stone-800 bg-stone-900/60 text-stone-200">
              {props.icon}
            </span>
          </Show>
          <div class="space-y-1">
            <p class="text-sm font-semibold text-stone-100">
              {props.index}. {props.title}
            </p>
            <Show when={props.subtitle}>
              <p class="text-xs text-stone-400">{props.subtitle}</p>
            </Show>
          </div>
        </div>

        <div class="flex items-center gap-2">
          <Show when={props.meta}>
            <span class="inline-flex items-center gap-1.5 rounded-full border border-stone-800 bg-stone-900 px-2.5 py-1 text-[11px] uppercase tracking-[0.16em] text-stone-400">
              {props.meta}
            </span>
          </Show>
          {props.open ? (
            <ChevronDown size={16} class="mt-1 shrink-0 text-stone-500" />
          ) : (
            <ChevronRight size={16} class="mt-1 shrink-0 text-stone-500" />
          )}
        </div>
      </button>

      <Show when={props.open}>
        <div class="space-y-4">{props.children}</div>
      </Show>
    </section>
  );
}

export default function ReplayLabPage() {
  const params = useParams<{ id?: string }>();
  const [searchParams] = useSearchParams<{ backtestId?: string; workspaceId?: string; symbol?: string; interval?: string; start?: string; end?: string }>();
  const navigate = useNavigate();
  const workspaceContext = createMemo(() => loadActiveWorkspaceContext(searchParams.workspaceId));
  const [symbols] = createResource(fetchSymbols);
  const [presets] = createResource(fetchPropPresets);
  const [savedSession] = createResource(() => params.id, fetchReplaySession);
  const sourceBacktestId = createMemo(() =>
    params.id ? null : searchParams.backtestId?.trim() || null,
  );
  const [sourceBacktest] = createResource(sourceBacktestId, fetchBacktest);

  const defaultInterval = BACKTEST_INTERVALS.find((interval) => interval.value === "15m")!;
  const [sessionId, setSessionId] = createSignal<string | null>(params.id ?? null);
  const [sessionName, setSessionName] = createSignal("");
  const [symbol, setSymbol] = createSignal<SymbolInfo | null>(null);
  const [interval, setInterval] = createSignal(defaultInterval);
  const [preset, setPreset] = createSignal<PropFirmRules | null>(null);
  const [startDate, setStartDate] = createSignal("");
  const [endDate, setEndDate] = createSignal("");
  const [positionSize, setPositionSize] = createSignal(1);
  const [sizingMode, setSizingMode] = createSignal<ReplaySizingMode>("fixed");
  const [riskPerTradePct, setRiskPerTradePct] = createSignal(1);
  const [maxPositionSize, setMaxPositionSize] = createSignal("");
  const [stopBasis, setStopBasis] = createSignal<"none" | "ticks" | "atr">("none");
  const [stopValue, setStopValue] = createSignal("8");
  const [atrPeriod, setAtrPeriod] = createSignal(14);
  const hydrateSizingControls = (config: Pick<ReplayLaunchConfig,
    "sizingMode" | "riskPerTradePct" | "maxPositionSize" | "stopLossTicks" | "stopLossAtr" | "atrPeriod"
  >) => {
    setSizingMode(config.sizingMode);
    setRiskPerTradePct(config.riskPerTradePct ?? 1);
    setMaxPositionSize(config.maxPositionSize == null ? "" : String(config.maxPositionSize));
    setStopBasis(config.stopLossTicks != null ? "ticks" : config.stopLossAtr != null ? "atr" : "none");
    setStopValue(String(config.stopLossTicks ?? config.stopLossAtr ?? 8));
    setAtrPeriod(config.atrPeriod);
  };
  const [bannerError, setBannerError] = createSignal<string | null>(null);
  const [bannerNotice, setBannerNotice] = createSignal<string | null>(null);
  const [workspaceSeedNotice, setWorkspaceSeedNotice] = createSignal<string | null>(null);
  const [launchConfig, setLaunchConfig] = createSignal<ReplayLaunchConfig | null>(null);
  const [isSaving, setIsSaving] = createSignal(false);
  const [setupExpanded, setSetupExpanded] = createSignal(true);
  const [rulesExpanded, setRulesExpanded] = createSignal(true);

  const [isReplayActive, setIsReplayActive] = createSignal(false);
  const [reviewSnapshot, setReviewSnapshot] = createSignal<ReplaySnapshot | null>(null);
  const isReviewMode = () => reviewSnapshot() !== null;
  const [autoPauseOnPass, setAutoPauseOnPass] = createSignal(true);
  const [speed, setSpeed] = createSignal(8);
  const [currentIndex, setCurrentIndex] = createSignal(0);
  const [replayActions, setReplayActions] = createSignal<ReplayAction[]>([]);
  const [bracketStopPrice, setBracketStopPrice] = createSignal("");
  const [bracketTargetPrice, setBracketTargetPrice] = createSignal("");
  const [indicatorSettings, setIndicatorSettings] = createSignal(
    defaultPriceChartIndicatorSettings(),
  );

  let hydratedSessionId: string | null = null;
  let hydratedSourceBacktestId: string | null = null;

  const [candles] = createResource(launchConfig, async (config) =>
    config.candleSource.kind === "backtest"
      ? fetchBacktestCandles(config.candleSource.backtestId, SESSION_LIMIT)
      : fetchCandles({
          symbol: config.symbol.symbol,
          interval: getBackendInterval(config.interval),
          startDate: config.startDate,
          endDate: config.endDate,
          limit: SESSION_LIMIT,
        }),
  );

  createEffect(() => {
    const loadedSymbols = symbols();
    if (!symbol() && loadedSymbols && loadedSymbols.length > 0) {
      setSymbol(loadedSymbols[0]);
    }
  });

  createEffect(() => {
    const loadedPresets = presets();
    if (!preset() && loadedPresets && loadedPresets.length > 0) {
      setPreset(loadedPresets[0]);
    }
  });

  let seededStandaloneDefaults = false;
  createEffect(() => {
    if (
      seededStandaloneDefaults ||
      params.id ||
      sourceBacktestId() ||
      sourceBacktest() ||
      launchConfig()
    ) {
      return;
    }

    const loadedSymbols = symbols();
    const loadedPresets = presets();
    if (!loadedSymbols || loadedSymbols.length === 0 || !loadedPresets || loadedPresets.length === 0) {
      return;
    }

    seededStandaloneDefaults = true;
    const context = workspaceContext();
    if (!context) {
      return;
    }

    const chartLaunch = Boolean(searchParams.workspaceId && searchParams.symbol && searchParams.interval);
    const query = chartLaunch ? {
      mode: "historical" as const, symbol: searchParams.symbol, interval: searchParams.interval,
      startDate: searchParams.start, endDate: searchParams.end,
    } : context.query;
    const preferredSymbol = query?.symbol
      ? loadedSymbols.find((candidate) => candidate.symbol === query.symbol)
      : null;
    const preferredInterval = BACKTEST_INTERVALS.find((item) => item.value === query?.interval || getBackendInterval(item) === query?.interval);
    if (chartLaunch && (!preferredSymbol || !preferredInterval)) {
      setBannerError("This chart’s market or interval is unavailable in Replay Lab. Choose an available market to start another replay.");
      return;
    }
    const preferredPreset = context.accountProfile.propFirm
      ? findPresetByPropFirm(loadedPresets, context.accountProfile.propFirm)
      : null;

    batch(() => {
      if (preferredSymbol) {
        setSymbol(preferredSymbol);
      }
      if (preferredInterval) {
        setInterval(preferredInterval);
      }
      if (query?.mode === "historical") {
        setStartDate(query.startDate ?? "");
        setEndDate(query.endDate ?? "");
      }
      if (preferredPreset) {
        setPreset(preferredPreset);
      }
      if (preferredSymbol || preferredInterval || preferredPreset || query?.mode === "historical") {
        setWorkspaceSeedNotice(chartLaunch ? `Replay window from ${context.workspaceName}.` : `Seeded setup defaults from ${context.workspaceName}.`);
      }
    });
  });

  createEffect(() => {
    const existing = savedSession();
    const loadedSymbols = symbols() ?? [];
    if (!existing || hydratedSessionId === existing.replay_session_id) {
      return;
    }

    const matchedSymbol = resolveReplaySymbolInfo({
      symbol: existing.symbol,
      loadedSymbols,
      startDate: existing.start_date ?? undefined,
      endDate: existing.end_date ?? undefined,
    });
    const resolvedInterval = findInterval(existing.interval);
    const sourceBacktest = existing.source_backtest;
    const executionDefaults = defaultExecutionConfigForSymbol(existing.symbol);
    const savedSizing = {
      sizingMode: existing.sizing_mode ?? "fixed",
      riskPerTradePct: existing.risk_per_trade_pct,
      maxPositionSize: existing.max_position_size,
      stopLossTicks: existing.stop_loss_ticks,
      stopLossAtr: existing.stop_loss_atr,
      atrPeriod: existing.atr_period ?? 14,
    };

    hydratedSessionId = existing.replay_session_id;
    batch(() => {
      setSessionId(existing.replay_session_id);
      setSessionName(existing.name);
      setSymbol(matchedSymbol ?? null);
      setInterval(resolvedInterval);
      setPreset(existing.prop_firm_rules);
      setStartDate(existing.start_date ?? "");
      setEndDate(existing.end_date ?? "");
      setPositionSize(existing.position_size ?? 1);
      hydrateSizingControls(savedSizing);
      setSpeed(8);
      setIsReplayActive(false);
      setReviewSnapshot(restoreReplayReview(existing));
      setCurrentIndex(existing.current_bar_index);
      setReplayActions(
        existing.actions.map((action) => ({
          id: action.id,
          type: action.type,
          barIndex: action.bar_index,
          createdAt: action.created_at,
          price: action.price,
          stopPrice: action.stop_price,
          targetPrice: action.target_price,
          orderId: action.order_id,
          bracketRole: action.bracket_role,
        })),
      );
      setLaunchConfig({
        mode: sourceBacktest?.backtest_id ? "backtest" : "standalone",
        symbol: matchedSymbol,
        interval: resolvedInterval,
        propFirmRules: existing.prop_firm_rules,
        startDate: existing.start_date ?? undefined,
        endDate: existing.end_date ?? undefined,
        commission: existing.commission,
        tickValue: existing.tick_value,
        tickSize: existing.tick_size ?? matchedSymbol.tick_size ?? 0.25,
        positionSize: existing.position_size ?? 1,
        ...savedSizing,
        spreadTicks: existing.spread_ticks ?? executionDefaults.spreadTicks,
        volatileBarThresholdTicks:
          existing.volatile_bar_threshold_ticks ?? 0,
        volatileBarExtraTicks:
          existing.volatile_bar_extra_ticks ?? 0,
        restingFillMode: normalizeRestingFillMode(existing.resting_fill_mode),
        sourceBacktest,
        candleSource: sourceBacktest?.backtest_id
          ? { kind: "backtest", backtestId: sourceBacktest.backtest_id }
          : { kind: "db" },
      });
      setBannerError(null);
      setBannerNotice(`Loaded saved session "${existing.name}".`);
    });
  });

  createEffect(() => {
    const source = sourceBacktest();
    if (!source || params.id || hydratedSourceBacktestId === source.backtest_id) {
      return;
    }

    const replaySymbol = source.symbol || source.replay_context?.symbol;
    if (!replaySymbol) {
      setBannerError("This saved backtest is missing symbol context, so it can't launch a sim yet.");
      return;
    }

    hydratedSourceBacktestId = source.backtest_id;
    const resolvedInterval = findInterval(source.replay_context?.interval ?? "15min");
    const start = source.replay_context?.start_date ?? undefined;
    const end = source.replay_context?.end_date ?? undefined;
    const resolvedSymbol = resolveReplaySymbolInfo({
      symbol: replaySymbol,
      loadedSymbols: symbols() ?? [],
      startDate: start,
      endDate: end,
    });
    const sourceMeta = buildSourceBacktest(source);
    const commission = source.run_config?.commission ?? 5;
    const sourceTickSize = source.run_config?.tick_size ?? resolvedSymbol.tick_size ?? 0.25;
    const tickValue = source.run_config?.tick_value != null
      ? source.run_config.tick_value / sourceTickSize
      : tickValueBySymbol[replaySymbol] ?? resolvedSymbol.tick_value ?? 1;
    const sourcePositionSize = Math.max(
      1,
      Math.floor(source.run_config?.position_size ?? 1),
    );
    const executionDefaults = defaultExecutionConfigForSymbol(replaySymbol);
    const sourceSizing = {
      sizingMode: source.run_config?.sizing_mode ?? "fixed",
      riskPerTradePct: source.run_config?.risk_per_trade_pct,
      maxPositionSize: source.run_config?.max_position_size,
      stopLossTicks: source.run_config?.stop_loss_ticks,
      stopLossAtr: source.run_config?.stop_loss_atr,
      atrPeriod: Number(source.strategy.params.atr_period) || 14,
    };

    batch(() => {
      setSessionId(null);
      setSessionName((previous) =>
        previous ||
        defaultSessionName({
          mode: "backtest",
          symbol: resolvedSymbol,
          interval: resolvedInterval,
          propFirmRules: source.prop_firm_rules,
          startDate: start,
          endDate: end,
          commission,
          tickValue,
          tickSize: sourceTickSize,
          positionSize: sourcePositionSize,
          ...sourceSizing,
          spreadTicks: executionDefaults.spreadTicks,
          volatileBarThresholdTicks: executionDefaults.volatileBarThresholdTicks,
          volatileBarExtraTicks: executionDefaults.volatileBarExtraTicks,
          restingFillMode: executionDefaults.restingFillMode,
          sourceBacktest: sourceMeta,
          candleSource: { kind: "backtest", backtestId: source.backtest_id },
        }),
      );
      setSymbol(resolvedSymbol);
      setInterval(resolvedInterval);
      setPreset(source.prop_firm_rules);
      setPositionSize(sourcePositionSize);
      hydrateSizingControls(sourceSizing);
      setStartDate(start ?? "");
      setEndDate(end ?? "");
      setIsReplayActive(false);
      setReviewSnapshot(null);
      setSpeed(8);
      setCurrentIndex(0);
      setReplayActions([]);
      setLaunchConfig({
        mode: "backtest",
        symbol: resolvedSymbol,
        interval: resolvedInterval,
        propFirmRules: source.prop_firm_rules,
        startDate: start,
        endDate: end,
        commission,
        tickValue,
        tickSize: sourceTickSize,
        positionSize: sourcePositionSize,
        ...sourceSizing,
        spreadTicks: executionDefaults.spreadTicks,
        volatileBarThresholdTicks: executionDefaults.volatileBarThresholdTicks,
        volatileBarExtraTicks: executionDefaults.volatileBarExtraTicks,
        restingFillMode: executionDefaults.restingFillMode,
        sourceBacktest: sourceMeta,
        candleSource: { kind: "backtest", backtestId: source.backtest_id },
      });
      setBannerError(null);
      setBannerNotice(`Loaded backtest "${source.backtest_id.slice(0, 8)}" into simulated-live mode.`);
    });
  });

  createEffect(() => {
    const candleList = candles();
    if (!isReplayActive() || !candleList || candleList.length === 0) {
      return;
    }

    const intervalMs = Math.max(50, Math.round(1000 / speed()));
    const timer = window.setInterval(() => {
      setCurrentIndex((previous) => {
        const capped = clampReplayIndex(previous, candleList.length);
        if (capped >= candleList.length - 1) {
          setIsReplayActive(false);
          return candleList.length - 1;
        }
        return capped + 1;
      });
    }, intervalMs);

    onCleanup(() => window.clearInterval(timer));
  });

  const totalBars = createMemo(() => candles()?.length ?? 0);
  const replayIndex = createMemo(() => clampReplayIndex(currentIndex(), totalBars()));
  const replayProgress = createMemo(() => getReplayProgress(replayIndex(), totalBars()));
  const currentCandle = createMemo<Candle | undefined>(() => candles()?.[replayIndex()]);
  const hasLaunch = createMemo(() => !!launchConfig());

  createEffect(() => {
    if (!hasLaunch()) {
      return;
    }

    setSetupExpanded(false);
    setRulesExpanded(false);
  });

  const replayTradeEntryIndices = createMemo(() =>
    Array.from(
      new Set(
        replayActions()
          .filter((action) =>
            ["buy", "sell", "lift_ask", "hit_bid", "join_bid", "join_ask"].includes(action.type),
          )
          .map((action) => action.barIndex)
          .sort((a, b) => a - b),
      ),
    ),
  );

  const replaySession = createMemo(() => {
    const config = launchConfig();
    const candleList = candles();
    if (!config || !candleList || candleList.length === 0) {
      return null;
    }

    return simulateReplaySession({
      candles: candleList,
      currentIndex: replayIndex(),
      actions: replayActions(),
      initialBalance: config.propFirmRules.account_size,
      commission: config.commission,
      tickValue: config.tickValue,
      tickSize: config.tickSize,
      positionSize: config.positionSize,
      sizingMode: config.sizingMode,
      riskPerTradePct: config.riskPerTradePct,
      maxPositionSize: config.maxPositionSize,
      stopLossTicks: config.stopLossTicks,
      stopLossAtr: config.stopLossAtr,
      atrPeriod: config.atrPeriod,
      spreadTicks: config.spreadTicks,
      volatileBarThresholdTicks: config.volatileBarThresholdTicks,
      volatileBarExtraTicks: config.volatileBarExtraTicks,
      restingFillMode: config.restingFillMode,
      propFirmRules: config.propFirmRules,
      symbol: config.symbol.symbol,
      interval: getBackendInterval(config.interval),
    });
  });
  const replayEquityGuideLines = createMemo(() => {
    const rules = launchConfig()?.propFirmRules;
    if (!rules) return [];

    const accountSize = rules.account_size;
    return [
      { value: accountSize, title: "Start", color: "#8f8f94" },
      {
        value: accountSize * (1 + rules.profit_target),
        title: "Target",
        color: "#4ade80",
      },
      {
        value: accountSize * (1 - rules.max_drawdown),
        title: "DD floor",
        color: "#f87171",
      },
    ];
  });
  const activeOrders = createMemo(() => replaySession()?.activeOrders ?? []);
  const replayPass = createMemo(() => replaySession()?.firstPass ?? null);
  const replayBreach = createMemo(() => getReplayBreachInfo(replaySession()?.propEvaluation ?? null));
  const isAccountBreached = createMemo(() => !!replayBreach());

  const isSessionComplete = createMemo(() => {
    const session = replaySession();
    return totalBars() > 0 && replayIndex() >= totalBars() - 1 && !session?.position;
  });

  const replayStatus = createMemo(() =>
    getReplaySessionStatus({
      hasLaunch: hasLaunch(),
      isPlaying: isReplayActive(),
      isComplete: isSessionComplete(),
      isReviewMode: isReviewMode(),
      isBreached: isAccountBreached(),
    }),
  );

  const canEditSetup = createMemo(() => !hasLaunch());
  const canUnlockReview = createMemo(() => (isSessionComplete() || isAccountBreached()) && !isReviewMode());
  const canSeek = createMemo(() => isReviewMode());
  const canStartPlayback = createMemo(
    () => !isReviewMode() && !isAccountBreached() && replayIndex() < totalBars() - 1,
  );
  const canStepBack = createMemo(
    () => isReviewMode() && !isReplayActive() && replayIndex() > 0,
  );
  const canStepForward = createMemo(
    () => !isReplayActive() && replayIndex() < totalBars() - 1 && (!isAccountBreached() || isReviewMode()),
  );
  const canJumpPrevTrade = createMemo(
    () =>
      isReviewMode() &&
      findJumpTarget(replayIndex(), replayTradeEntryIndices(), "prev") !== null,
  );
  const canJumpNextTrade = createMemo(
    () =>
      isReviewMode() &&
      findJumpTarget(replayIndex(), replayTradeEntryIndices(), "next") !== null,
  );
  const canPlaceEntries = createMemo(
    () =>
      !isReviewMode() &&
      !isAccountBreached() &&
      replayIndex() < totalBars() - 1 &&
      !replaySession()?.position &&
      activeOrders().length === 0,
  );
  const canRestExit = createMemo(
    () =>
      !isReviewMode() &&
      !isAccountBreached() &&
      replayIndex() < totalBars() - 1 &&
      !!replaySession()?.position &&
      activeOrders().length === 0,
  );
  const canAttachBracket = createMemo(
    () =>
      !isReviewMode() &&
      !isAccountBreached() &&
      replayIndex() < totalBars() - 1 &&
      !!replaySession()?.position &&
      activeOrders().length === 0,
  );
  const canExitPosition = createMemo(
    () => !!replaySession()?.position && !isReviewMode() && !isAccountBreached(),
  );
  const canCancelOrder = createMemo(
    () => activeOrders().length > 0 && !isReviewMode() && !isAccountBreached(),
  );
  const canReplaceOrder = createMemo(
    () => activeOrders().length === 1 && replayIndex() < totalBars() - 1 && !isReviewMode() && !isAccountBreached(),
  );
  const replayStatusDetail = createMemo(() => {
    if (isAccountBreached()) {
      const breach = replayBreach();
      const time = breach ? formatBreachTime(breach.time) : "unknown time";
      return `Breach hit at ${time}. Trading locked.`;
    }

    if (replayStatus() === "review") {
      return "Review-only. Full chart unlocked.";
    }

    if (replayStatus() === "completed") {
      return "Run complete. Review-only until restart.";
    }

    if (replayStatus() === "active") {
      return "Live tape. Forward bars hidden.";
    }

    if (replayStatus() === "paused") {
      return "Paused. Step, trade, save, or restart.";
    }

    return "Set range. Launch replay.";
  });

  const sessionSummary = createMemo(() => {
    const config = launchConfig();
    if (!config) {
      return [];
    }

    return [
      ["Session", sessionName() || defaultSessionName(config)],
      ["Source", config.sourceBacktest ? `Backtest ${config.sourceBacktest.backtest_id.slice(0, 8)}` : "Standalone"],
      ["Symbol", config.symbol.symbol],
      ["Interval", config.interval.label],
      ["Sizing", config.sizingMode === "risk_percent"
        ? `${config.riskPerTradePct}% risk${config.maxPositionSize ? ` · max ${config.maxPositionSize} contracts` : ""}`
        : `${config.positionSize} contracts`],
      [
        "Range",
        config.startDate || config.endDate
          ? `${config.startDate || "Earliest"} to ${config.endDate || "Latest"}`
          : "Full available range",
      ],
      ["Rules", config.propFirmRules.name],
      ["Progress", totalBars() === 0 ? "0 / 0" : `${replayIndex() + 1} / ${totalBars()}`],
    ] as [string, string][];
  });

  const replayMetrics = createMemo(() => {
    const config = launchConfig();
    const session = replaySession();
    if (!session || !config) {
      return [];
    }

    const wins = session.metrics.winning_trades;
    const losses = session.metrics.losing_trades;
    const totalTrades = session.metrics.total_trades;
    const flatTrades = Math.max(totalTrades - wins - losses, 0);

    return [
      {
        label: "Realized PnL",
        value: formatCurrency(session.realizedPnl),
        tone:
          session.realizedPnl > 0
            ? ("good" as const)
            : session.realizedPnl < 0
              ? ("bad" as const)
              : ("default" as const),
      },
      {
        label: "Total PnL",
        value: formatCurrency(session.totalPnl),
        tone:
          session.totalPnl > 0
            ? ("good" as const)
            : session.totalPnl < 0
              ? ("bad" as const)
              : ("default" as const),
      },
      {
        label: "Win Rate",
        value: `${(session.metrics.win_rate * 100).toFixed(1)}%`,
        donut: {
          wins,
          losses,
          flats: flatTrades,
          total: totalTrades,
        },
      },
      {
        label: "Trades",
        value: String(totalTrades),
      },
      {
        label: "Balance",
        value: `$${session.balance.toFixed(2)}`,
      },
      { label: "Average R", value: session.metrics.avg_r_multiple == null ? "—" : `${session.metrics.avg_r_multiple.toFixed(2)}R` },
      { label: "Total R", value: session.metrics.total_r == null ? "—" : `${session.metrics.total_r.toFixed(2)}R` },
      { label: "R Profit Factor", value: session.metrics.r_profit_factor == null ? "—" : session.metrics.r_profit_factor.toFixed(2) },
      { label: "Over Budget", value: String(session.metrics.risk_budget_exceeded_trades),
        tone: session.metrics.risk_budget_exceeded_trades > 0 ? ("bad" as const) : ("default" as const) },
    ];
  });

  const executionAnalytics = createMemo(() => {
    const config = launchConfig();
    const session = replaySession();
    const candleList = candles();
    if (!config || !session || !candleList) {
      return null;
    }

    return buildReplayExecutionAnalytics({
      candles: candleList,
      trades: session.trades,
      executionEvents: session.executionEvents,
      tickSize: config.tickSize,
      executionConfig: {
        tickSize: config.tickSize,
        spreadTicks: config.spreadTicks,
        volatileBarThresholdTicks: config.volatileBarThresholdTicks,
        volatileBarExtraTicks: config.volatileBarExtraTicks,
        restingFillMode: config.restingFillMode,
      },
    });
  });

  const currentTimeLabel = createMemo(() => {
    const candle = currentCandle();
    return candle ? formatCandleTime(candles() ?? [], Number(candle.time)) : "No candle";
  });

  const currentPriceLabel = createMemo(() => {
    const candle = currentCandle();
    return candle ? `$${candle.close.toFixed(2)}` : "No price";
  });

  const positionLabel = createMemo(() => {
    const session = replaySession();
    if (!session?.position) {
      return "Flat";
    }

    return `${formatTradeLabel(session.position.side, session.position.quantity)} from $${session.position.entry_price.toFixed(2)} (${formatCurrency(session.position.unrealized_pnl)})`;
  });

  const bidAskLabel = createMemo(() => {
    const quote = replaySession()?.currentQuote;
    if (!quote) {
      return "No book";
    }
    const volatilityTag = quote.is_volatile ? " volatile" : "";
    return `$${quote.bid.toFixed(2)} / $${quote.ask.toFixed(2)} (${quote.spread_ticks}-tick${volatilityTag})`;
  });

  const activeOrderLabel = createMemo(() => {
    const orders = activeOrders();
    if (orders.length === 0) {
      return "None";
    }
    return orders
      .map((order) => {
        const armed = order.first_touch_bar_index !== undefined ? " [armed]" : "";
        const replaceTag = order.replace_count ? ` [replace ${order.replace_count}]` : "";
        const quantity = order.quantity;
        const role =
          order.bracket_role === "target"
            ? "TARGET"
            : order.bracket_role === "stop"
              ? "STOP"
              : order.intent === "exit"
                ? "EXIT"
                : "ENTRY";
        const sizeTag = quantity ? ` ${formatTradeLabel(order.side, quantity)}` : ` ${order.side.toUpperCase()}`;
        return `${role}${sizeTag} @ $${order.price.toFixed(2)}${armed}${replaceTag}`;
      })
      .join(" | ");
  });

  const activeSourceBacktest = createMemo(
    () => launchConfig()?.sourceBacktest ?? savedSession()?.source_backtest ?? null,
  );

  const compareHref = createMemo(() => {
    if (!sessionId() || !activeSourceBacktest()?.backtest_id || !isReviewMode()) {
      return null;
    }

    return `/replay/${sessionId()}/compare`;
  });

  const workspaceIntent = createMemo<WorkspaceLaunchIntent | null>(() => {
    const config = launchConfig();
    if (!config) {
      return null;
    }

    return {
      source: sessionId() ? "replay-session" : "replay-lab",
      symbol: config.symbol.symbol,
      interval: getBackendInterval(config.interval),
      startDate: config.startDate,
      endDate: config.endDate,
    };
  });

  const chartMarkers = createMemo<PriceChartMarker[]>(() => {
    const session = replaySession();
    if (!session) {
      return [];
    }

    const markers: PriceChartMarker[] = [];

    for (const trade of session.trades) {
      markers.push({
        time: markerTimeFromIso(trade.entry_time),
        position: trade.side === "buy" ? "belowBar" : "aboveBar",
        color: trade.side === "buy" ? "#22c55e" : "#fb7185",
        shape: trade.side === "buy" ? "arrowUp" : "arrowDown",
        text: `${formatTradeLabel(trade.side, trade.quantity)} @ ${trade.entry_price.toFixed(2)}`,
      });

      if (trade.exit_time) {
        const exitColor = trade.pnl >= 0 ? "#22c55e" : "#fb7185";
        markers.push({
          time: markerTimeFromIso(trade.exit_time),
          position: trade.side === "buy" ? "aboveBar" : "belowBar",
          color: exitColor,
          shape: "square",
          text: `EXIT ${formatTradePnl(trade.pnl)}`,
        });
      }
    }

    const breach = replayBreach();
    if (breach?.time) {
      markers.push({
        time: markerTimeFromIso(breach.time),
        position: "inBar",
        color: "#f87171",
        shape: "square",
        text: breach.equity !== null ? `${breach.label} ${formatCurrency(breach.equity)}` : breach.label,
      });
    }

    if (session.position && currentCandle()) {
      markers.push({
        time: Number(currentCandle()!.time),
        position: session.position.side === "buy" ? "belowBar" : "aboveBar",
        color: session.position.side === "buy" ? "#34d399" : "#f43f5e",
        shape: "circle",
        text: `OPEN ${formatTradeLabel(session.position.side, session.position.quantity)} ${formatCurrency(session.position.unrealized_pnl)} / ${formatCurrency(session.totalPnl)}`,
      });
    }

    return markers;
  });

  const chartRestingOrders = createMemo<PriceChartRestingOrder[]>(() => {
    const orders = replaySession()?.activeOrders ?? [];
    return orders
      .filter((order) => order.bracket_role !== "stop" && order.bracket_role !== "target")
      .filter((order) => Number.isFinite(order.price))
      .map((order) => {
        const labelPrefix =
          order.intent === "exit" ? "EXIT" : order.side === "buy" ? "BUY" : "SELL";
        return {
          id: order.id,
          side: order.side,
          price: order.price,
          label: `${labelPrefix} ${order.price.toFixed(2)}`,
        };
      });
  });

  const chartBracket = createMemo<PriceChartBracket | null>(() => {
    const session = replaySession();
    const position = session?.position;
    if (!position) {
      return null;
    }

    const config = launchConfig();
    const tickSize = config?.tickSize ?? 0.25;
    const tickValue = config?.tickValue ?? 1;

    const orders = session?.activeOrders ?? [];
    const stopOrder = orders.find((order) => order.bracket_role === "stop");
    const targetOrder = orders.find((order) => order.bracket_role === "target");

    return {
      entryPrice: position.entry_price,
      side: position.side,
      quantity: position.quantity,
      tickSize,
      tickValue,
      referencePrice: session.currentQuote?.reference ?? position.current_price,
      stopPrice: stopOrder?.price ?? null,
      targetPrice: targetOrder?.price ?? null,
      onCommit: ({ stopPrice, targetPrice }) => {
        setBannerError(null);
        recordReplayAction("attach_bracket", {
          stopPrice: Number(stopPrice.toFixed(4)),
          targetPrice: Number(targetPrice.toFixed(4)),
        });
      },
      onCancel: (kind?: PriceChartBracketLeg) => {
        setBannerError(null);
        recordReplayAction("cancel", kind ? { bracketRole: kind } : {});
      },
    };
  });

  const canLaunch = createMemo(
    () =>
      !!symbol() &&
      !!preset() &&
      !symbols.loading &&
      !presets.loading &&
      !savedSession.loading,
  );

  const canSave = createMemo(
    () => !!launchConfig() && !!replaySession() && !candles.loading && !isSaving() && !isReplayActive(),
  );

  let announcedComplete = false;
  let announcedBreach = false;

  createEffect<{ passed: boolean } | undefined>((previous) => {
    const pass = replayPass();
    const passed = !!pass;

    if (passed && !previous?.passed) {
      setBannerError(null);
      setBannerNotice(
        autoPauseOnPass() && isReplayActive()
          ? `${formatReplayPassLabel(pass)} Replay auto-paused on the first passing bar.`
          : formatReplayPassLabel(pass),
      );

      if (autoPauseOnPass() && isReplayActive()) {
        setIsReplayActive(false);
      }
    }

    return { passed };
  });

  createEffect(() => {
    const breach = replayBreach();
    if (!breach) {
      announcedBreach = false;
      return;
    }

    if (!announcedBreach) {
      announcedBreach = true;
      setBannerError(
        `${breach.label} at ${formatBreachTime(breach.time)}. Trading is locked for this session.`,
      );
    }

    if (isReplayActive()) {
      setIsReplayActive(false);
    }
  });

  createEffect(() => {
    const complete = isSessionComplete();
    if (!complete) {
      announcedComplete = false;
      return;
    }

    if (announcedComplete) {
      return;
    }

    announcedComplete = true;
    setBannerNotice("Sim run finished. Unlock review mode whenever you want to inspect the whole session.");
  });

  const seekToIndex = (nextIndex: number) => {
    batch(() => {
      setIsReplayActive(false);
      setCurrentIndex(clampReplayIndex(nextIndex, totalBars()));
    });
  };

  const recordReplayAction = (
    type: ReplayAction["type"],
    fields: Partial<Pick<ReplayAction, "price" | "stopPrice" | "targetPrice" | "orderId" | "bracketRole">> = {},
  ) => {
    if (!candles() || totalBars() === 0 || isReviewMode()) {
      return;
    }

    if (isAccountBreached()) {
      const breach = replayBreach();
      setBannerError(
        breach
          ? `${breach.label} at ${formatBreachTime(breach.time)}. Trading is locked for this session.`
          : "Account breached. Trading is locked for this session.",
      );
      return;
    }

    if (
      ["lift_ask", "hit_bid", "join_bid", "join_ask", "rest_exit", "attach_bracket", "replace", "buy", "sell"].includes(type) &&
      replayIndex() >= totalBars() - 1
    ) {
      return;
    }

    setBannerNotice(null);
    setReplayActions((previous) => [...previous, createReplayAction(type, replayIndex(), fields)]);
  };

  const attachReplayBracket = () => {
    const stopPrice = Number(bracketStopPrice().trim());
    const targetPrice = Number(bracketTargetPrice().trim());
    if (!Number.isFinite(stopPrice) || stopPrice <= 0) {
      setBannerError("Bracket stop needs a real price.");
      return;
    }
    if (!Number.isFinite(targetPrice) || targetPrice <= 0) {
      setBannerError("Bracket target needs a real price.");
      return;
    }

    const session = replaySession();
    const quote = session?.currentQuote;
    const position = session?.position;
    if (!position || !quote) {
      setBannerError("Open a position first so the bracket has something to protect.");
      return;
    }

    if (position.side === "buy") {
      if (stopPrice >= quote.reference) {
        setBannerError("Long brackets need the stop below the current reference price.");
        return;
      }
      if (targetPrice <= quote.reference) {
        setBannerError("Long brackets need the target above the current reference price.");
        return;
      }
    } else {
      if (stopPrice <= quote.reference) {
        setBannerError("Short brackets need the stop above the current reference price.");
        return;
      }
      if (targetPrice >= quote.reference) {
        setBannerError("Short brackets need the target below the current reference price.");
        return;
      }
    }

    setBannerError(null);
    recordReplayAction("attach_bracket", {
      stopPrice: Number(stopPrice.toFixed(4)),
      targetPrice: Number(targetPrice.toFixed(4)),
    });
    setBracketStopPrice("");
    setBracketTargetPrice("");
  };

  const jumpToTrade = (direction: "next" | "prev") => {
    if (!isReviewMode()) {
      return;
    }

    const target = findJumpTarget(replayIndex(), replayTradeEntryIndices(), direction);
    if (target !== null) {
      seekToIndex(target);
    }
  };

  const toggleIndicator = (key: keyof PriceChartIndicatorSettings) => {
    setIndicatorSettings((current) => ({
      ...current,
      [key]: !current[key],
    }));
  };

  const launchReplay = () => {
    const selectedSymbol = symbol();
    const selectedPreset = preset();
    if (!selectedSymbol) {
      setBannerError("Select a symbol to launch a standalone replay session.");
      return;
    }
    if (!selectedPreset) {
      setBannerError("Select a prop-firm ruleset to evaluate the replay against.");
      return;
    }
    if (startDate() && endDate() && startDate() > endDate()) {
      setBannerError("Start date must be before end date.");
      return;
    }
    if (!Number.isInteger(positionSize()) || positionSize() < 1) {
      setBannerError("Contracts must be a whole number (1 or more).");
      return;
    }
    try {
      const limit = mffuContractLimit(selectedSymbol.symbol, selectedPreset);
      if (sizingMode() === "fixed" && limit !== null && positionSize() > limit) {
        setBannerError(`Requested ${positionSize()} contracts exceeds the account limit of ${limit} for ${selectedSymbol.symbol}.`);
        return;
      }
    } catch (error) {
      setBannerError(error instanceof Error ? error.message : "Could not verify the account contract limit.");
      return;
    }

    if (sizingMode() === "risk_percent") {
      if (!Number.isFinite(riskPerTradePct()) || riskPerTradePct() <= 0 || riskPerTradePct() > 100) {
        setBannerError("Risk per trade must be greater than zero and at most 100%.");
        return;
      }
      if (stopBasis() === "none") {
        setBannerError("Risk sizing requires an initial stop in ticks or ATR.");
        return;
      }
      if (maxPositionSize().trim() && (!Number.isInteger(Number(maxPositionSize())) || Number(maxPositionSize()) < 1)) {
        setBannerError("Maximum contracts must be a whole number (1 or more).");
        return;
      }
    }
    if (stopBasis() !== "none" && (!Number.isFinite(Number(stopValue())) || Number(stopValue()) <= 0)) {
      setBannerError("Initial stop must be greater than zero.");
      return;
    }
    if (!Number.isInteger(atrPeriod()) || atrPeriod() < 1) {
      setBannerError("ATR period must be a whole number (1 or more).");
      return;
    }
    const sizing = {
      sizingMode: sizingMode(),
      riskPerTradePct: sizingMode() === "risk_percent" ? riskPerTradePct() : undefined,
      maxPositionSize: sizingMode() === "risk_percent" && maxPositionSize().trim() ? Number(maxPositionSize()) : undefined,
      stopLossTicks: stopBasis() === "ticks" ? Number(stopValue()) : undefined,
      stopLossAtr: stopBasis() === "atr" ? Number(stopValue()) : undefined,
      atrPeriod: atrPeriod(),
    };
    setBannerError(null);
    setBannerNotice(null);
    batch(() => {
      const executionDefaults = defaultExecutionConfigForSymbol(selectedSymbol.symbol);
      setIsReplayActive(false);
      setReviewSnapshot(null);
      setSpeed(8);
      setCurrentIndex(0);
      setReplayActions([]);
      setSessionName((previous) => previous || defaultSessionName({
        mode: "standalone",
        symbol: selectedSymbol,
        interval: interval(),
        propFirmRules: selectedPreset,
        startDate: startDate() || undefined,
        endDate: endDate() || undefined,
        commission: 5,
        tickValue: tickValueBySymbol[selectedSymbol.symbol] ?? selectedSymbol.tick_value ?? 1,
        tickSize: selectedSymbol.tick_size || 0.25,
        positionSize: positionSize(),
        ...sizing,
        spreadTicks: executionDefaults.spreadTicks,
        volatileBarThresholdTicks: executionDefaults.volatileBarThresholdTicks,
        volatileBarExtraTicks: executionDefaults.volatileBarExtraTicks,
        restingFillMode: executionDefaults.restingFillMode,
        sourceBacktest: null,
        candleSource: { kind: "db" },
      }));
      setLaunchConfig({
        mode: "standalone",
        symbol: selectedSymbol,
        interval: interval(),
        propFirmRules: selectedPreset,
        startDate: startDate() || undefined,
        endDate: endDate() || undefined,
        commission: 5,
        tickValue: tickValueBySymbol[selectedSymbol.symbol] ?? selectedSymbol.tick_value ?? 1,
        tickSize: selectedSymbol.tick_size || 0.25,
        positionSize: positionSize(),
        ...sizing,
        spreadTicks: executionDefaults.spreadTicks,
        volatileBarThresholdTicks: executionDefaults.volatileBarThresholdTicks,
        volatileBarExtraTicks: executionDefaults.volatileBarExtraTicks,
        restingFillMode: executionDefaults.restingFillMode,
        sourceBacktest: null,
        candleSource: { kind: "db" },
      });
    });
  };

  const buildPayload = (): ReplaySessionPayload | null => {
    const config = launchConfig();
    const session = replaySession();
    if (!config || !session) {
      return null;
    }

    return {
      name: (sessionName().trim() || defaultSessionName(config)).trim(),
      symbol: config.symbol.symbol,
      interval: getBackendInterval(config.interval),
      start_date: config.startDate,
      end_date: config.endDate,
      source_backtest: config.sourceBacktest ?? null,
      prop_firm_rules: config.propFirmRules,
      commission: config.commission,
      tick_value: config.tickValue,
      tick_size: config.tickSize,
      position_size: config.positionSize,
      sizing_mode: config.sizingMode,
      risk_per_trade_pct: config.riskPerTradePct,
      max_position_size: config.maxPositionSize,
      stop_loss_ticks: config.stopLossTicks,
      stop_loss_atr: config.stopLossAtr,
      atr_period: config.atrPeriod,
      spread_ticks: config.spreadTicks,
      volatile_bar_threshold_ticks: config.volatileBarThresholdTicks,
      volatile_bar_extra_ticks: config.volatileBarExtraTicks,
      resting_fill_mode: config.restingFillMode,
      current_bar_index: replayIndex(),
      ...getReplaySaveState(session, replayStatus(), reviewSnapshot()),
      actions: replayActions().map((action) => ({
        id: action.id,
        type: action.type,
        bar_index: action.barIndex,
        created_at: action.createdAt,
        price: action.price,
        stop_price: action.stopPrice,
        target_price: action.targetPrice,
        order_id: action.orderId,
        bracket_role: action.bracketRole,
      })),
    };
  };

  const saveSession = async () => {
    const payload = buildPayload();
    if (!payload) {
      setBannerError("Launch the replay before saving a session.");
      return;
    }

    setBannerError(null);
    setBannerNotice(null);
    setIsReplayActive(false);
    setIsSaving(true);

    try {
      if (sessionId()) {
        const result = await updateReplaySession(sessionId()!, payload);
        setSessionName(result.name);
        setBannerNotice(`Updated session "${result.name}".`);
      } else {
        const result = await createReplaySession(payload);
        setSessionId(result.replay_session_id);
        setSessionName(result.name);
        setBannerNotice(`Saved session "${result.name}".`);
        navigate(`/replay/${result.replay_session_id}`, { replace: true });
      }
    } catch (error) {
      setBannerError(error instanceof Error ? error.message : "Failed to save replay session.");
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <AppShell
      title={sessionId() ? "Replay Session" : "Simulated Live Replay"}
      subtitle={
        sourceBacktestId()
          ? "Launch the exact market window from a saved backtest, trade it forward-only, then review how your manual calls stacked up."
          : undefined
      }
      actions={
        <>
          <A
            href="/replay-sessions"
            class="app-button-secondary inline-flex items-center gap-1.5"
          >
            <History size={14} class="shrink-0" />
            Replay Sessions
          </A>
          <A
            href="/replay"
            class="app-button-secondary inline-flex items-center gap-1.5"
          >
            <Plus size={14} class="shrink-0" />
            New Replay
          </A>
          <A
            href="/backtests"
            class="app-button-primary inline-flex items-center gap-1.5"
          >
            <Archive size={14} class="shrink-0" />
            Saved Backtests
          </A>
        </>
      }
    >
      <div class="space-y-6">
        <Show when={bannerError()}>
          <div class="rounded-xl border border-red-700 bg-red-950/80 px-4 py-3 text-sm text-red-300">
            {bannerError()}
          </div>
        </Show>

        <Show when={bannerNotice()}>
          <div class="rounded-xl border border-green-700 bg-green-950/80 px-4 py-3 text-sm text-green-300">
            {bannerNotice()}
          </div>
        </Show>

        <Show
          when={launchConfig()}
          fallback={
            <section class={`${section} app-panel-selected`}>
              <div class="space-y-2">
                <p class="app-kicker">
                  {activeSourceBacktest() || sourceBacktestId() ? "Saved Backtest Source" : "Standalone Session"}
                </p>
                <h2 class="text-lg font-semibold text-stone-100">
                  {sessionId()
                    ? "Resume and update a saved replay"
                    : activeSourceBacktest() || sourceBacktestId()
                      ? "Trade the saved window"
                      : "Build a standalone replay"}
                </h2>
                <p class="max-w-3xl text-sm text-stone-400">
                  {activeSourceBacktest() || sourceBacktestId()
                    ? "Pinned to the source backtest for later manual-vs-system review."
                    : "Load a historical window into a forward-only sim."}
                </p>
              </div>

              <div class="grid gap-3 md:grid-cols-3 xl:grid-cols-6">
                <For each={sessionSummary()}>
                  {([key, value]) => (
                    <div class="rounded-2xl border border-stone-700/80 bg-stone-950/65 px-4 py-3">
                      <p class="app-metric-label">{key}</p>
                      <p class="mt-2 text-sm font-medium text-stone-100">{value}</p>
                    </div>
                  )}
                </For>
                <div class="rounded-2xl border border-dashed border-stone-800 bg-stone-950/40 px-4 py-3 md:col-span-3 xl:col-span-6">
                  <p class="inline-flex items-center gap-1.5 text-xs uppercase tracking-[0.18em] text-stone-500">
                    <Rocket size={12} class="shrink-0 text-green-300" />
                    Next Move
                  </p>
                  <p class="mt-2 text-sm text-stone-300">
                    {sourceBacktestId()
                      ? "Loading the saved backtest context, then locking the sim to that exact historical run."
                      : `Launch a simulated-live session to load up to ${SESSION_LIMIT.toLocaleString()} bars from the selected historical window.`}
                  </p>
                </div>
              </div>
            </section>
          }
        >
          <section class={`${section} app-panel-selected !py-4`}>
            <div class="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
              <p class="app-kicker mr-1">
                {activeSourceBacktest() || sourceBacktestId() ? "Saved Backtest Source" : "Standalone Session"}
              </p>
              <For each={sessionSummary()}>
                {([key, value], index) => (
                  <>
                    <Show when={index() > 0}>
                      <span class="text-stone-700">·</span>
                    </Show>
                    <span class="text-stone-500">
                      {key} <span class="ml-1 font-medium text-stone-100">{value}</span>
                    </span>
                  </>
                )}
              </For>
            </div>
          </section>
        </Show>

        <div class="grid gap-6 xl:grid-cols-[minmax(0,1.2fr)_minmax(360px,0.8fr)]">
          <ReplayAccordionSection
            index="1"
            title="Session Setup"
            subtitle={
              activeSourceBacktest() || sourceBacktestId()
                ? "Symbol, range, and rules stay pinned to the source run."
                : undefined
            }
            icon={<Settings2 size={14} />}
            meta={symbol()?.symbol ?? "Setup"}
            open={setupExpanded()}
            onToggle={() => setSetupExpanded((value) => !value)}
          >
            <Show when={workspaceSeedNotice() && !(activeSourceBacktest() || sourceBacktestId())}>
              <p class="text-xs text-cyan-300">{workspaceSeedNotice()}</p>
            </Show>

            <div>
              <label class={label}>Session name</label>
              <input
                type="text"
                class={field}
                value={sessionName()}
                placeholder="NQ 15 min replay"
                disabled={!canEditSetup()}
                onInput={(event) => setSessionName(event.currentTarget.value)}
              />
            </div>

            <Show
              when={!symbols.loading && symbols() && symbols()!.length > 0}
              fallback={
                <Show
                  when={!symbols.loading}
                  fallback={<div class="h-9 animate-pulse rounded bg-stone-800" />}
                >
                  <div class="rounded-lg border border-yellow-700 bg-yellow-950 px-4 py-3 text-sm text-yellow-300">
                    No market data is loaded yet, so there's nothing to replay. Import historical
                    candles, then refresh this page.
                  </div>
                </Show>
              }
            >
              <div>
                <label class={label}>Symbol</label>
                <select
                  class={field}
                  value={symbol()?.symbol ?? ""}
                  disabled={!canEditSetup()}
                  onChange={(event) => {
                    const selected = symbols()?.find(
                      (item) => item.symbol === event.currentTarget.value,
                    );
                    setSymbol(selected ?? null);
                  }}
                >
                  <option value="" disabled>
                    Select a symbol…
                  </option>
                  <For each={symbols()}>
                    {(item) => (
                      <option value={item.symbol}>
                        {item.symbol} - {item.full_name} ({item.rows.toLocaleString()} bars)
                      </option>
                    )}
                  </For>
                </select>
              </div>
            </Show>

            <div class="grid gap-2 md:grid-cols-3">
              <div>
                <label class={label}>Interval</label>
                <select
                  class={field}
                  value={interval().value}
                  disabled={!canEditSetup()}
                  onChange={(event) => {
                    const selected = BACKTEST_INTERVALS.find(
                      (item) => item.value === event.currentTarget.value,
                    );
                    if (selected) {
                      setInterval(selected);
                    }
                  }}
                >
                  <For each={BACKTEST_INTERVALS}>
                    {(item) => <option value={item.value}>{item.label}</option>}
                  </For>
                </select>
              </div>

              <div>
                <label class={label}>Start date</label>
                <input
                  type="date"
                  class={field}
                  value={startDate()}
                  disabled={!canEditSetup()}
                  onInput={(event) => setStartDate(event.currentTarget.value)}
                />
              </div>

              <div>
                <label class={label}>End date</label>
                <input
                  type="date"
                  class={field}
                  value={endDate()}
                  disabled={!canEditSetup()}
                  onInput={(event) => setEndDate(event.currentTarget.value)}
                />
              </div>
            </div>

            <div class="grid gap-3 md:grid-cols-3">
              <div>
                <label class={label}>Sizing</label>
                <select class={field} value={sizingMode()} disabled={!canEditSetup()}
                  onChange={(event) => setSizingMode(event.currentTarget.value as ReplaySizingMode)}>
                  <option value="fixed">Fixed contracts</option>
                  <option value="risk_percent">Risk % of equity</option>
                </select>
              </div>
              <Show when={sizingMode() === "risk_percent"}>
                <div>
                  <label class={label}>Risk per trade (%)</label>
                  <input type="number" min="0.01" max="100" step="0.1" class={field}
                    value={riskPerTradePct()} disabled={!canEditSetup()}
                    onInput={(event) => setRiskPerTradePct(Number(event.currentTarget.value))} />
                </div>
                <div>
                  <label class={label}>Maximum contracts (optional)</label>
                  <input type="number" min="1" step="1" class={field} placeholder="No cap"
                    value={maxPositionSize()} disabled={!canEditSetup()}
                    onInput={(event) => setMaxPositionSize(event.currentTarget.value)} />
                </div>
              </Show>
              <Show when={sizingMode() === "fixed"}>
                <div>
                  <label class={label}>Contracts</label>
                  <input
                    type="number"
                    min="1"
                    step="1"
                    class={field}
                    value={positionSize()}
                    disabled={!canEditSetup()}
                    onInput={(event) => {
                      const next = Number(event.currentTarget.value);
                      setPositionSize(next);
                    }}
                  />
                </div>
              </Show>
              <div>
                <label class={label}>Initial stop</label>
                <select class={field} value={stopBasis()} disabled={!canEditSetup()}
                  onChange={(event) => setStopBasis(event.currentTarget.value as "none" | "ticks" | "atr")}>
                  <option value="none">None</option>
                  <option value="ticks">Ticks</option>
                  <option value="atr">ATR multiple</option>
                </select>
              </div>
              <Show when={stopBasis() !== "none"}>
                <div>
                  <label class={label}>{stopBasis() === "atr" ? "Stop ATR multiple" : "Stop ticks"}</label>
                  <input type="number" min="0.01" step="any" class={field}
                    value={stopValue()} disabled={!canEditSetup()}
                    onInput={(event) => setStopValue(event.currentTarget.value)} />
                </div>
              </Show>
              <Show when={stopBasis() === "atr"}>
                <div>
                  <label class={label}>ATR period</label>
                  <input type="number" min="1" step="1" class={field}
                    value={atrPeriod()} disabled={!canEditSetup()}
                    onInput={(event) => setAtrPeriod(Number(event.currentTarget.value))} />
                </div>
              </Show>
            </div>
            <p class="text-xs text-stone-500">
              Round-trip commission: ${(launchConfig()?.commission ?? 5).toFixed(2)} per contract. Risk sizing floors at one contract and flags entries above budget.
              Configured stops become live orders from the next bar; ATR uses completed bars.
            </p>

            <div class="rounded-2xl border border-stone-800 bg-stone-950/60 px-4 py-3">
              <p class="text-sm text-stone-400">
                {activeSourceBacktest() || sourceBacktestId()
                  ? "Linked to the saved run."
                  : `Future candles stay hidden. Limit: ${SESSION_LIMIT.toLocaleString()} bars.`}
              </p>
            </div>
          </ReplayAccordionSection>

          <ReplayAccordionSection
            index="2"
            title="Ruleset And Launch"
            icon={<ShieldCheck size={14} />}
            meta={
              preset() ? (
                <>
                  <Show
                    when={firmLogoSrc(preset()!.name)}
                    fallback={
                      <>
                        <ShieldCheck size={12} class="shrink-0 text-green-300" />
                        <span class="truncate">{preset()!.name}</span>
                      </>
                    }
                  >
                    <FirmLogo firmName={preset()!.name} heightClass="h-4" class="shrink-0" />
                    <Show when={stripFirmPrefix(preset()!.name, firmOf(preset()!.name)) !== preset()!.name}>
                      <span class="truncate">
                        {stripFirmPrefix(preset()!.name, firmOf(preset()!.name))}
                      </span>
                    </Show>
                  </Show>
                </>
              ) : (
                "Rules"
              )
            }
            open={rulesExpanded()}
            onToggle={() => setRulesExpanded((value) => !value)}
          >
            <Show
              when={presets() && presets()!.length > 0}
              fallback={<div class="h-9 animate-pulse rounded bg-stone-800" />}
            >
              <div>
                <label class={label}>Preset</label>
                <PropPresetSelect
                  presets={presets() ?? []}
                  value={preset()?.name ?? ""}
                  disabled={!canEditSetup()}
                  placeholder="Select a preset…"
                  onChange={(name) => {
                    const selected = presets()?.find((item) => item.name === name);
                    setPreset(selected ?? null);
                  }}
                />
              </div>

              <MffuCatalog />
              <Show when={preset()}>
                {(selectedPreset) => (
                  <div class="space-y-3">
                    <div class="flex items-center justify-between rounded-2xl border border-stone-800 bg-stone-950/60 px-3 py-3">
                      <div>
                        <p class="text-[11px] uppercase tracking-[0.18em] text-stone-500">Evaluation preset</p>
                        <p class="app-data mt-1 text-base font-semibold text-stone-100">
                          ${selectedPreset().account_size.toLocaleString()}
                        </p>
                      </div>
                      <p class="max-w-[14rem] text-right text-[11px] leading-5 text-stone-500">
                        Evaluation target and min days are shown below. Funded-stage payout rules are separate.
                      </p>
                    </div>

                    <div class="grid grid-cols-2 gap-2">
                      {([
                        [
                          "Account",
                          `$${selectedPreset().account_size.toLocaleString()}`,
                          DollarSign,
                        ],
                        [
                          selectedPreset().daily_loss_mode === "soft_pause" ? "Daily soft pause" : "Daily loss",
                          formatDailyLossLimit(selectedPreset().daily_loss_limit),
                          TrendingDown,
                        ],
                        [
                          "Max DD",
                          `${(selectedPreset().max_drawdown * 100).toFixed(0)}%`,
                          TriangleAlert,
                        ],
                        [
                          "Eval target",
                          `${(selectedPreset().profit_target * 100).toFixed(0)}%`,
                          Target,
                        ],
                        ["Eval min days", selectedPreset().min_trading_days ?? "—", CalendarDays],
                        ["Drawdown", selectedPreset().drawdown_type ?? "eod", Activity],
                      ] as [string, string | number, typeof DollarSign][]).map(
                        ([key, value, Icon]) => (
                          <div class="rounded-xl border border-stone-800 bg-stone-950/60 px-3 py-2.5">
                            <p class="inline-flex items-center gap-1.5 text-xs text-stone-400">
                              <Icon size={11} class="shrink-0 text-stone-500" />
                              {key}
                            </p>
                            <p class="mt-1 text-sm font-mono text-stone-100">{value}</p>
                          </div>
                        ),
                      )}
                    </div>

                    <Show when={selectedPreset().name.startsWith("My Funded Futures") && !selectedPreset().name.includes("Studio #")}>
                      <p class="rounded-xl border border-amber-900/60 bg-amber-950/20 px-3 py-3 text-xs text-amber-300">{selectedPreset().evaluation_model === "mffu_eod" ? "MFFU results use conservative candle checks. Use 1-, 5-, or 10-minute bars to align the regular 4:10 p.m. Eastern close. Missing bars and uncertain intrabar fills can make results inconclusive." : "This older saved rule set uses a fixed floor and does not include the MFFU candle checks."} Holidays, news and inactivity require separate review.{selectedPreset().max_mini_contracts == null ? " This saved rule set does not enforce account contract limits." : ""}</p>
                    </Show>
                    <Show when={selectedPreset().name.includes("My Funded Futures Studio #")}>
                      <p class="rounded-xl border border-amber-900/60 bg-amber-950/20 px-3 py-3 text-xs text-amber-300">{selectedPreset().evaluation_model === "mffu_static" ? "Studio results use conservative candle checks. Use 1-, 5-, or 10-minute bars for the regular 4:10 p.m. Eastern close; missing bars and uncertain intrabar fills can make results inconclusive." : "This older saved rule set does not include the MFFU candle checks."} Holidays, news and inactivity require separate review.</p>
                    </Show>
                    <Show
                      when={
                        selectedPreset().funded_account_label ||
                        (selectedPreset().funded_account_notes?.length ?? 0) > 0
                      }
                    >
                      <div class="rounded-xl border border-stone-800 bg-stone-950/40 px-3 py-3">
                        <p class="text-[11px] uppercase tracking-[0.18em] text-stone-500">Funded stage</p>
                        <p class="mt-2 text-sm font-medium text-stone-100">
                          {selectedPreset().funded_account_label ?? "Separate funded-account rules"}
                        </p>
                        <For each={selectedPreset().funded_account_notes ?? []}>
                          {(note) => <p class="mt-1 text-xs leading-5 text-stone-400">{note}</p>}
                        </For>
                      </div>
                    </Show>
                  </div>
                )}
              </Show>
            </Show>

            <Show when={!canEditSetup()}>
              <div class="rounded-2xl border border-stone-800 bg-stone-950/60 px-4 py-3 text-sm text-stone-400">
                {activeSourceBacktest()
                  ? "Pinned to the source backtest."
                  : "This market window is locked for the active run."}
              </div>
            </Show>

            <div class="space-y-3">
              <Show when={workspaceIntent()}>
                {(intent) => (
                  <WorkspaceLaunchControl
                    intent={intent()}
                    buttonLabel="Open in Workspace"
                  />
                )}
              </Show>

              <div class="grid gap-3 md:grid-cols-2">
                <button
                  class={
                    "app-button-primary w-full justify-center " +
                    (!(canLaunch() && canEditSetup()) ? "cursor-not-allowed bg-stone-700 text-stone-400 hover:bg-stone-700" : "")
                  }
                  disabled={!canLaunch() || !canEditSetup()}
                  onClick={launchReplay}
                >
                  {candles.loading
                    ? "Loading Sim…"
                    : activeSourceBacktest() || sourceBacktestId()
                      ? "Launch Source Sim"
                      : "Launch Sim"}
                </button>

                <button
                  class={
                    "inline-flex items-center justify-center rounded-xl px-4 py-2 text-sm font-semibold transition-colors " +
                    (canSave()
                      ? "bg-green-500 text-stone-950 hover:bg-green-400"
                      : "cursor-not-allowed bg-stone-700 text-stone-400")
                  }
                  disabled={!canSave()}
                  onClick={saveSession}
                >
                  {isSaving()
                    ? "Saving…"
                    : sessionId()
                      ? "Update Session"
                      : "Save Session"}
                </button>
              </div>

              <Show when={!symbols.loading && !symbol()}>
                <p class="text-xs text-stone-400" role="status">
                  Pick a symbol in Session Setup to launch a sim.
                </p>
              </Show>
              <Show when={canLaunch() && canEditSetup() && !replaySession()}>
                <p class="text-xs text-stone-500">Save Session unlocks once a sim is running.</p>
              </Show>
            </div>
          </ReplayAccordionSection>
        </div>

        <Show when={launchConfig()}>
          {(config) => (
            <>
              <Show when={replaySession()?.position?.risk_exceeded}>
                <p role="status" class="rounded-lg border border-amber-800 bg-amber-950/30 px-4 py-3 text-sm text-amber-300">
                  This position exceeds its risk budget: ${replaySession()!.position!.initial_risk?.toFixed(2)} initial risk
                  versus ${replaySession()!.position!.risk_budget?.toFixed(2)} budget. The one-contract minimum applies.
                </p>
              </Show>
              <section id="replay" class="app-panel app-panel-section scroll-mt-24">
                <div class="space-y-6">
                  <div class="flex flex-col gap-5 xl:flex-row xl:items-start xl:justify-between">
                    <div class="space-y-2">
                      <p class="text-xs uppercase tracking-[0.18em] text-stone-200">Current Session</p>
                      <h2 class="text-2xl font-semibold text-stone-100">
                        {sessionName() || defaultSessionName(config())}
                      </h2>
                      <p class="max-w-3xl text-sm text-stone-400">
                        {config().sourceBacktest
                          ? "Trading the saved backtest window."
                          : "Trading a historical window forward-only."}
                      </p>
                      <p class="text-xs text-stone-500">
                        <span class="app-data text-stone-300">${config().commission.toFixed(2)}</span> round-trip commission / contract
                        <span class="mx-2 text-stone-700">·</span>
                        <span class="app-data text-stone-300">${(config().tickValue * config().tickSize).toFixed(2)}</span> tick value
                        <span class="mx-2 text-stone-700">·</span>
                        <span class="app-data text-stone-300">{config().sizingMode === "risk_percent"
                          ? `${config().riskPerTradePct}% risk${config().maxPositionSize ? ` · max ${config().maxPositionSize}` : ""}`
                          : `${config().positionSize} contracts`}</span>
                        <span class="mx-2 text-stone-700">·</span>
                        <Show
                          when={firmLogoSrc(config().propFirmRules.name)}
                          fallback={<span class="text-stone-300">{config().propFirmRules.name}</span>}
                        >
                          <FirmLogo firmName={config().propFirmRules.name} heightClass="h-4" class="relative top-[2px]" />
                        </Show>
                        <Show when={config().sourceBacktest}>
                          {(source) => (
                            <>
                              <span class="mx-2 text-stone-700">·</span>
                              <span class="text-stone-400">{source().strategy_type?.replace(/_/g, " ") ?? "Saved run"}</span>
                            </>
                          )}
                        </Show>
                      </p>
                    </div>

                    <div class="flex flex-wrap items-center gap-2">
                      <label class="flex items-center gap-2 rounded-full border border-stone-700 bg-stone-950 px-3 py-2 text-xs font-medium uppercase tracking-[0.16em] text-stone-300">
                        <input
                          type="checkbox"
                          class="h-3.5 w-3.5 accent-green-400"
                          checked={autoPauseOnPass()}
                          onChange={(event) => setAutoPauseOnPass(event.currentTarget.checked)}
                        />
                        Auto-pause on pass
                      </label>
                      <Show when={config().sourceBacktest}>
                        {(source) => (
                          <div class="rounded-full border border-stone-700 bg-stone-950 px-3 py-2 text-xs font-medium uppercase tracking-[0.16em] text-stone-400">
                            Backtest {source().backtest_id.slice(0, 8)}
                          </div>
                        )}
                      </Show>
                      <Show when={isReviewMode()}>
                        <div class="flex items-center gap-2 rounded-full border border-stone-700 bg-stone-950 px-3 py-2 text-xs font-medium uppercase tracking-[0.16em] text-stone-300">
                          <Eye size={14} />
                          Review Mode
                        </div>
                      </Show>
                      <Show when={canUnlockReview()}>
                        <button
                          type="button"
                          class="app-button-secondary"
                          onClick={() => {
                            const session = replaySession();
                            if (!session) return;
                            setReviewSnapshot(captureReplaySnapshot(session, isAccountBreached() ? "breached" : "review"));
                            setBannerNotice("Review mode unlocked. The trade log is frozen, but you can inspect the full session now.");
                          }}
                        >
                          Unlock Review Mode
                        </button>
                      </Show>
                    </div>
                  </div>

                  <div class="space-y-5">
                      <ChartIndicatorToggleBar
                        settings={indicatorSettings()}
                        onToggle={toggleIndicator}
                      />

                      <div class="app-chart-shell">
                        <Show when={candles() && candles()!.length > 0}>
                          <ReplayChartStrip
                            isPlaying={isReplayActive()}
                            currentBar={totalBars() === 0 ? 0 : replayIndex() + 1}
                            totalBars={totalBars()}
                            currentPriceLabel={currentPriceLabel()}
                            bidAskLabel={bidAskLabel()}
                            canStartPlayback={canStartPlayback()}
                            onPlayPause={() => {
                              if (isReplayActive()) {
                                setIsReplayActive(false);
                                return;
                              }

                              if (!canStartPlayback()) {
                                return;
                              }

                              setIsReplayActive(true);
                            }}
                            onRestart={() => {
                              batch(() => {
                                setBannerNotice(null);
                                setBannerError(null);
                                setIsReplayActive(false);
                                setReviewSnapshot(null);
                                setCurrentIndex(0);
                                setReplayActions([]);
                                setBracketStopPrice("");
                                setBracketTargetPrice("");
                              });
                            }}
                          />
                        </Show>

                        <Show when={replaySession()}>
                          {(session) => (
                            <ReplayPnLStrip
                              realizedPnl={session().realizedPnl}
                              unrealizedPnl={session().unrealizedPnl}
                              totalPnl={session().totalPnl}
                              isBreached={isAccountBreached()}
                              breachLabel={
                                replayBreach()
                                  ? `${replayBreach()!.label} at ${formatBreachTime(replayBreach()!.time)}. Trading is locked for this session.`
                                  : null
                              }
                            />
                          )}
                        </Show>

                        <div class="p-4">
                          <Show
                            when={candles.error}
                            fallback={
                              <Show
                                when={!candles.loading && candles() && candles()!.length > 0}
                                fallback={
                                  <div class="flex h-[520px] items-center justify-center rounded-2xl border border-white/10 bg-[#090909] px-6 text-center">
                                    <p class="text-sm text-stone-500">
                                      {candles.loading
                                        ? "Loading replay candles…"
                                        : "No candles were returned for that historical request."}
                                    </p>
                                  </div>
                                }
                              >
                                <PriceChart
                                  candles={candles() as Candle[]}
                                  markers={chartMarkers()}
                                  visibleIndex={replayIndex()}
                                  followLatest={isReplayActive() && !isReviewMode()}
                                  height={520}
                                  indicators={indicatorSettings()}
                                  indicatorLegend="full"
                                  bracket={chartBracket()}
                                  restingOrders={chartRestingOrders()}
                                  class="rounded-2xl"
                                />
                              </Show>
                            }
                          >
                            {(error) => (
                              <div class="flex h-[520px] items-center justify-center rounded-2xl border border-white/10 bg-[#090909] px-6 text-center">
                                <p class="text-sm text-red-400">Replay data failed to load: {error().message}</p>
                              </div>
                            )}
                          </Show>
                        </div>

                        <Show when={candles() && candles()!.length > 0}>
                          <ReplayExecutionActions
                            canLiftAsk={!isReviewMode()}
                            canHitBid={!isReviewMode()}
                            canJoinBid={canPlaceEntries()}
                            canJoinAsk={canPlaceEntries()}
                            canRestExit={canRestExit()}
                            canReplaceOrder={canReplaceOrder()}
                            canCancelOrder={canCancelOrder()}
                            canFlatten={canExitPosition() || canCancelOrder()}
                            onLiftAsk={() => recordReplayAction("lift_ask")}
                            onHitBid={() => recordReplayAction("hit_bid")}
                            onJoinBid={() => recordReplayAction("join_bid")}
                            onJoinAsk={() => recordReplayAction("join_ask")}
                            onRestExit={() => recordReplayAction("rest_exit")}
                            onReplace={() => recordReplayAction("replace")}
                            onCancel={() => recordReplayAction("cancel")}
                            onFlatten={() => recordReplayAction("flatten")}
                          />
                        </Show>
                      </div>

                      <Show when={candles() && candles()!.length > 0}>
                        <ReplayTimelineControls
                          speed={speed()}
                          progress={replayProgress()}
                          currentBar={totalBars() === 0 ? 0 : replayIndex() + 1}
                          totalBars={totalBars()}
                          statusDetail={replayStatusDetail()}
                          currentTimeLabel={currentTimeLabel()}
                          positionLabel={positionLabel()}
                          activeOrderLabel={activeOrderLabel()}
                          isPlaying={isReplayActive()}
                          canSeek={canSeek()}
                          canStartPlayback={canStartPlayback()}
                          canStepBack={canStepBack()}
                          canStepForward={canStepForward()}
                          canJumpPrevTrade={canJumpPrevTrade()}
                          canJumpNextTrade={canJumpNextTrade()}
                          onSpeedChange={setSpeed}
                          onSeek={(progress) =>
                            canSeek() ? seekToIndex(getReplayIndexFromProgress(progress, totalBars())) : undefined
                          }
                          onStepBack={() => {
                            if (canStepBack()) {
                              seekToIndex(replayIndex() - 1);
                            }
                          }}
                          onStepForward={() => {
                            if (canStepForward()) {
                              seekToIndex(replayIndex() + 1);
                            }
                          }}
                          onJumpPrevTrade={() => jumpToTrade("prev")}
                          onJumpNextTrade={() => jumpToTrade("next")}
                        />
                      </Show>
                      <Show when={!!replaySession()?.position || activeOrders().length > 0}>
                        <div class="rounded-3xl border border-stone-700/80 bg-stone-950/65 p-5">
                          <div class="flex items-center justify-between gap-3">
                            <div>
                              <p class="text-xs uppercase tracking-[0.18em] text-stone-500">Bracket Builder</p>
                              <p class="mt-1 text-sm text-stone-400">
                                Attach a stop/target OCO pair to the open replay trade.
                              </p>
                            </div>
                            <div class="rounded-full border border-stone-800 bg-stone-900 px-3 py-1 text-xs text-stone-400">
                              {activeOrders().length} live order{activeOrders().length === 1 ? "" : "s"}
                            </div>
                          </div>

                          <div class="mt-4 space-y-3">
                            <div class="grid gap-3 md:grid-cols-[1fr_1fr_auto]">
                              <input
                                type="number"
                                step="0.01"
                                value={bracketStopPrice()}
                                onInput={(event) => setBracketStopPrice(event.currentTarget.value)}
                                placeholder="Stop price"
                                class="w-full rounded-2xl border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                              />
                              <input
                                type="number"
                                step="0.01"
                                value={bracketTargetPrice()}
                                onInput={(event) => setBracketTargetPrice(event.currentTarget.value)}
                                placeholder="Target price"
                                class="w-full rounded-2xl border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                              />
                              <button
                                type="button"
                                disabled={!canAttachBracket()}
                                onClick={attachReplayBracket}
                                class="rounded-xl border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                              >
                                Attach Bracket
                              </button>
                            </div>

                            <Show when={activeOrders().length > 0}>
                              <div class="grid gap-2 rounded-2xl border border-stone-800 bg-stone-900/60 px-4 py-3 md:grid-cols-2">
                                <For each={activeOrders()}>
                                  {(order) => (
                                    <div class="rounded-xl border border-stone-800 bg-stone-950/70 px-3 py-2 text-xs text-stone-300">
                                      {order.bracket_role === "target"
                                        ? "TARGET"
                                        : order.bracket_role === "stop"
                                          ? "STOP"
                                          : order.intent === "exit"
                                            ? "EXIT"
                                            : "ENTRY"}{" "}
                                      {formatTradeLabel(order.side, order.quantity)}{" "}
                                      @ ${order.price.toFixed(2)}
                                    </div>
                                  )}
                                </For>
                              </div>
                            </Show>
                          </div>
                        </div>
                      </Show>
                  </div>
                </div>
              </section>

              <Show when={replaySession()}>
                {(session) => (
                  <>
                    <div class="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
                      <For each={replayMetrics()}>
                        {(metric) => (
                          <ReplayStatCard
                            label={metric.label}
                            value={metric.value}
                            tone={metric.tone}
                            caption={
                              metric.donut ? (
                                <div class="mt-2 flex flex-wrap items-center gap-3 text-[11px] uppercase tracking-[0.16em] text-stone-500">
                                  <span class="inline-flex items-center gap-1.5">
                                    <span class="h-2 w-2 rounded-full bg-green-400" />
                                    {metric.donut.wins}W
                                  </span>
                                  <span class="inline-flex items-center gap-1.5">
                                    <span class="h-2 w-2 rounded-full bg-red-400" />
                                    {metric.donut.losses}L
                                  </span>
                                  <Show when={metric.donut.flats > 0}>
                                    <span class="inline-flex items-center gap-1.5">
                                      <span class="h-2 w-2 rounded-full bg-stone-500" />
                                      {metric.donut.flats} flat
                                    </span>
                                  </Show>
                                </div>
                              ) : undefined
                            }
                            accessory={
                              metric.donut ? (
                                <ReplayWinRateDonut
                                  wins={metric.donut.wins}
                                  losses={metric.donut.losses}
                                  flats={metric.donut.flats}
                                  total={metric.donut.total}
                                />
                              ) : undefined
                            }
                          />
                        )}
                      </For>
                    </div>

                    <div class="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                      <ReplayStatCard
                        label="Entry Mix"
                        value={
                          executionAnalytics()
                            ? `${executionAnalytics()!.summary.makerEntries} limit / ${executionAnalytics()!.summary.takerEntries} market`
                            : "0 / 0"
                        }
                        detail="How your entries got filled under the synthetic book."
                      />
                      <ReplayStatCard
                        label="Exit Mix"
                        value={
                          executionAnalytics()
                            ? `${executionAnalytics()!.summary.makerExits} limit / ${executionAnalytics()!.summary.takerExits} market`
                            : "0 / 0"
                        }
                        detail="Useful once you start mixing resting exits later."
                      />
                      <ReplayStatCard
                        label="Avg Entry Slip"
                        value={formatTicks(executionAnalytics()?.summary.avgEntrySlippageTicks)}
                        tone={
                          (executionAnalytics()?.summary.avgEntrySlippageTicks ?? 0) < 0
                            ? "good"
                            : (executionAnalytics()?.summary.avgEntrySlippageTicks ?? 0) > 0
                              ? "bad"
                              : "default"
                        }
                        detail="Measured versus the synthetic reference on the fill bar."
                      />
                      <ReplayStatCard
                        label="Avg Exit Slip"
                        value={formatTicks(executionAnalytics()?.summary.avgExitSlippageTicks)}
                        tone={
                          (executionAnalytics()?.summary.avgExitSlippageTicks ?? 0) < 0
                            ? "good"
                            : (executionAnalytics()?.summary.avgExitSlippageTicks ?? 0) > 0
                              ? "bad"
                              : "default"
                        }
                        detail="Negative means you beat the reference; positive means adverse."
                      />
                      <ReplayStatCard
                        label="1-Bar Markout"
                        value={formatTicks(executionAnalytics()?.summary.avgOneBarMarkoutTicks)}
                        tone={
                          (executionAnalytics()?.summary.avgOneBarMarkoutTicks ?? 0) > 0
                            ? "good"
                            : (executionAnalytics()?.summary.avgOneBarMarkoutTicks ?? 0) < 0
                              ? "bad"
                              : "default"
                        }
                        detail="Did the trade go your way one bar after entry?"
                      />
                      <ReplayStatCard
                        label="Excursion"
                        value={
                          executionAnalytics()
                            ? `${formatTicks(executionAnalytics()!.summary.avgMfeTicks)} / ${formatTicks(executionAnalytics()!.summary.avgMaeTicks)}`
                            : "n/a"
                        }
                        detail="Avg MFE / MAE in ticks across closed replay trades."
                      />
                    </div>

                    <div class="grid gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(320px,0.85fr)]">
                      <div class="app-panel app-panel-section">
                        <p class="text-xs uppercase tracking-[0.18em] text-stone-500">Replay Equity Curve</p>
                        <div class="mt-4">
                          <EquityCurve
                            data={session().equityCurve}
                            referenceLines={replayEquityGuideLines()}
                          />
                        </div>
                      </div>

                      <PropEvalPanel title="Replay Prop Eval" evaluation={session().propEvaluation}>
                        <div class="space-y-2 text-sm">
                          <Show when={replayPass()}>
                            {(pass) => (
                              <p class="text-green-300">
                                {formatReplayPassLabel(pass())}
                              </p>
                            )}
                          </Show>
                          <Show when={activeSourceBacktest()}>
                            {(source) => (
                              <p class="text-stone-400">
                                Linked to backtest `{source().backtest_id.slice(0, 8)}`. Save the run, then review after completion.
                              </p>
                            )}
                          </Show>
                          <Show when={!activeSourceBacktest()}>
                            <p class="text-stone-400">Save the run, then review after completion.</p>
                          </Show>
                          <div class="flex flex-wrap items-center gap-2">
                            <Show when={compareHref()}>
                              {(href) => (
                                <A href={href()} class="app-button-compact-primary">
                                  Compare Vs System
                                </A>
                              )}
                            </Show>
                            <Show when={activeSourceBacktest() && !compareHref()}>
                              <p class="text-xs text-stone-500">
                                Save the session and unlock review mode to open the compare screen.
                              </p>
                            </Show>
                          </div>
                        </div>
                      </PropEvalPanel>
                    </div>

                    <div class="app-panel overflow-hidden">
                      <div class="border-b border-stone-700/80 px-4 py-3">
                        <p class="text-xs uppercase tracking-[0.18em] text-stone-500">Execution Tape</p>
                        <p class="mt-1 text-sm text-stone-400">
                          Synthetic order lifecycle, fills, and ignores ({session().executionEvents.length})
                        </p>
                      </div>
                      <table class="app-table">
                        <thead>
                          <tr>
                            <th>Time</th>
                            <th>Action</th>
                            <th>Role</th>
                            <th class="text-right">Price</th>
                            <th class="text-right">Slip</th>
                            <th>Note</th>
                          </tr>
                        </thead>
                        <tbody>
                          <Show
                            when={(executionAnalytics()?.tape.length ?? 0) > 0}
                            fallback={
                              <tr>
                                <td class="px-3 py-3 text-stone-500" colSpan={6}>
                                  No execution events yet. The tape fills in once you start placing actions.
                                </td>
                              </tr>
                            }
                          >
                            <For each={[...(executionAnalytics()?.tape ?? [])].reverse().slice(0, 14)}>
                              {(row) => (
                                <tr>
                                  <td class="app-data text-xs text-stone-500">{row.time}</td>
                                  <td class="text-stone-200">
                                    {row.action}
                                    <Show when={row.side}>
                                      <span class="ml-2 text-xs uppercase tracking-[0.18em] text-stone-500">
                                        {row.side}
                                      </span>
                                    </Show>
                                  </td>
                                  <td class="text-stone-400">
                                    {row.role === "n/a" ? row.category : `${row.role} ${row.liquidity}`}
                                  </td>
                                  <td class="app-data text-right text-stone-200">
                                    {row.price === null ? "n/a" : row.price.toFixed(2)}
                                  </td>
                                  <td
                                    class={`app-data text-right ${
                                      row.slippageTicks === null
                                        ? "text-stone-500"
                                        : row.slippageTicks < 0
                                          ? "text-green-300"
                                          : row.slippageTicks > 0
                                            ? "text-red-300"
                                            : "text-stone-200"
                                    }`}
                                  >
                                    {formatTicks(row.slippageTicks)}
                                  </td>
                                  <td class="text-stone-400">{row.note ?? " "}</td>
                                </tr>
                              )}
                            </For>
                          </Show>
                        </tbody>
                      </table>
                    </div>

                    <div class="app-panel overflow-hidden">
                      <div class="border-b border-stone-700/80 px-4 py-3">
                        <p class="text-xs uppercase tracking-[0.18em] text-stone-500">Trade Log</p>
                        <p class="mt-1 text-sm text-stone-400">
                          Replay Trades ({session().trades.length})
                        </p>
                      </div>
                      <table class="app-table">
                        <thead>
                          <tr>
                            <th>#</th>
                            <th>Side</th>
                            <th>Entry Time</th>
                            <th>Exit Time</th>
                            <th class="text-right">Entry $</th>
                            <th class="text-right">Exit $</th>
                            <th class="text-right">PnL</th>
                            <th class="text-right">Initial Risk</th>
                            <th class="text-right">R</th>
                          </tr>
                        </thead>
                        <tbody>
                          <Show
                            when={session().trades.length > 0}
                            fallback={
                              <tr>
                                <td class="px-3 py-3 text-stone-500" colSpan={9}>
                                  No replay trades yet. Use the controls above to place manual
                                  decisions.
                                </td>
                              </tr>
                            }
                          >
                            <For each={session().trades}>
                              {(trade: Trade) => (
                                <tr>
                                  <td class="app-data text-stone-500">{trade.trade_id}</td>
                                  <td
                                    class={`font-medium ${
                                      trade.side === "buy" ? "text-green-400" : "text-red-400"
                                    }`}
                                  >
                                    {formatTradeLabel(trade.side, trade.quantity)}
                                  </td>
                                  <td class="app-data text-xs text-stone-500">
                                    {trade.entry_time}
                                  </td>
                                  <td class="app-data text-xs text-stone-500">
                                    {trade.exit_time}
                                  </td>
                                  <td class="app-data text-right">
                                    {trade.entry_price.toFixed(2)}
                                  </td>
                                  <td class="app-data text-right">
                                    {(trade.exit_price ?? 0).toFixed(2)}
                                  </td>
                                  <td
                                    class={`app-data text-right font-semibold ${
                                      trade.pnl >= 0 ? "text-green-400" : "text-red-400"
                                    }`}
                                  >
                                    {trade.pnl >= 0 ? "+" : ""}${trade.pnl.toFixed(2)}
                                  </td>
                                  <td class="app-data text-right">
                                    {trade.initial_risk == null ? "—" : `$${trade.initial_risk.toFixed(2)}`}
                                    <Show when={trade.risk_exceeded}>
                                      <span class="ml-1 text-amber-400" title="Initial risk exceeds the target risk budget">Over budget</span>
                                    </Show>
                                  </td>
                                  <td class="app-data text-right">{trade.r_multiple == null ? "—" : `${trade.r_multiple.toFixed(2)}R`}</td>
                                </tr>
                              )}
                            </For>
                          </Show>
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </Show>
            </>
          )}
        </Show>
      </div>
    </AppShell>
  );
}
