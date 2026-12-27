import { A, useParams } from "@solidjs/router";
import { batch, createEffect, createMemo, createResource, createSignal, For, onCleanup, Show } from "solid-js";
import AppShell from "../../components/AppShell";
import FirmLogo from "../../components/FirmLogo";
import { firmLogoSrc } from "../../utils/firmLogo";
import {
  createPaperSessionEvent,
  executePaperSessionAction,
  fetchCandidate,
  fetchPaperSession,
  fetchPaperSessionEvents,
  pausePaperSessionRunner,
  resolvePaperPolicyDecision,
  startPaperSessionRunner,
  stepPaperSessionRunner,
  updatePaperRunnerKillSwitch,
  updatePaperSessionStatus,
} from "../../services/api";
import type {
  PaperEventResult,
  PaperPolicyDecision,
  PaperPolicyMode,
  PaperSessionStatus,
  PaperSessionTradeAction,
  Trade,
} from "../../services/api";
import { buildPaperExecutionAnalytics } from "../../services/executionAnalytics";
import { formatTradeLabel } from "../../services/tradeFormatting";

const PAPER_POLICY_MODES: PaperPolicyMode[] = [
  "shadow",
  "approval_required",
  "autonomous_paper",
];

function describeStatus(status: string): string {
  return status.replace(/_/g, " ");
}

function formatTimestamp(value?: string | null): string {
  if (!value) {
    return "n/a";
  }

  return new Date(value).toLocaleString();
}

// Experiment ranges are stored as plain dates. Show them as written instead of
// shifting UTC midnight into the previous local evening.
function formatReplayBound(value: string): string {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : formatTimestamp(value);
}

function formatCurrency(value?: number | null, signed = false): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }

  const abs = Math.abs(value).toFixed(2);
  if (signed) {
    return `${value >= 0 ? "+" : "-"}$${abs}`;
  }

  return `${value < 0 ? "-" : ""}$${abs}`;
}

function formatNumber(value?: number | null, digits = 2): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }

  return value.toFixed(digits);
}

function formatProfitFactor(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value) || !Number.isFinite(value)) {
    return "∞";
  }

  return value.toFixed(2);
}

function formatTicks(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }

  return `${value >= 0 ? "+" : ""}${value.toFixed(2)}t`;
}

function formatPercent(value?: number | null, digits = 1): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "n/a";
  }

  return `${(value * 100).toFixed(digits)}%`;
}

function numberFromUnknown(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }

  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }

  return null;
}

function stringFromUnknown(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function localInputToIso(value: string): string {
  if (!value.trim()) {
    return new Date().toISOString();
  }

  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }

  return parsed.toISOString();
}

function isoToLocalInputValue(value?: string | null): string {
  if (!value) {
    return "";
  }

  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return "";
  }

  const adjusted = new Date(parsed.getTime() - parsed.getTimezoneOffset() * 60_000);
  return adjusted.toISOString().slice(0, 16);
}

function formatContracts(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "1";
  }

  if (Number.isInteger(value)) {
    return String(value);
  }

  return value.toFixed(2).replace(/\.00$/, "");
}

function positionLabel(side?: string | null, quantity?: number | null): string {
  const size = quantity && quantity > 1 ? ` ${formatContracts(quantity)}` : "";
  if (side === "buy") {
    return `Long${size}`;
  }
  if (side === "sell") {
    return `Short${size}`;
  }
  return "Flat";
}

function formatParams(params: Record<string, unknown>): string {
  const entries = Object.entries(params);
  if (entries.length === 0) {
    return "Default params";
  }

  return entries.map(([key, value]) => `${key}=${value}`).join(", ");
}

function formatJson(value: Record<string, unknown>): string {
  if (Object.keys(value).length === 0) {
    return "{}";
  }

  return JSON.stringify(value, null, 2);
}

function quoteLabel(quote: Record<string, unknown>): string {
  const bid = numberFromUnknown(quote.bid);
  const ask = numberFromUnknown(quote.ask);
  if (bid === null || ask === null) {
    return "Run or step the session to build a synthetic book.";
  }
  return `Bid ${bid.toFixed(4)} / Ask ${ask.toFixed(4)}`;
}

function formatRestingFillMode(mode?: string | null): string {
  if (mode === "penetrate") {
    return "penetrate";
  }
  if (mode === "touch_plus_1_bar") {
    return "touch + 1 bar";
  }
  return "touch";
}

function isPaperPolicyMode(value: unknown): value is PaperPolicyMode {
  return value === "shadow" || value === "approval_required" || value === "autonomous_paper";
}

function policyModeLabel(mode: PaperPolicyMode): string {
  if (mode === "approval_required") {
    return "Approval required";
  }
  if (mode === "autonomous_paper") {
    return "Autonomous paper";
  }
  return "Shadow";
}

function policyModeDescription(mode: PaperPolicyMode): string {
  if (mode === "approval_required") {
    return "Pauses before any position-changing policy action.";
  }
  if (mode === "autonomous_paper") {
    return "Executes deterministic policy actions against the synthetic book.";
  }
  return "Records proposals while leaving positions and orders untouched.";
}

function policyModeTone(mode: PaperPolicyMode): string {
  if (mode === "approval_required") {
    return "border-amber-700 bg-amber-950/40 text-amber-200";
  }
  if (mode === "autonomous_paper") {
    return "border-violet-700 bg-violet-950/40 text-violet-200";
  }
  return "border-sky-700 bg-sky-950/40 text-sky-200";
}

function decisionStatusTone(status: string): string {
  if (status === "executed") {
    return "border-green-700 bg-green-950/40 text-green-200";
  }
  if (status === "pending_approval") {
    return "border-amber-700 bg-amber-950/40 text-amber-200";
  }
  if (status === "rejected") {
    return "border-red-700 bg-red-950/40 text-red-200";
  }
  if (status === "blocked") {
    return "border-red-700 bg-red-950/40 text-red-200";
  }
  if (status === "shadowed") {
    return "border-sky-700 bg-sky-950/40 text-sky-200";
  }
  return "border-stone-700 bg-stone-900 text-stone-300";
}

function policyDecisionFromUnknown(value: unknown): PaperPolicyDecision | null {
  if (!value || typeof value !== "object") {
    return null;
  }

  const decision = value as Partial<PaperPolicyDecision>;
  if (
    typeof decision.decision_id !== "string" ||
    typeof decision.policy_name !== "string" ||
    typeof decision.policy_version !== "string" ||
    typeof decision.status !== "string" ||
    typeof decision.action_label !== "string" ||
    typeof decision.rationale !== "string" ||
    typeof decision.created_at !== "string" ||
    !isPaperPolicyMode(decision.policy_mode) ||
    !Array.isArray(decision.actions)
  ) {
    return null;
  }

  return decision as PaperPolicyDecision;
}

function decisionFromEvent(event: PaperEventResult): PaperPolicyDecision | null {
  return policyDecisionFromUnknown((event.payload ?? {}).decision);
}

function orderLabel(order: Record<string, unknown>): string {
  const side = stringFromUnknown(order.side);
  const price = numberFromUnknown(order.price);
  if (!side || price === null) {
    return "No resting order.";
  }
  const armed = numberFromUnknown(order.first_touch_bar_index) !== null ? " [armed]" : "";
  const replaceCount = numberFromUnknown(order.replace_count);
  const replaceTag = replaceCount && replaceCount > 0 ? ` [replace ${replaceCount}]` : "";
  const role = stringFromUnknown(order.bracket_role);
  const intent =
    role === "target"
      ? "TARGET"
      : role === "stop"
        ? "STOP"
        : stringFromUnknown(order.intent) === "exit"
          ? "EXIT"
          : "ENTRY";
  const quantity = numberFromUnknown(order.quantity) ?? numberFromUnknown(order.contracts);
  const size = quantity ? ` ${formatContracts(quantity)}` : "";
  return `${intent} ${side.toUpperCase()}${size} @ ${price.toFixed(4)}${armed}${replaceTag}`;
}

function runnerModeTone(mode?: string | null): string {
  switch (mode) {
    case "running":
      return "border-amber-700 bg-amber-950/40 text-amber-200";
    case "paused":
      return "border-stone-700 bg-stone-900 text-stone-200";
    case "completed":
      return "border-green-700 bg-green-950/40 text-green-200";
    case "failed":
      return "border-red-700 bg-red-950/40 text-red-200";
    default:
      return "border-violet-700 bg-violet-950/40 text-violet-200";
  }
}

// Moving status to `running` queues historical replay with the saved window and
// policy mode (the backend reuses the runner-start guards). The runner form's
// "Start historical replay" is the action that applies on-screen edits, so these
// stay secondary and say which settings they use.
const SAVED_SETTINGS_TITLE =
  "Queues historical replay with the saved window and policy mode. Unsaved edits in the replay form are not applied.";

