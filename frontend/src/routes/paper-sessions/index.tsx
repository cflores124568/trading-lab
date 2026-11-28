import { A } from "@solidjs/router";
import { createMemo, createResource, createSignal, For, Match, Show, Switch } from "solid-js";
import { ArrowRight, Beaker, CandlestickChart, ListChecks, Play, Plus } from "lucide-solid";
import AppShell from "../../components/AppShell";
import DataLoadError from "../../components/DataLoadError";
import PaperReplaySample from "../../components/PaperReplaySample";
import EmptyState from "../../components/EmptyState";
import WorkspaceContextBadge from "../../components/workspace/WorkspaceContextBadge";
import { fetchCandidates, fetchExperiments, fetchPaperSessions } from "../../services/api";
import {
  resolvePaperSetup,
  type PaperSetupStep,
  type PaperSetupStepKind,
} from "../../services/paperSetup";

function describeStatus(status: string): string {
  return status.replace(/_/g, " ");
}

function statusTone(status: string): string {
  switch (status) {
    case "running":
      return "border-amber-700 bg-amber-950/40 text-amber-200";
    case "ready":
      return "border-green-700 bg-green-950/40 text-green-200";
    case "paused":
      return "border-stone-700 bg-stone-900 text-stone-200";
    case "stopped":
      return "border-stone-800 bg-stone-950/70 text-stone-300";
    case "failed":
      return "border-red-700 bg-red-950/40 text-red-200";
    default:
      return "border-violet-700 bg-violet-950/40 text-violet-200";
  }
}

function runnerHealthTone(health: string): string {
  switch (health) {
    case "healthy":
      return "border-amber-700 bg-amber-950/40 text-amber-200";
    case "quiet":
      return "border-green-700 bg-green-950/40 text-green-200";
    case "paused":
      return "border-stone-700 bg-stone-900 text-stone-200";
    case "failed":
      return "border-red-700 bg-red-950/40 text-red-200";
    case "drift":
      return "border-violet-700 bg-violet-950/40 text-violet-200";
    case "observed":
      return "border-green-700 bg-green-950/40 text-green-200";
    default:
      return "border-stone-700 bg-stone-900 text-stone-300";
  }
}

function runnerHealthLabel(health: string): string {
  switch (health) {
    case "healthy":
      return "healthy";
    case "quiet":
      return "quiet";
    case "paused":
      return "paused";
    case "failed":
      return "failed";
    case "drift":
      return "drift";
    case "observed":
      return "observed";
    default:
      return "idle";
  }
}

function formatTimestamp(value?: string | null): string {
  if (!value) {
    return "n/a";
  }

  return new Date(value).toLocaleString();
}

function formatRunnerAction(value?: string | null): string {
  if (!value) {
    return "none";
  }

  return value.replace(/_/g, " ");
}

function formatRunnerParity(value?: boolean | null): string {
  if (value === true) {
    return "pass";
  }
  if (value === false) {
    return "fail";
  }
  return "n/a";
}

function setupStepIcon(kind: PaperSetupStepKind) {
  switch (kind) {
    case "continue_setup":
      return <ListChecks size={15} />;
    case "create_experiment":
      return <Plus size={15} />;
    default:
      return <Beaker size={15} />;
  }
}

// One choice renders as the primary button; several render as a short list
// under the same label so the user picks which candidate or experiment to open.
function PaperSetupAction(props: { step: PaperSetupStep }) {
  return (
    <Show
      when={props.step.choices.length === 1 ? props.step.choices[0] : null}
      fallback={
        <div class="space-y-2">
          <p class="flex items-center gap-2 text-sm font-semibold text-stone-100">
            {setupStepIcon(props.step.kind)}
            {props.step.label}
          </p>
          <For each={props.step.choices}>
            {(choice) => (
              <A
                href={choice.href}
                class="app-subpanel app-panel-interactive flex items-center justify-between gap-3 px-3 py-2.5"
              >
                <span class="min-w-0">
                  <span class="block truncate text-sm font-medium text-stone-100">{choice.label}</span>
                  <span class="mt-0.5 block truncate text-xs text-stone-500">{choice.detail}</span>
                </span>
                <ArrowRight size={14} class="shrink-0 text-stone-500" />
              </A>
            )}
          </For>
          <Show when={props.step.totalChoices > props.step.choices.length && props.step.overflowHref}>
            {(href) => (
              <A href={href()} class="block text-xs text-stone-400 transition-colors hover:text-stone-200">
                View all {props.step.totalChoices}
              </A>
            )}
          </Show>
        </div>
      }
    >
      {(choice) => (
        <A href={choice().href} class="app-button-primary gap-2">
          {setupStepIcon(props.step.kind)}
          {props.step.label}
          <ArrowRight size={15} />
        </A>
      )}
    </Show>
  );
}