function statusActions(status: PaperSessionStatus): Array<{
  label: string;
  status: PaperSessionStatus;
  tone: string;
  title?: string;
}> {
  switch (status) {
    case "draft":
      return [
        {
          label: "Mark session ready",
          status: "ready",
          tone: "app-button-primary",
        },
        {
          label: "Stop",
          status: "stopped",
          tone: "app-button-secondary",
        },
        {
          label: "Mark Failed",
          status: "failed",
          tone:
            "border border-red-700 bg-red-950/40 px-4 py-2 text-sm font-medium text-red-200 hover:bg-red-950/60",
        },
      ];
    case "ready":
      return [
        {
          label: "Start with saved settings",
          status: "running",
          tone: "app-button-secondary",
          title: SAVED_SETTINGS_TITLE,
        },
        {
          label: "Pause",
          status: "paused",
          tone: "app-button-secondary",
        },
        {
          label: "Stop",
          status: "stopped",
          tone: "app-button-secondary",
        },
        {
          label: "Mark Failed",
          status: "failed",
          tone:
            "border border-red-700 bg-red-950/40 px-4 py-2 text-sm font-medium text-red-200 hover:bg-red-950/60",
        },
      ];
    case "running":
      return [
        {
          label: "Pause",
          status: "paused",
          tone: "app-button-secondary",
        },
        {
          label: "Stop",
          status: "stopped",
          tone: "app-button-secondary",
        },
        {
          label: "Mark Failed",
          status: "failed",
          tone:
            "border border-red-700 bg-red-950/40 px-4 py-2 text-sm font-medium text-red-200 hover:bg-red-950/60",
        },
      ];
    case "paused":
      return [
        {
          label: "Move to Ready",
          status: "ready",
          tone: "app-button-secondary",
        },
        {
          label: "Resume with saved settings",
          status: "running",
          tone: "app-button-secondary",
          title: SAVED_SETTINGS_TITLE,
        },
        {
          label: "Stop",
          status: "stopped",
          tone: "app-button-secondary",
        },
        {
          label: "Mark Failed",
          status: "failed",
          tone:
            "border border-red-700 bg-red-950/40 px-4 py-2 text-sm font-medium text-red-200 hover:bg-red-950/60",
        },
      ];
    case "stopped":
      return [
        {
          label: "Reopen Ready",
          status: "ready",
          tone: "app-button-secondary",
        },
      ];
    case "failed":
      return [
        {
          label: "Recover to Ready",
          status: "ready",
          tone: "app-button-secondary",
        },
        {
          label: "Stop",
          status: "stopped",
          tone:
            "border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 hover:border-stone-500 hover:bg-stone-900",
        },
      ];
    default:
      return [];
  }
}