export default function PaperSessionListPage() {
  const [sessions, { refetch }] = createResource(fetchPaperSessions);
  const [showSample, setShowSample] = createSignal(false);
  const sessionsEmpty = () =>
    !sessions.loading && !sessions.error && (sessions() ?? []).length === 0;

  // Setup progress only matters for an empty account, so returning users never
  // make these two list calls.
  const [candidates, { refetch: refetchCandidates }] = createResource(sessionsEmpty, () =>
    fetchCandidates(),
  );
  const [experiments, { refetch: refetchExperiments }] = createResource(sessionsEmpty, () =>
    fetchExperiments(),
  );
  const setup = createMemo(() =>
    resolvePaperSetup(
      {
        value: candidates.loading || candidates.error ? undefined : candidates(),
        error: candidates.error,
      },
      {
        value: experiments.loading || experiments.error ? undefined : experiments(),
        error: experiments.error,
      },
    ),
  );
  const setupStep = () => {
    const current = setup();
    return current.status === "ready" ? current.step : null;
  };
  const setupError = () => {
    const current = setup();
    return current.status === "error" ? current : null;
  };

  return (
    <AppShell
      title="Paper Sessions"
      subtitle="Replay strategies on historical market data."
      actions={
        <>
          <A
            href="/paper-sessions/guide"
            class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
          >
            Paper Trading Guide
          </A>
          <A
            href="/candidates"
            class="rounded-sm border border-stone-700 px-4 py-2 text-sm font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
          >
            Candidate Registry
          </A>
        </>
      }
    >
      <div class="mx-auto w-full max-w-5xl space-y-4">
        <WorkspaceContextBadge />

        <Show when={!sessions.error} fallback={<div role="alert" class="app-panel p-5">Sessions could not load. <button class="underline" onClick={() => void refetch()}>Try again</button></div>}>
          <Show when={!sessions.loading} fallback={<div class="app-panel h-40 animate-pulse" />}>
            <Show
              when={(sessions() ?? []).length > 0}
              fallback={
                <div class="space-y-4">
                  <EmptyState
                    icon={<CandlestickChart size={18} />}
                    title="Set up paper trading"
                    description={
                      <>
                        <p>Choose a strategy and replay it on historical market data with simulated money.</p>
                        <Show when={setupStep()}>
                          {(step) => <p class="mt-3 text-stone-300">{step().hint}</p>}
                        </Show>
                        <Show when={setupError()}>
                          {(failure) => (
                            <div class="mt-4">
                              <DataLoadError
                                title="Couldn't check your setup progress"
                                error={failure().error}
                                onRetry={
                                  failure().source === "candidates" ? refetchCandidates : refetchExperiments
                                }
                              />
                            </div>
                          )}
                        </Show>
                      </>
                    }
                    actions={
                      <>
                        <Switch>
                          <Match when={setupStep()}>
                            {(step) => <PaperSetupAction step={step()} />}
                          </Match>
                          <Match when={setup().status === "loading"}>
                            <div role="status" aria-label="Checking setup progress" class="app-skeleton h-10" />
                          </Match>
                        </Switch>
                        <button class="app-button-secondary gap-2" aria-expanded={showSample()} onClick={() => setShowSample(!showSample())}>
                          <Play size={14} /> {showSample() ? "Close sample replay" : "Explore a sample replay"}
                        </button>
                        <A
                          href="/paper-sessions/guide"
                          class="mt-1 text-center text-xs text-stone-400 transition-colors hover:text-stone-200 hover:underline"
                        >
                          Read the paper trading guide
                        </A>
                      </>
                    }
                  />
                  <Show when={showSample()}><PaperReplaySample /></Show>
                </div>
              }
            >
              <div class="space-y-3">
                <For each={sessions()}>
                  {(session) => (
                    <div class="app-panel px-5 py-4">
                      <div class="flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
                        <div class="space-y-2">
                          <div class="flex flex-wrap items-center gap-2">
                            <p class="text-sm font-semibold text-stone-100">{session.name}</p>
                            <span
                              class={`rounded-sm border px-2.5 py-1 text-[10px] font-medium uppercase tracking-[0.18em] ${statusTone(
                                session.status,
                              )}`}
                            >
                              {describeStatus(session.status)}
                            </span>
                          </div>
                          <p class="text-xs uppercase tracking-[0.18em] text-stone-500">
                            {session.symbol} · {session.interval}
                          </p>
                          <p class="text-sm text-stone-400">
                            Last event {formatTimestamp(session.last_event_at)} · updated{" "}
                            {formatTimestamp(session.updated_at)}
                          </p>
                          <p class="text-xs text-stone-500">
                            Candidate <code>{session.candidate_id.slice(0, 8)}</code>
                          </p>
                        </div>

                        <div class="space-y-3 xl:min-w-[520px]">
                          <div class="flex flex-wrap items-center gap-2 xl:justify-end">
                            <span
                              class={`rounded-sm border px-2.5 py-1 text-[10px] font-medium uppercase tracking-[0.18em] ${runnerHealthTone(
                                session.runner_health,
                              )}`}
                            >
                              {runnerHealthLabel(session.runner_health)}
                            </span>
                            <span
                              class={`rounded-sm border px-2.5 py-1 text-[10px] font-medium uppercase tracking-[0.18em] ${statusTone(
                                session.status,
                              )}`}
                            >
                              {describeStatus(session.status)}
                            </span>
                          </div>

                          <div class="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
                            <div class="app-subpanel px-4 py-3">
                              <p class="app-kicker">Cursor</p>
                              <p class="mt-2 text-sm font-semibold text-stone-100">
                                {session.runner_bars_processed} bars
                              </p>
                              <p class="mt-1 text-xs text-stone-500">
                                {formatTimestamp(session.runner_last_candle_time ?? session.last_bar_time)}
                              </p>
                            </div>
                            <div class="app-subpanel px-4 py-3">
                              <p class="app-kicker">Latest Action</p>
                              <p class="mt-2 text-sm font-semibold text-stone-100">
                                {formatRunnerAction(session.runner_last_action)}
                              </p>
                            </div>
                            <div class="app-subpanel px-4 py-3">
                              <p class="app-kicker">Parity</p>
                              <p class="mt-2 text-sm font-semibold text-stone-100">
                                {formatRunnerParity(session.runner_parity_passed)}
                              </p>
                            </div>
                            <div class="app-subpanel px-4 py-3">
                              <p class="app-kicker">Runner Error</p>
                              <p class="mt-2 text-sm font-semibold text-stone-100">
                                {session.runner_last_error ?? "none"}
                              </p>
                            </div>
                          </div>
                        </div>

                        <div class="flex items-center gap-2 xl:justify-self-end">
                          <A
                            href={`/candidates/${session.candidate_id}`}
                            class="rounded-sm border border-stone-700 px-3 py-2 text-xs font-medium text-stone-200 transition-colors hover:border-stone-500 hover:bg-stone-900"
                          >
                            Open Candidate
                          </A>
                          <A
                            href={`/paper-sessions/${session.paper_session_id}`}
                            class="rounded-sm bg-stone-100 px-3 py-2 text-xs font-semibold text-stone-950 transition-colors hover:bg-white"
                          >
                            Open Session
                          </A>
                        </div>
                      </div>
                    </div>
                  )}
                </For>
              </div>
            </Show>
          </Show>
        </Show>
      </div>
    </AppShell>
  );
}