export default function PaperSessionDetailPage() {
  const params = useParams();
  const paperSessionId = () => params.id ?? "";
  const [session, { mutate: mutateSession, refetch: refetchSession }] = createResource(
    paperSessionId,
    fetchPaperSession,
  );
  const [events, { refetch: refetchEvents }] = createResource(
    paperSessionId,
    fetchPaperSessionEvents,
  );
  const [candidate] = createResource(
    () => session()?.candidate_id ?? undefined,
    async (candidateId) => (candidateId ? fetchCandidate(candidateId) : null),
  );
  const [busyAction, setBusyAction] = createSignal<string | null>(null);
  const [error, setError] = createSignal<string | null>(null);
  const [eventType, setEventType] = createSignal("operator_note");
  const [eventSummary, setEventSummary] = createSignal("");
  const [executionNote, setExecutionNote] = createSignal("");
  const [entryQuantity, setEntryQuantity] = createSignal(1);
  const [bracketStopPrice, setBracketStopPrice] = createSignal("");
  const [bracketTargetPrice, setBracketTargetPrice] = createSignal("");
  const [runnerStartDate, setRunnerStartDate] = createSignal("");
  const [runnerEndDate, setRunnerEndDate] = createSignal("");
  const [runnerPollInterval, setRunnerPollInterval] = createSignal("750");
  const [runnerStepCount, setRunnerStepCount] = createSignal("1");
  const [runnerResetCursor, setRunnerResetCursor] = createSignal(false);
  const [runnerPolicyMode, setRunnerPolicyMode] = createSignal<PaperPolicyMode>("autonomous_paper");

  const availableActions = createMemo(() =>
    session() ? statusActions(session()!.status) : [],
  );
  const currentPosition = createMemo(() => (session()?.current_position ?? {}) as Record<string, unknown>);
  const activeOrder = createMemo(() => (session()?.active_order ?? {}) as Record<string, unknown>);
  const activeOrders = createMemo(
    () =>
      ((session()?.active_orders?.length
        ? session()?.active_orders
        : stringFromUnknown(activeOrder().id)
          ? [activeOrder()]
          : []) ?? []) as Record<string, unknown>[],
  );
  const lastQuote = createMemo(() => (session()?.last_quote ?? {}) as Record<string, unknown>);
  const hasOpenPosition = createMemo(() => Boolean(stringFromUnknown(currentPosition().entry_time)));
  const hasActiveOrder = createMemo(() => activeOrders().length > 0);
  const hasSingleActiveOrder = createMemo(() => activeOrders().length === 1);
  const metricsSnapshot = createMemo(
    () => (session()?.metrics_snapshot ?? {}) as Record<string, unknown>,
  );
  const guardrailState = createMemo(
    () => (session()?.guardrail_state ?? {}) as Record<string, unknown>,
  );
  const incompleteDrawdown = createMemo(() =>
    (guardrailState().details as Record<string, unknown> | undefined)?.drawdown_evidence_incomplete === true,
  );
  const runnerState = createMemo(
    () => (session()?.runner_state ?? {}) as Record<string, unknown>,
  );
  const killSwitchEngaged = createMemo(() => Boolean(runnerState().kill_switch_engaged));
  const shadowScorecard = createMemo(
    () => (runnerState().shadow_scorecard ?? {}) as Record<string, unknown>,
  );
  const forwardQualification = createMemo(
    () => (runnerState().forward_qualification ?? {}) as Record<string, unknown>,
  );
  const forwardModeBlocked = (mode: PaperPolicyMode): boolean => {
    const forward = forwardQualification();
    if (!stringFromUnknown(forward.qualification_id)) return false;
    if (forward.status === "rejected") return true;
    if (forward.status !== "collecting") return false;
    if (mode === "autonomous_paper") return true;
    if (mode !== "approval_required") return false;
    const observations = numberFromUnknown(shadowScorecard().total_decisions) ?? 0;
    const decisions = numberFromUnknown(shadowScorecard().actionable_decisions) ?? 0;
    return observations < (numberFromUnknown(forward.min_forward_observations) ?? 1)
      || decisions < (numberFromUnknown(forward.min_forward_decisions) ?? 1);
  };
  const activePolicyMode = createMemo<PaperPolicyMode>(() => {
    const mode = runnerState().policy_mode;
    return isPaperPolicyMode(mode) ? mode : "autonomous_paper";
  });
  const lastPolicyDecision = createMemo(() =>
    policyDecisionFromUnknown(runnerState().last_decision),
  );
  const pendingPolicyDecision = createMemo(() =>
    policyDecisionFromUnknown(runnerState().pending_decision),
  );
  const replayRunning = createMemo(() => runnerState().mode === "running" && session()?.status === "running");
  const barsProcessed = createMemo(() => numberFromUnknown(runnerState().bars_processed) ?? 0);
  const blockedDecision = createMemo(() => runnerState().mode === "paused" && lastPolicyDecision()?.status === "blocked");
  const replayStatus = createMemo(() => {
    if (killSwitchEngaged()) return "Kill switch engaged";
    if (pendingPolicyDecision()) return "Approval needed";
    if (blockedDecision()) return "Risk check blocked";
    if (runnerState().mode === "failed" || session()?.status === "failed") return "Replay failed";
    if (runnerState().mode === "completed") return "Replay complete";
    // Start only queues intent; the separate paper worker processes candles.
    if (replayRunning() && barsProcessed() === 0) return "Queued";
    if (replayRunning()) return "Running";
    if (session()?.status === "running") return "Runner idle";
    return describeStatus(session()?.status ?? "idle");
  });
  const [refreshDelayed, setRefreshDelayed] = createSignal(false);
  createEffect(() => {
    const id = paperSessionId();
    if (!replayRunning() || busyAction()) return;
    let cancelled = false;
    let timer: number;
    const refresh = async () => {
      if (!document.hidden) {
        try {
          const next = await fetchPaperSession(id);
          if (cancelled) return;
          mutateSession(next);
          setRefreshDelayed(false);
        } catch {
          if (!cancelled) setRefreshDelayed(true);
        }
      }
      if (!cancelled) timer = window.setTimeout(refresh, 5000);
    };
    timer = window.setTimeout(refresh, 5000);
    onCleanup(() => { cancelled = true; window.clearTimeout(timer); });
  });
  const policyDecisions = createMemo(() => {
    const byId = new Map<string, PaperPolicyDecision>();
    for (const event of events() ?? []) {
      if (event.event_type !== "policy_decision" && event.event_type !== "policy_decision_resolved") {
        continue;
      }
      const decision = decisionFromEvent(event);
      if (decision) {
        byId.set(decision.decision_id, decision);
      }
    }
    const latest = lastPolicyDecision();
    if (latest) {
      byId.set(latest.decision_id, latest);
    }
    return [...byId.values()]
      .sort((left, right) => right.created_at.localeCompare(left.created_at))
      .slice(0, 12);
  });
  const tradeLog = createMemo(() => session()?.trade_log ?? []);
  const executionAnalytics = createMemo(() => {
    const liveSession = session();
    if (!liveSession) {
      return null;
    }

    return buildPaperExecutionAnalytics({
      trades: liveSession.trade_log ?? [],
      events: events() ?? [],
      tickSize: liveSession.tick_size ?? 0.25,
    });
  });

  // Refreshing a replay snapshot must preserve edits to the next run's settings.
  const savedStart = createMemo(() => stringFromUnknown(runnerState().start_date));
  const savedEnd = createMemo(() => stringFromUnknown(runnerState().end_date));
  const savedInterval = createMemo(() => numberFromUnknown(runnerState().poll_interval_ms));
  createEffect(() => setRunnerStartDate(isoToLocalInputValue(savedStart())));
  createEffect(() => setRunnerEndDate(isoToLocalInputValue(savedEnd())));
  createEffect(() => setRunnerPollInterval(String(savedInterval() ?? 750)));
  createEffect(() => setRunnerPolicyMode(activePolicyMode()));

  // What "Start historical replay" will use. A blank field keeps the saved
  // bound, the backend fills a missing saved bound from the candidate's
  // experiment range, and an open bound reads to the first/last stored candle.
  const replayWindowBound = (formValue: string, saved: string | null, experiment?: string | null) => {
    if (formValue.trim()) return { value: localInputToIso(formValue), source: "form" as const };
    if (saved) return { value: saved, source: "saved" as const };
    if (experiment) return { value: experiment, source: "experiment" as const };
    return { value: null, source: "open" as const };
  };
  const replayStart = createMemo(() =>
    replayWindowBound(runnerStartDate(), savedStart(), candidate()?.experiment_snapshot.start_date),
  );
  const replayEnd = createMemo(() =>
    replayWindowBound(runnerEndDate(), savedEnd(), candidate()?.experiment_snapshot.end_date),
  );
  const replayWindowNote = createMemo(() => {
    const sources = [replayStart().source, replayEnd().source];
    if (sources.includes("experiment")) return "Defaults to the candidate's experiment range.";
    if (sources.includes("open")) return "An open bound uses the first or latest stored candle.";
    return null;
  });
  const replayStartBlockedReason = createMemo(() => {
    const status = session()?.status;
    if (status === "draft") return "Mark the session ready before starting historical replay.";
    if (status === "stopped") return "Reopen the session as ready before starting historical replay.";
    if (status === "failed") return "Recover the session to ready before starting historical replay.";
    if (candidate()?.lifecycle_status === "rejected") return "This session's candidate was rejected.";
    if (killSwitchEngaged()) return "Reset the kill switch before starting historical replay.";
    if (pendingPolicyDecision()) return "Resolve the pending decision before starting historical replay.";
    if (forwardModeBlocked(runnerPolicyMode())) {
      return `${policyModeLabel(runnerPolicyMode())} is locked while forward qualification collects evidence.`;
    }
    return null;
  });
  const replayProgress = createMemo(() => {
    const bars = barsProcessed();
    const mode = stringFromUnknown(runnerState().mode);
    if (replayRunning() && bars === 0) return "Queued. Waiting for the paper worker to process the first candle.";
    if (replayRunning()) return `Replaying. ${bars} bars processed.`;
    if (mode === "completed") return `Finished after ${bars} bars.`;
    if (mode === "failed") return "Replay failed. See the runner error above.";
    if (mode === "paused") return bars > 0 ? `Paused after ${bars} bars.` : "Paused before the first candle.";
    return bars > 0 ? `Not running. ${bars} bars processed so far.` : "Replay hasn't started.";
  });
  const decisionProgress = createMemo(() => {
    const pending = pendingPolicyDecision();
    if (pending) return `Waiting for your approval: ${describeStatus(pending.action_label)}.`;
    const latest = lastPolicyDecision();
    if (latest) {
      const barIndex = latest.observation?.bar_index;
      return `Latest decision: ${describeStatus(latest.action_label)} (${describeStatus(latest.status)})${
        barIndex === undefined ? "" : ` on bar ${barIndex}`
      }.`;
    }
    return "No policy decision yet.";
  });

  const runSessionAction = async (key: string, work: () => Promise<void>) => {
    batch(() => {
      setBusyAction(key);
      setError(null);
    });

    try {
      await work();
    } catch (errorValue) {
      setError(errorValue instanceof Error ? errorValue.message : "Paper session action failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleStatusChange = (nextStatus: PaperSessionStatus) =>
    runSessionAction(`status-${nextStatus}`, async () => {
      const nextSession = await updatePaperSessionStatus(paperSessionId(), nextStatus);
      mutateSession(() => nextSession);
      await Promise.all([refetchSession(), refetchEvents()]);
    });

  const handleEventSave = async () => {
    const summary = eventSummary().trim();
    if (!summary) {
      setError("Write a real paper session note first.");
      return;
    }

    await runSessionAction("event-save", async () => {
      await createPaperSessionEvent(paperSessionId(), {
        eventType: eventType().trim(),
        summary,
      });
      setEventSummary("");
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  const handleExecution = async (
    action: PaperSessionTradeAction,
    extra: { stopPrice?: number; targetPrice?: number } = {},
  ) => {
    const needsQuantity = ["lift_ask", "hit_bid", "join_bid", "join_ask"].includes(action);
    let quantity: number | undefined;
    if (needsQuantity) {
      const nextQuantity = Number(entryQuantity());
      if (!Number.isSafeInteger(nextQuantity) || nextQuantity <= 0) {
        setError("Enter a positive whole number of contracts.");
        return;
      }
      quantity = nextQuantity;
    }

    await runSessionAction("execute", async () => {
      const nextSession = await executePaperSessionAction(paperSessionId(), {
        action,
        stopPrice: extra.stopPrice,
        targetPrice: extra.targetPrice,
        quantity,
        note: executionNote().trim() || undefined,
      });
      mutateSession(() => nextSession);
      setExecutionNote("");
      if (action === "attach_bracket") {
        setBracketStopPrice("");
        setBracketTargetPrice("");
      }
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  const handleAttachBracket = async () => {
    const stopPrice = Number(bracketStopPrice().trim());
    const targetPrice = Number(bracketTargetPrice().trim());
    if (!Number.isFinite(stopPrice) || stopPrice <= 0) {
      setError("Bracket stop needs a real price.");
      return;
    }
    if (!Number.isFinite(targetPrice) || targetPrice <= 0) {
      setError("Bracket target needs a real price.");
      return;
    }

    await handleExecution("attach_bracket", {
      stopPrice: Number(stopPrice.toFixed(4)),
      targetPrice: Number(targetPrice.toFixed(4)),
    });
  };

  const handleRunnerStart = async () => {
    const pollMs = Number(runnerPollInterval().trim());
    if (!Number.isFinite(pollMs) || pollMs < 100 || pollMs > 60_000) {
      setError("Runner poll interval must be between 100 and 60000 ms.");
      return;
    }

    await runSessionAction("runner-start", async () => {
      const nextSession = await startPaperSessionRunner(paperSessionId(), {
        startDate: runnerStartDate().trim() ? localInputToIso(runnerStartDate()) : undefined,
        endDate: runnerEndDate().trim() ? localInputToIso(runnerEndDate()) : undefined,
        pollIntervalMs: Math.round(pollMs),
        resetCursor: runnerResetCursor(),
        policyMode: runnerPolicyMode(),
      });
      mutateSession(() => nextSession);
      setRunnerResetCursor(false);
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  const handlePolicyDecisionResolution = async (approved: boolean) => {
    const pending = pendingPolicyDecision();
    if (!pending) {
      setError("This session has no pending policy decision to resolve.");
      return;
    }

    await runSessionAction(approved ? "decision-approve" : "decision-reject", async () => {
      const nextSession = await resolvePaperPolicyDecision(paperSessionId(), {
        decisionId: pending.decision_id,
        approved,
        note: approved
          ? `Approved ${pending.action_label} from the paper-session UI.`
          : `Rejected ${pending.action_label} from the paper-session UI.`,
      });
      mutateSession(() => nextSession);
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  const handleRunnerPause = async () => {
    await runSessionAction("runner-pause", async () => {
      const nextSession = await pausePaperSessionRunner(paperSessionId(), {
        summary: "Paused the historical paper runner from the session UI.",
      });
      mutateSession(() => nextSession);
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  const handleKillSwitch = async (engaged: boolean) => {
    await runSessionAction(engaged ? "kill-switch-engage" : "kill-switch-reset", async () => {
      const nextSession = await updatePaperRunnerKillSwitch(paperSessionId(), {
        engaged,
        reason: engaged ? "Emergency stop engaged from the paper-session UI." : undefined,
      });
      mutateSession(() => nextSession);
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  const handleRunnerStep = async () => {
    const steps = Number(runnerStepCount().trim());
    if (!Number.isInteger(steps) || steps < 1 || steps > 500) {
      setError("Runner step count must be a whole number between 1 and 500.");
      return;
    }

    await runSessionAction("runner-step", async () => {
      try {
        const nextSession = await stepPaperSessionRunner(paperSessionId(), { steps });
        mutateSession(() => nextSession);
      } catch (error) {
        await Promise.allSettled([refetchSession(), refetchEvents()]);
        throw error;
      }
      await Promise.all([refetchSession(), refetchEvents()]);
    });
  };

  return (
    <AppShell
      title={session()?.name ?? "Paper Session"}
      subtitle={
        session()
          ? "Runtime state and event trail."
          : "Loading paper session..."
      }
      actions={
        <>
          <A
            href="/paper-sessions/guide"
            class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
          >
            Guide
          </A>
          <A
            href="/paper-sessions"
            class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
          >
            All Paper Sessions
          </A>
          <Show when={session()}>
            {(entry) => (
              <A
                href={`/candidates/${entry().candidate_id}`}
                class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
              >
                Open Candidate
              </A>
            )}
          </Show>
          <Show when={candidate()}>
            {(entry) => (
              <A
                href={`/backtests/${entry()!.backtest_id}`}
                class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
              >
                Source Backtest
              </A>
            )}
          </Show>
        </>
      }
    >
      <Show
        when={session()}
        fallback={
          <section class="app-panel app-panel-section flex min-h-60 items-center justify-center">
            <p class="text-stone-400">Loading paper session...</p>
          </section>
        }
      >
        {(entry) => (
          <div class="space-y-6">
            <Show when={error()}>
              <div class="rounded-md border border-red-800 bg-red-950/40 px-4 py-3 text-sm text-red-200">
                {error()}
              </div>
            </Show>

            <section class="app-panel app-panel-section space-y-5">
              <div class="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                <div class="space-y-3">
                  <div class="flex flex-wrap items-center gap-3">
                    <h2 class="text-xl font-semibold tracking-tight text-stone-100">{entry().symbol} replay</h2>
                    <span role="status" class="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/[0.035] px-2.5 py-1 text-xs font-medium capitalize text-stone-200">
                      <span aria-hidden="true" class="h-1.5 w-1.5 rounded-full" classList={{
                        "bg-amber-400": Boolean(pendingPolicyDecision() || blockedDecision() || killSwitchEngaged()),
                        "bg-emerald-400": replayStatus() === "Running" || replayStatus() === "Queued",
                        "bg-stone-400": !pendingPolicyDecision() && !blockedDecision() && !killSwitchEngaged() && !replayRunning(),
                      }} />
                      {replayStatus()}
                    </span>
                  </div>
                  <p class="text-sm text-stone-300">Historical {entry().interval} bars · {policyModeLabel(activePolicyMode())} · Simulated account</p>
                  <p class="text-sm text-stone-400">
                    {stringFromUnknown(runnerState().last_error) || pendingPolicyDecision()?.rationale ||
                      (blockedDecision() && lastPolicyDecision()?.risk_assessment?.violations?.[0]) ||
                      lastPolicyDecision()?.rationale || "No policy decision recorded yet."}
                  </p>
                  <p class="app-data text-xs text-stone-400">
                    {numberFromUnknown(runnerState().bars_processed) ?? 0} bars processed
                    <Show when={entry().last_bar_time}>{(time) => <> · Market time {new Date(time()).toLocaleString(undefined, { timeZone: "UTC", timeZoneName: "short" })}</>}</Show>
                  </p>
                  <Show when={refreshDelayed() && replayRunning()}><p role="status" class="text-xs text-amber-200">Update delayed. Showing the last received status.</p></Show>
                </div>
                <div class="shrink-0">
                  <Show when={pendingPolicyDecision()} fallback={
                    <Show when={blockedDecision()} fallback={
                      <Show when={replayRunning()}>
                        <button class="app-button-secondary" disabled={busyAction() !== null} onClick={handleRunnerPause}>Pause replay</button>
                      </Show>
                    }>
                      <a class="app-button-secondary" href="#paper-decision-trace">View blocked decision</a>
                    </Show>
                  }>
                    <a class="app-button-primary" href="#paper-approval">Review proposed order</a>
                  </Show>
                </div>
              </div>
              <details class="border-t border-white/10 pt-3 text-xs text-stone-400">
                <summary class="cursor-pointer py-1">Session details</summary>
                <p class="mt-2">{describeStatus(entry().strategy_type)} · {formatParams(entry().strategy_params)}</p>
                <p class="mt-1">Created by {entry().created_by} · {formatTimestamp(entry().created_at)}</p>
                <p class="mt-1">Last event {formatTimestamp(entry().last_event_at)}</p>
              </details>

              <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                <div class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-3">
                  <p class="app-kicker">Marked Equity</p>
                  <p class="mt-2 text-sm font-semibold text-stone-100">
                    {formatCurrency(numberFromUnknown(metricsSnapshot().marked_equity))}
                  </p>
                </div>
                <div class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-3">
                  <p class="app-kicker">Total PnL</p>
                  <p class="mt-2 text-sm font-semibold text-stone-100">
                    {formatCurrency(numberFromUnknown(metricsSnapshot().total_pnl), true)}
                  </p>
                </div>
                <div class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-3">
                  <p class="app-kicker">Closed Trades</p>
                  <p class="mt-2 text-sm font-semibold text-stone-100">
                    {tradeLog().length}
                  </p>
                  <p class="mt-1 text-xs text-stone-500">
                    Win rate {formatPercent(numberFromUnknown(metricsSnapshot().win_rate), 1)}
                  </p>
                </div>
                <div class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-3">
                  <p class="app-kicker">Open Position</p>
                  <p class="mt-2 text-sm font-semibold text-stone-100">
                    {positionLabel(
                      stringFromUnknown(currentPosition().side),
                      numberFromUnknown(currentPosition().quantity) ??
                        numberFromUnknown(currentPosition().contracts),
                    )}
                  </p>
                  <p class="mt-1 text-xs text-stone-500">
                    Unrealized {formatCurrency(numberFromUnknown(metricsSnapshot().unrealized_pnl), true)}
                  </p>
                </div>
              </div>

              <Show when={entry().status === "draft"}>
                <p class="text-xs leading-5 text-stone-400">
                  This session is a draft. Mark the session ready to enable historical replay. The
                  paper bot's ready state on the candidate page is separate.
                </p>
              </Show>
              <div class="flex flex-wrap gap-2">
                <For each={availableActions()}>
                  {(action) => (
                      <button
                        type="button"
                        title={action.title}
                        disabled={
                          busyAction() === `status-${action.status}` ||
                          (action.status === "running" && forwardModeBlocked(activePolicyMode()))
                        }
                        onClick={() => handleStatusChange(action.status)}
                        class={`rounded-sm transition-colors disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500 ${action.tone}`}
                      >
                        {busyAction() === `status-${action.status}` ? "Updating..." : action.label}
                    </button>
                  )}
                </For>
              </div>
            </section>

            <section class="grid gap-6 xl:grid-cols-[1.05fr_0.95fr]">
              <div class="space-y-6">
                <section class="app-panel app-panel-section space-y-4">
                  <div class="space-y-2">
                    <p class="app-kicker">Paper Execution</p>
                  </div>

                  <div class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-4 space-y-4">
                    <div class="flex flex-wrap items-center gap-2">
                      <p class="text-sm font-medium text-stone-100">Historical replay</p>
                      <span
                        class={`rounded-sm border px-2.5 py-1 text-[10px] font-medium uppercase tracking-[0.18em] ${runnerModeTone(
                          stringFromUnknown(runnerState().mode),
                        )}`}
                      >
                        {stringFromUnknown(runnerState().mode) ?? "idle"}
                      </span>
                    </div>
                    <div class="flex flex-wrap items-center gap-2 text-xs text-stone-500">
                      <span>Historical DB candles as fake-live feed.</span>
                      <span
                        class={`rounded-sm border px-2 py-1 font-medium uppercase tracking-[0.16em] ${policyModeTone(
                          activePolicyMode(),
                        )}`}
                      >
                        {policyModeLabel(activePolicyMode())}
                      </span>
                    </div>

                    <div class="app-subpanel px-4 py-4">
                      <Show when={stringFromUnknown(forwardQualification().qualification_id)}>
                        <div class="mb-4 rounded-sm border border-sky-900 bg-sky-950/20 px-3 py-3 text-xs leading-5 text-sky-100">
                          Forward qualification is {String(forwardQualification().status ?? "collecting")}. Shadow mode is required first; approval mode unlocks after {String(forwardQualification().min_forward_observations ?? "—")} observations and {String(forwardQualification().min_forward_decisions ?? "—")} actionable decisions. Autonomous paper stays blocked while evidence is collecting.
                        </div>
                      </Show>
                      <div class="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                        <div>
                          <p class="app-kicker">Policy Mode</p>
                          <p class="mt-2 text-sm text-stone-300">
                            {policyModeDescription(runnerPolicyMode())}
                          </p>
                        </div>
                        <p class="text-xs text-stone-500">
                          deterministic_signal v{lastPolicyDecision()?.policy_version ?? "1"}
                        </p>
                      </div>
                      <div class="mt-4 grid gap-2 md:grid-cols-3">
                        <For each={PAPER_POLICY_MODES}>
                          {(mode) => (
                            <button
                              type="button"
                              disabled={
                                stringFromUnknown(runnerState().mode) === "running" ||
                                Boolean(pendingPolicyDecision()) ||
                                forwardModeBlocked(mode)
                              }
                              aria-pressed={runnerPolicyMode() === mode}
                              onClick={() => setRunnerPolicyMode(mode)}
                              class={`rounded-sm border px-3 py-2 text-left text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${
                                runnerPolicyMode() === mode
                                  ? policyModeTone(mode)
                                  : "border-stone-700 bg-stone-950 text-stone-400 hover:border-stone-500 hover:text-stone-200"
                              }`}
                            >
                              {policyModeLabel(mode)}
                            </button>
                          )}
                        </For>
                      </div>
                      <Show when={runnerPolicyMode() !== activePolicyMode()}>
                        <p class="mt-3 text-xs text-amber-300">
                          This mode applies when you click Start historical replay.
                        </p>
                      </Show>
                    </div>

                    <div
                      class={`rounded-md border px-4 py-4 ${
                        killSwitchEngaged()
                          ? "border-red-700 bg-red-950/30"
                          : "border-stone-800 bg-stone-950/70"
                      }`}
                    >
                      <div class="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                        <div>
                          <p class={`app-kicker ${killSwitchEngaged() ? "text-red-200" : ""}`}>
                            Emergency Kill Switch
                          </p>
                          <p class="mt-2 text-sm text-stone-300">
                            {killSwitchEngaged()
                              ? stringFromUnknown(runnerState().kill_switch_reason) ?? "Autonomous execution is disabled."
                              : "Clear. Autonomous actions still require a passing pre-trade risk assessment."}
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={busyAction() !== null}
                          onClick={() => handleKillSwitch(!killSwitchEngaged())}
                          class={`rounded-sm border px-4 py-2 text-sm font-semibold transition-colors disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500 ${
                            killSwitchEngaged()
                              ? "border-green-700 bg-green-950/30 text-green-200 hover:bg-green-950/60"
                              : "border-red-700 bg-red-950/30 text-red-200 hover:bg-red-950/60"
                          }`}
                        >
                          {busyAction() === "kill-switch-engage"
                            ? "Engaging..."
                            : busyAction() === "kill-switch-reset"
                              ? "Resetting..."
                              : killSwitchEngaged()
                                ? "Reset Kill Switch"
                                : "Engage Kill Switch"}
                        </button>
                      </div>
                    </div>

                    <Show when={(numberFromUnknown(shadowScorecard().total_decisions) ?? 0) > 0}>
                      <div class="app-subpanel px-4 py-4">
                        <div class="flex flex-col gap-2 md:flex-row md:items-end md:justify-between">
                          <div>
                            <p class="app-kicker">Shadow Scorecard</p>
                            <p class="mt-2 text-sm text-stone-300">
                              Durable summary of policy proposals that were intentionally not executed.
                            </p>
                          </div>
                          <p class="text-xs text-stone-500">
                            Last observation {formatTimestamp(stringFromUnknown(shadowScorecard().last_observed_at))}
                          </p>
                        </div>
                        <div class="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                          <div>
                            <p class="text-xs text-stone-500">Decisions</p>
                            <p class="mt-1 text-lg font-semibold text-stone-100">
                              {formatNumber(numberFromUnknown(shadowScorecard().total_decisions), 0)}
                            </p>
                          </div>
                          <div>
                            <p class="text-xs text-stone-500">Actionable</p>
                            <p class="mt-1 text-lg font-semibold text-stone-100">
                              {formatNumber(numberFromUnknown(shadowScorecard().actionable_decisions), 0)}
                            </p>
                          </div>
                          <div>
                            <p class="text-xs text-stone-500">Buy / Sell / Exit</p>
                            <p class="mt-1 text-sm font-semibold text-stone-100">
                              {formatNumber(numberFromUnknown(shadowScorecard().buy_proposals), 0)} /{" "}
                              {formatNumber(numberFromUnknown(shadowScorecard().sell_proposals), 0)} /{" "}
                              {formatNumber(numberFromUnknown(shadowScorecard().exit_proposals), 0)}
                            </p>
                          </div>
                          <div>
                            <p class="text-xs text-stone-500">Bull / Bear / Flat</p>
                            <p class="mt-1 text-sm font-semibold text-stone-100">
                              {formatNumber(numberFromUnknown(shadowScorecard().bullish_observations), 0)} /{" "}
                              {formatNumber(numberFromUnknown(shadowScorecard().bearish_observations), 0)} /{" "}
                              {formatNumber(numberFromUnknown(shadowScorecard().flat_observations), 0)}
                            </p>
                          </div>
                        </div>
                      </div>
                    </Show>

                    <Show when={pendingPolicyDecision()}>
                      {(pending) => (
                        <div id="paper-approval" tabindex="-1" class="scroll-mt-5 rounded-md border border-amber-700 bg-amber-950/30 px-4 py-4">
                          <div class="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
                            <div>
                              <div class="flex flex-wrap items-center gap-2">
                                <p class="app-kicker text-amber-200">Approval Required</p>
                                <span class="rounded-sm border border-amber-700 px-2 py-1 text-[10px] font-medium uppercase tracking-[0.16em] text-amber-200">
                                  {describeStatus(pending().action_label)}
                                </span>
                              </div>
                              <p class="mt-3 text-sm text-stone-200">{pending().rationale}</p>
                              <p class="mt-2 text-xs text-stone-400">
                                Proposed: {pending().actions.join(" → ")} · Signal {pending().signal > 0 ? "+" : ""}
                                {pending().signal} · {formatTimestamp(pending().observed_at)}
                              </p>
                            </div>
                            <div class="flex shrink-0 flex-wrap gap-2">
                              <button
                                type="button"
                                disabled={busyAction() !== null}
                                onClick={() => handlePolicyDecisionResolution(true)}
                                class="rounded-sm bg-green-400 px-4 py-2 text-sm font-semibold text-stone-950 transition-colors hover:bg-green-300 disabled:cursor-not-allowed disabled:bg-stone-800 disabled:text-stone-500"
                              >
                                {busyAction() === "decision-approve" ? "Approving..." : "Approve & Execute"}
                              </button>
                              <button
                                type="button"
                                disabled={busyAction() !== null}
                                onClick={() => handlePolicyDecisionResolution(false)}
                                class="rounded-sm border border-red-700 bg-red-950/30 px-4 py-2 text-sm font-medium text-red-200 transition-colors hover:bg-red-950/60 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                              >
                                {busyAction() === "decision-reject" ? "Rejecting..." : "Reject"}
                              </button>
                            </div>
                          </div>
                        </div>
                      )}
                    </Show>

                    <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                      <div class="app-subpanel px-4 py-3">
                        <p class="app-kicker">Bars Processed</p>
                        <p class="mt-2 text-sm font-semibold text-stone-100">
                          {formatNumber(numberFromUnknown(runnerState().bars_processed), 0)}
                        </p>
                      </div>
                      <div class="app-subpanel px-4 py-3">
                        <p class="app-kicker">Last Candle</p>
                        <p class="mt-2 text-sm font-semibold text-stone-100">
                          {formatTimestamp(stringFromUnknown(runnerState().last_candle_time))}
                        </p>
                      </div>
                      <div class="app-subpanel px-4 py-3">
                        <p class="app-kicker">Last Price</p>
                        <p class="mt-2 text-sm font-semibold text-stone-100">
                          {formatNumber(numberFromUnknown(runnerState().last_price), 4)}
                        </p>
                      </div>
                      <div class="app-subpanel px-4 py-3">
                        <p class="app-kicker">Runner Error</p>
                        <p class="mt-2 text-sm font-semibold text-stone-100">
                          {stringFromUnknown(runnerState().last_error) ?? "none"}
                        </p>
                      </div>
                    </div>

                    <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-[1fr_1fr_180px]">
                      <label class="block space-y-1.5">
                        <span class="app-kicker">Replay start</span>
                        <input
                          type="datetime-local"
                          value={runnerStartDate()}
                          onInput={(event) => setRunnerStartDate(event.currentTarget.value)}
                          class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                        />
                      </label>
                      <label class="block space-y-1.5">
                        <span class="app-kicker">Replay end</span>
                        <input
                          type="datetime-local"
                          value={runnerEndDate()}
                          onInput={(event) => setRunnerEndDate(event.currentTarget.value)}
                          class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                        />
                      </label>
                      <label class="block space-y-1.5">
                        <span class="app-kicker">Poll ms</span>
                        <input
                          type="number"
                          min="100"
                          max="60000"
                          value={runnerPollInterval()}
                          onInput={(event) => setRunnerPollInterval(event.currentTarget.value)}
                          class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                        />
                      </label>
                    </div>

                    <label class="inline-flex items-center gap-2 text-xs text-stone-400">
                      <input
                        type="checkbox"
                        checked={runnerResetCursor()}
                        onChange={(event) => setRunnerResetCursor(event.currentTarget.checked)}
                        class="rounded border-stone-700 bg-stone-950 text-stone-100"
                      />
                      Reset the bar cursor when starting.
                    </label>

                    <dl class="grid gap-x-6 gap-y-3 rounded-sm border border-white/10 px-4 py-3 sm:grid-cols-[minmax(0,1.6fr)_auto_minmax(0,1fr)]">
                      <div class="min-w-0">
                        <dt class="app-kicker">Window</dt>
                        <dd class="app-data mt-1 text-sm text-stone-100">
                          {replayStart().value ? formatReplayBound(replayStart().value!) : "First stored candle"}
                          {" → "}
                          {replayEnd().value ? formatReplayBound(replayEnd().value!) : "Latest stored candle"}
                        </dd>
                        <Show when={replayWindowNote()}>
                          {(note) => <dd class="mt-1 text-xs text-stone-500">{note()}</dd>}
                        </Show>
                      </div>
                      <div>
                        <dt class="app-kicker">Mode</dt>
                        <dd class="mt-1">
                          <span
                            class={`inline-flex rounded-sm border px-2 py-0.5 text-xs font-medium ${policyModeTone(
                              runnerPolicyMode(),
                            )}`}
                          >
                            {policyModeLabel(runnerPolicyMode())}
                          </span>
                        </dd>
                      </div>
                      <div>
                        <dt class="app-kicker">Cursor</dt>
                        <dd class="mt-1 text-sm text-stone-300">
                          {runnerResetCursor() || barsProcessed() === 0
                            ? "From the window's first candle"
                            : `Continues after bar ${barsProcessed()}`}
                        </dd>
                      </div>
                    </dl>

                    <div class="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={busyAction() === "runner-start" || Boolean(replayStartBlockedReason())}
                        onClick={handleRunnerStart}
                        class="rounded-sm bg-stone-100 px-4 py-2 text-sm font-semibold text-stone-950 transition-colors hover:bg-white disabled:cursor-not-allowed disabled:bg-stone-800 disabled:text-stone-500"
                      >
                        {busyAction() === "runner-start" ? "Starting..." : "Start historical replay"}
                      </button>
                      <button
                        type="button"
                        disabled={busyAction() === "runner-pause"}
                        onClick={handleRunnerPause}
                        class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                      >
                        {busyAction() === "runner-pause" ? "Pausing..." : "Pause replay"}
                      </button>
                      <div class="flex items-center gap-2 rounded-sm border border-stone-700 px-2 py-1.5">
                        <input
                          type="number"
                          min="1"
                          max="500"
                          value={runnerStepCount()}
                          onInput={(event) => setRunnerStepCount(event.currentTarget.value)}
                          class="w-20 bg-transparent px-2 py-1 text-sm text-stone-100 outline-none"
                        />
                        <button
                          type="button"
                          disabled={
                            busyAction() === "runner-step" ||
                            Boolean(pendingPolicyDecision()) ||
                            killSwitchEngaged() ||
                            !["ready", "paused", "running"].includes(entry().status) ||
                            runnerState().mode === "running" ||
                            candidate()?.lifecycle_status === "rejected" ||
                            forwardModeBlocked(activePolicyMode())
                          }
                          onClick={handleRunnerStep}
                          class="rounded-sm border border-stone-700 px-3 py-1.5 text-xs font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:text-stone-500"
                        >
                          {busyAction() === "runner-step" ? "Stepping..." : "Step Bars"}
                        </button>
                      </div>
                    </div>
                    <Show when={replayStartBlockedReason()}>
                      {(reason) => <p class="text-xs text-amber-300">{reason()}</p>}
                    </Show>
                    <div role="status" aria-live="polite" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-stone-400">
                      <span class="inline-flex items-center gap-2">
                        <span
                          aria-hidden="true"
                          class={`h-1.5 w-1.5 rounded-full ${replayRunning() ? "bg-emerald-400" : "bg-stone-500"}`}
                        />
                        {replayProgress()}
                      </span>
                      <span aria-hidden="true" class="text-stone-700">·</span>
                      <span class={pendingPolicyDecision() ? "text-amber-200" : ""}>{decisionProgress()}</span>
                    </div>
                  </div>

                  <div id="paper-decision-trace" tabindex="-1" class="scroll-mt-5 rounded-md border border-stone-800 bg-stone-950/60">
                    <div class="flex flex-col gap-2 border-b border-stone-800 px-4 py-4 md:flex-row md:items-end md:justify-between">
                      <div>
                        <p class="app-kicker">Decision Trace</p>
                        <p class="mt-2 text-sm text-stone-400">
                          Versioned policy proposals, execution status, and operator resolutions.
                        </p>
                      </div>
                      <span class="text-xs text-stone-500">{policyDecisions().length} recent decisions</span>
                    </div>
                    <Show
                      when={policyDecisions().length > 0}
                      fallback={
                        <div class="px-4 py-6 text-sm text-stone-500">
                          Start historical replay or step bars to create the first policy decision.
                        </div>
                      }
                    >
                      <div class="divide-y divide-stone-800">
                        <For each={policyDecisions()}>
                          {(decision) => (
                            <article class="px-4 py-4">
                              <div class="flex flex-col gap-3 md:flex-row md:items-start md:justify-between">
                                <div>
                                  <div class="flex flex-wrap items-center gap-2">
                                    <span class="text-sm font-semibold text-stone-100">
                                      {describeStatus(decision.action_label)}
                                    </span>
                                    <span
                                      class={`rounded-sm border px-2 py-1 text-[10px] font-medium uppercase tracking-[0.16em] ${decisionStatusTone(
                                        decision.status,
                                      )}`}
                                    >
                                      {describeStatus(decision.status)}
                                    </span>
                                    <span class={`rounded-sm border px-2 py-1 text-[10px] ${policyModeTone(decision.policy_mode)}`}>
                                      {policyModeLabel(decision.policy_mode)}
                                    </span>
                                  </div>
                                  <p class="mt-3 text-sm text-stone-300">{decision.rationale}</p>
                                  <p class="mt-2 text-xs text-stone-500">
                                    Proposed {decision.actions.length > 0 ? decision.actions.join(" → ") : "no order"}
                                    {" · "}signal {decision.signal > 0 ? "+" : ""}{decision.signal}
                                    {" · "}bar {decision.observation?.bar_index ?? "n/a"}
                                  </p>
                                  <Show when={decision.resolved_by}>
                                    <p class="mt-2 text-xs text-stone-400">
                                      Resolved by {decision.resolved_by} at {formatTimestamp(decision.resolved_at)}
                                    </p>
                                  </Show>
                                  <Show when={decision.risk_assessment?.status === "blocked"}>
                                    <div class="mt-3 rounded-sm border border-red-800 bg-red-950/20 px-3 py-2 text-xs text-red-200">
                                      <For each={decision.risk_assessment?.violations ?? []}>
                                        {(violation) => <p>{violation}</p>}
                                      </For>
                                    </div>
                                  </Show>
                                  <Show when={decision.risk_assessment?.status === "approved"}>
                                    <p class="mt-2 text-xs text-green-300">Pre-trade risk approved.</p>
                                  </Show>
                                </div>
                                <div class="shrink-0 text-right text-xs text-stone-500">
                                  <p>{formatTimestamp(decision.observed_at)}</p>
                                  <p class="mt-1 font-mono">
                                    {decision.policy_name} v{decision.policy_version}
                                  </p>
                                  <p class="mt-1 font-mono text-stone-600">{decision.decision_id.slice(0, 8)}</p>
                                </div>
                              </div>
                            </article>
                          )}
                        </For>
                      </div>
                    </Show>
                  </div>

                  <div class="grid gap-3 md:grid-cols-2">
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Session setup</p>
                      <div class="mt-3 flex items-center gap-2">
                        <Show
                          when={firmLogoSrc(entry().prop_firm_rules.name)}
                          fallback={<p class="text-sm text-stone-300">Prop preset: {entry().prop_firm_rules.name}</p>}
                        >
                          <FirmLogo firmName={entry().prop_firm_rules.name} heightClass="h-5" />
                        </Show>
                      </div>
                      <p class="mt-1 text-sm text-stone-300">
                        Commission per {entry().pricing_model === "per_tick" ? "contract" : "position"} · {formatCurrency(entry().commission)}
                      </p>
                      <p class="mt-1 text-sm text-stone-300">
                        {entry().pricing_model === "per_tick" ? "Value per tick" : "Legacy value per point"} · {formatCurrency(entry().tick_value)}
                      </p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Current position</p>
                      <p class="mt-3 text-sm text-stone-300">
                        {positionLabel(
                          stringFromUnknown(currentPosition().side),
                          numberFromUnknown(currentPosition().quantity) ??
                            numberFromUnknown(currentPosition().contracts),
                        )}
                      </p>
                      <p class="mt-1 text-sm text-stone-300">
                        Entry: {formatTimestamp(stringFromUnknown(currentPosition().entry_time))}
                      </p>
                      <p class="mt-1 text-sm text-stone-300">
                        Mark: {formatNumber(numberFromUnknown(currentPosition().mark_price), 4)}
                      </p>
                      <p class="mt-1 text-sm text-stone-300">
                        Unrealized: {formatCurrency(numberFromUnknown(currentPosition().unrealized_pnl), true)}
                      </p>
                    </div>
                  </div>

                  <div class="grid gap-3 md:grid-cols-3">
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Synthetic Book</p>
                      <p class="mt-2 text-sm font-semibold text-stone-100">
                        {quoteLabel(lastQuote())}
                      </p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Resting Orders</p>
                      <div class="mt-2 space-y-2">
                        <Show
                          when={activeOrders().length > 0}
                          fallback={<p class="text-sm font-semibold text-stone-100">No resting order.</p>}
                        >
                          <For each={activeOrders()}>
                            {(order) => (
                              <p class="rounded-sm border border-stone-800 bg-stone-950/70 px-3 py-2 text-sm font-semibold text-stone-100">
                                {orderLabel(order)}
                              </p>
                            )}
                          </For>
                        </Show>
                      </div>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Model</p>
                      <p class="mt-2 text-sm font-semibold text-stone-100">
                        {formatNumber(numberFromUnknown(entry().tick_size), 4)} tick / {formatNumber(numberFromUnknown(entry().spread_ticks), 0)} base spread / {formatNumber(numberFromUnknown(lastQuote().spread_ticks) ?? numberFromUnknown(entry().spread_ticks), 0)} live / {formatRestingFillMode(stringFromUnknown(entry().resting_fill_mode))}
                      </p>
                    </div>
                  </div>

                  <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Entry Mix</p>
                      <p class="mt-2 text-sm font-semibold text-stone-100">
                        {executionAnalytics()
                          ? `${executionAnalytics()!.summary.makerEntries} limit / ${executionAnalytics()!.summary.takerEntries} market`
                          : "0 / 0"}
                      </p>
                      <p class="mt-1 text-xs text-stone-500">How the session has been getting in.</p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Exit Mix</p>
                      <p class="mt-2 text-sm font-semibold text-stone-100">
                        {executionAnalytics()
                          ? `${executionAnalytics()!.summary.makerExits} limit / ${executionAnalytics()!.summary.takerExits} market`
                          : "0 / 0"}
                      </p>
                      <p class="mt-1 text-xs text-stone-500">Resting exits now count as limit closes too.</p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Avg Entry Slip</p>
                      <p
                        class={`mt-2 text-sm font-semibold ${
                          (executionAnalytics()?.summary.avgEntrySlippageTicks ?? 0) < 0
                            ? "text-green-300"
                            : (executionAnalytics()?.summary.avgEntrySlippageTicks ?? 0) > 0
                              ? "text-red-300"
                              : "text-stone-100"
                        }`}
                      >
                        {formatTicks(executionAnalytics()?.summary.avgEntrySlippageTicks)}
                      </p>
                      <p class="mt-1 text-xs text-stone-500">Versus the synthetic reference on that fill.</p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Avg Exit Slip</p>
                      <p
                        class={`mt-2 text-sm font-semibold ${
                          (executionAnalytics()?.summary.avgExitSlippageTicks ?? 0) < 0
                            ? "text-green-300"
                            : (executionAnalytics()?.summary.avgExitSlippageTicks ?? 0) > 0
                              ? "text-red-300"
                              : "text-stone-100"
                        }`}
                      >
                        {formatTicks(executionAnalytics()?.summary.avgExitSlippageTicks)}
                      </p>
                      <p class="mt-1 text-xs text-stone-500">Reversal exits count now too, not just manual flatten.</p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Closed Fills</p>
                      <p class="mt-2 text-sm font-semibold text-stone-100">
                        {executionAnalytics()?.summary.totalExits ?? 0}
                      </p>
                      <p class="mt-1 text-xs text-stone-500">Matched against the session trade log.</p>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="app-kicker">Tape Coverage</p>
                      <p class="mt-2 text-sm font-semibold text-stone-100">
                        {executionAnalytics()?.summary.totalFills ?? 0} fills
                      </p>
                      <p class="mt-1 text-xs text-stone-500">Markouts stay n/a here until we persist bar-level fill history.</p>
                    </div>
                  </div>

                  <textarea
                    value={executionNote()}
                    onInput={(event) => setExecutionNote(event.currentTarget.value)}
                    rows={2}
                    placeholder="Optional execution note..."
                    class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                  />

                  <div class="grid gap-3 md:grid-cols-[180px_1fr]">
                    <input
                      type="number"
                      min="1"
                      step="1"
                      value={entryQuantity()}
                      onInput={(event) => {
                        const next = Number(event.currentTarget.value);
                        setEntryQuantity(Number.isFinite(next) && next > 0 ? next : 1);
                      }}
                      placeholder="Contracts"
                      class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                    />
                    <div class="rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-400">
                      Use this size for lift, hit, and join orders.
                    </div>
                  </div>

                  <div class="grid gap-3 md:grid-cols-[1fr_1fr_180px]">
                    <input
                      type="number"
                      step="0.01"
                      value={bracketStopPrice()}
                      onInput={(event) => setBracketStopPrice(event.currentTarget.value)}
                      placeholder="Bracket stop"
                      class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                    />
                    <input
                      type="number"
                      step="0.01"
                      value={bracketTargetPrice()}
                      onInput={(event) => setBracketTargetPrice(event.currentTarget.value)}
                      placeholder="Bracket target"
                      class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                    />
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || !hasOpenPosition() || hasActiveOrder()}
                      onClick={handleAttachBracket}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Attach Bracket
                    </button>
                  </div>

                  <div class="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={busyAction() === "execute"}
                      onClick={() => handleExecution("lift_ask")}
                      class="rounded-sm bg-green-400 px-4 py-2 text-sm font-semibold text-stone-950 transition-colors hover:bg-green-300 disabled:cursor-not-allowed disabled:bg-stone-800 disabled:text-stone-500"
                    >
                      MKT BUY
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute"}
                      onClick={() => handleExecution("hit_bid")}
                      class="rounded-sm bg-rose-500 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-rose-400 disabled:cursor-not-allowed disabled:bg-stone-800 disabled:text-stone-500"
                    >
                      MKT SELL
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || hasOpenPosition() || hasActiveOrder()}
                      onClick={() => handleExecution("join_bid")}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Join Bid
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || hasOpenPosition() || hasActiveOrder()}
                      onClick={() => handleExecution("join_ask")}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Join Ask
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || !hasOpenPosition() || hasActiveOrder()}
                      onClick={() => handleExecution("rest_exit")}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Rest Exit
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || !hasSingleActiveOrder()}
                      onClick={() => handleExecution("replace")}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Replace
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || !hasActiveOrder()}
                      onClick={() => handleExecution("cancel")}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={busyAction() === "execute" || (!hasOpenPosition() && !hasActiveOrder())}
                      onClick={() => handleExecution("flatten")}
                      class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                    >
                      Flatten
                    </button>
                    <Show when={hasOpenPosition()}>
                    <span class="rounded-sm border border-stone-700 px-3 py-2 text-xs text-stone-400">
                      Position is open, so `flatten` uses the synthetic opposite side.
                    </span>
                    </Show>
                  </div>
                </section>

                <section class="app-panel app-panel-section space-y-4">
                  <div class="space-y-2">
                    <p class="app-kicker">Manual Event Log</p>
                  </div>

                  <div class="grid gap-3 md:grid-cols-[200px_1fr]">
                    <input
                      value={eventType()}
                      onInput={(event) => setEventType(event.currentTarget.value)}
                      placeholder="operator_note"
                      class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                    />
                    <textarea
                      value={eventSummary()}
                      onInput={(event) => setEventSummary(event.currentTarget.value)}
                      rows={3}
                      placeholder="Add a real session note..."
                      class="w-full rounded-sm border border-stone-700 bg-stone-950 px-4 py-3 text-sm text-stone-100 outline-none transition-colors focus:border-stone-500"
                    />
                  </div>

                  <button
                    type="button"
                    disabled={busyAction() === "event-save"}
                    onClick={handleEventSave}
                    class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-100 transition-colors hover:border-stone-500 hover:bg-stone-900 disabled:cursor-not-allowed disabled:border-stone-800 disabled:bg-stone-900 disabled:text-stone-500"
                  >
                    {busyAction() === "event-save" ? "Saving event..." : "Save Event"}
                  </button>

                  <div class="rounded-md border border-stone-800 bg-stone-950/60">
                    <div class="border-b border-stone-800 px-4 py-4">
                      <p class="app-kicker">Execution Tape</p>
                      <p class="mt-1 text-sm text-stone-400">
                        Recent fills and order lifecycle pulled out of the paper event trail.
                      </p>
                    </div>
                    <table class="w-full text-sm">
                      <thead class="text-xs text-stone-400">
                        <tr>
                          <th class="p-3 text-left">Time</th>
                          <th class="p-3 text-left">Action</th>
                          <th class="p-3 text-left">Role</th>
                          <th class="p-3 text-right">Price</th>
                          <th class="p-3 text-right">Slip</th>
                          <th class="p-3 text-left">Note</th>
                        </tr>
                      </thead>
                      <tbody>
                        <Show
                          when={(executionAnalytics()?.tape.length ?? 0) > 0}
                          fallback={
                            <tr class="border-t border-stone-800">
                              <td class="p-4 text-stone-500" colSpan={6}>
                                No paper execution events yet.
                              </td>
                            </tr>
                          }
                        >
                          <For each={[...(executionAnalytics()?.tape ?? [])].reverse().slice(0, 12)}>
                            {(row) => (
                              <tr class="border-t border-stone-800 transition-colors hover:bg-stone-900/70">
                                <td class="p-3 font-mono text-xs text-stone-400">{formatTimestamp(row.time)}</td>
                                <td class="p-3 text-stone-200">
                                  {row.action}
                                  <Show when={row.side}>
                                    <span class="ml-2 text-xs uppercase tracking-[0.18em] text-stone-500">
                                      {row.side}
                                    </span>
                                  </Show>
                                </td>
                                <td class="p-3 text-stone-400">
                                  {row.role === "n/a" ? row.category : `${row.role} ${row.liquidity}`}
                                </td>
                                <td class="p-3 text-right font-mono text-stone-200">
                                  {row.price === null ? "n/a" : row.price.toFixed(2)}
                                </td>
                                <td
                                  class={`p-3 text-right font-mono ${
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
                                <td class="p-3 text-stone-400">{row.note ?? " "}</td>
                              </tr>
                            )}
                          </For>
                        </Show>
                      </tbody>
                    </table>
                  </div>

                  <div class="space-y-3">
                    <Show
                      when={(events() ?? []).length > 0}
                      fallback={
                        <div class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-6 text-sm text-stone-500">
                          No events yet.
                        </div>
                      }
                    >
                      <For each={[...(events() ?? [])].reverse()}>
                        {(event) => (
                          <article class="rounded-md border border-stone-800 bg-stone-950/60 px-4 py-4">
                            <div class="flex flex-wrap items-center gap-2">
                              <span class="rounded-sm border border-stone-700 px-2 py-1 text-[10px] font-medium uppercase tracking-[0.18em] text-stone-300">
                                {event.event_type.replace(/_/g, " ")}
                              </span>
                              <span class="text-xs text-stone-500">{event.actor}</span>
                            </div>
                            <p class="mt-3 text-sm text-stone-200">{event.summary}</p>
                            <Show
                              when={
                                !event.event_type.startsWith("policy_decision") &&
                                Object.keys(event.payload ?? {}).length > 0
                              }
                            >
                              <pre class="mt-3 overflow-x-auto rounded-md border border-stone-800 bg-stone-950 px-4 py-3 text-xs text-stone-400">
                                {formatJson(event.payload)}
                              </pre>
                            </Show>
                            <p class="mt-3 text-xs text-stone-500">{formatTimestamp(event.created_at)}</p>
                          </article>
                        )}
                      </For>
                    </Show>
                  </div>
                </section>
              </div>

              <div class="space-y-6">
                <section class="app-panel app-panel-section space-y-4">
                  <div class="space-y-2">
                    <p class="app-kicker">Runtime Snapshot</p>
                  </div>
                  <div class="space-y-4">
                    <div class="grid gap-3 md:grid-cols-2">
                      <div class="app-subpanel px-4 py-4">
                        <p class="text-sm font-medium text-stone-100">Prop state</p>
                        <p class="mt-3 text-sm text-stone-300">
                          Evaluation · {guardrailState().daily_loss_breached || guardrailState().drawdown_breached
                            ? "Breached" : incompleteDrawdown() ? "Incomplete" : guardrailState().passed ? "Passed" : "In progress"}
                        </p>
                        <p class="mt-1 text-sm text-stone-300">
                          Drawdown · {incompleteDrawdown() ? "Incomplete equity timestamps" : guardrailState().drawdown_breached ? "Breached" : "Within limit"}
                        </p>
                        <p class="mt-1 text-sm text-stone-300">
                          Daily loss breached: {String(Boolean(guardrailState().daily_loss_breached))}
                        </p>
                        <p class="mt-1 text-sm text-stone-300">
                          Profit target hit: {String(Boolean(guardrailState().profit_target_hit))}
                        </p>
                      </div>
                      <div class="app-subpanel px-4 py-4">
                        <p class="text-sm font-medium text-stone-100">Performance</p>
                        <p class="mt-3 text-sm text-stone-300">
                          Profit factor: {formatProfitFactor(numberFromUnknown(metricsSnapshot().profit_factor))}
                        </p>
                        <p class="mt-1 text-sm text-stone-300">
                          Max drawdown: {formatPercent(numberFromUnknown(metricsSnapshot().max_drawdown), 2)}
                        </p>
                        <p class="mt-1 text-sm text-stone-300">
                          Best trade: {formatCurrency(numberFromUnknown(metricsSnapshot().best_trade), true)}
                        </p>
                        <p class="mt-1 text-sm text-stone-300">
                          Worst trade: {formatCurrency(numberFromUnknown(metricsSnapshot().worst_trade), true)}
                        </p>
                      </div>
                    </div>

                    <div class="app-subpanel px-4 py-4">
                      <div class="flex items-center justify-between gap-3">
                        <p class="text-sm font-medium text-stone-100">Closed trades</p>
                        <span class="text-xs text-stone-500">{tradeLog().length} total</span>
                      </div>
                      <Show
                        when={tradeLog().length > 0}
                        fallback={<p class="mt-3 text-sm text-stone-500">No closed paper trades yet.</p>}
                      >
                        <div class="mt-3 space-y-3">
                          <For each={[...tradeLog()].reverse().slice(0, 6)}>
                            {(trade: Trade) => (
                              <article class="rounded-md border border-stone-800 bg-stone-950 px-4 py-3">
                                <div class="flex flex-wrap items-center justify-between gap-2">
                                  <span class="text-sm font-medium text-stone-100">
                                    {formatTradeLabel(trade.side, trade.quantity)}
                                  </span>
                                  <span
                                    class={`text-sm font-semibold ${
                                      trade.pnl >= 0 ? "text-green-300" : "text-red-300"
                                    }`}
                                  >
                                    {formatCurrency(trade.pnl, true)}
                                  </span>
                                </div>
                                <p class="mt-2 text-xs text-stone-500">
                                  {formatTimestamp(trade.entry_time)}
                                  {" -> "}
                                  {formatTimestamp(trade.exit_time)}
                                </p>
                                <p class="mt-1 text-xs text-stone-500">
                                  {formatNumber(trade.entry_price, 4)}
                                  {" -> "}
                                  {formatNumber(trade.exit_price, 4)}
                                </p>
                              </article>
                            )}
                          </For>
                        </div>
                      </Show>
                    </div>

                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Current position</p>
                      <pre class="mt-3 overflow-x-auto text-xs text-stone-400">
                        {formatJson(entry().current_position)}
                      </pre>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Trade log</p>
                      <pre class="mt-3 overflow-x-auto text-xs text-stone-400">
                        {JSON.stringify(entry().trade_log, null, 2)}
                      </pre>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Equity history</p>
                      <pre class="mt-3 overflow-x-auto text-xs text-stone-400">
                        {JSON.stringify(entry().equity_observations?.length === entry().equity_curve.length
                          ? entry().equity_observations : entry().equity_curve, null, 2)}
                      </pre>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Metrics snapshot</p>
                      <pre class="mt-3 overflow-x-auto text-xs text-stone-400">
                        {formatJson(entry().metrics_snapshot)}
                      </pre>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Guardrail state</p>
                      <pre class="mt-3 overflow-x-auto text-xs text-stone-400">
                        {formatJson(entry().guardrail_state)}
                      </pre>
                    </div>
                    <div class="app-subpanel px-4 py-4">
                      <p class="text-sm font-medium text-stone-100">Guardrails snapshot</p>
                      <pre class="mt-3 overflow-x-auto text-xs text-stone-400">
                        {formatJson(entry().guardrails)}
                      </pre>
                    </div>
                  </div>
                </section>
              </div>
            </section>
          </div>
        )}
      </Show>
    </AppShell>
  );
}
