import type { CandidateResult, ExperimentResult } from "./api";

// Next-step resolution for the empty Paper Sessions screen. Every href lands
// on the page where the user makes the decision; none of them promote a run,
// mark anything ready, or start a replay on the way there.

export const PAPER_SETUP_ANCHOR = "paper-setup";
export const RUN_SELECTION_ANCHOR = "ranked-results";
const MAX_SETUP_CHOICES = 5;

export type PaperSetupStepKind =
  | "continue_setup"
  | "choose_strategy"
  | "open_experiments"
  | "create_experiment";

export interface PaperSetupChoice {
  id: string;
  label: string;
  detail: string;
  href: string;
}

export interface PaperSetupStep {
  kind: PaperSetupStepKind;
  label: string;
  hint: string;
  // One choice is a direct link; several means the user picks which one.
  choices: PaperSetupChoice[];
  totalChoices: number;
  overflowHref?: string;
}

export interface PaperSetupSource<T> {
  value?: T;
  error?: unknown;
}

export type PaperSetupResolution =
  | { status: "loading" }
  | { status: "error"; source: "candidates" | "experiments"; error: unknown }
  | { status: "ready"; step: PaperSetupStep };

export function candidateSetupHref(candidateId: string): string {
  return `/candidates/${candidateId}#${PAPER_SETUP_ANCHOR}`;
}

export function runSelectionHref(experimentId: string): string {
  return `/experiments/${experimentId}#${RUN_SELECTION_ANCHOR}`;
}

function describe(value: string): string {
  return value.replace(/_/g, " ");
}

export function continueSetupStep(candidates: CandidateResult[]): PaperSetupStep | null {
  // Rejected candidates can't create a paper bot or session, so they aren't a next step.
  const eligible = candidates.filter((candidate) => candidate.lifecycle_status !== "rejected");
  if (eligible.length === 0) {
    return null;
  }

  return {
    kind: "continue_setup",
    label: "Continue paper setup",
    hint:
      eligible.length === 1
        ? "You've promoted a strategy. Next, prepare its paper bot and create the session."
        : `You've promoted ${eligible.length} strategies. Pick one to prepare its paper bot and session.`,
    choices: eligible.slice(0, MAX_SETUP_CHOICES).map((candidate) => ({
      id: candidate.candidate_id,
      label: `${candidate.symbol} ${candidate.interval}`,
      detail: `${candidate.experiment_name} · ${
        candidate.paper_bot ? `bot ${describe(candidate.paper_bot.status)}` : "no paper bot yet"
      }`,
      href: candidateSetupHref(candidate.candidate_id),
    })),
    totalChoices: eligible.length,
    overflowHref: "/candidates",
  };
}

function lastActivity(experiment: ExperimentResult): string {
  return experiment.last_run_at ?? experiment.updated_at ?? "";
}

export function experimentSetupStep(experiments: ExperimentResult[]): PaperSetupStep {
  // The list response's completed_runs counts runs that saved a backtest, which
  // is exactly what promotion accepts, so no per-experiment results fetch is needed.
  const withCompletedRuns = experiments
    .filter((experiment) => (experiment.completed_runs ?? 0) > 0)
    .sort((left, right) => lastActivity(right).localeCompare(lastActivity(left)));

  if (withCompletedRuns.length > 0) {
    return {
      kind: "choose_strategy",
      label: "Choose a strategy",
      hint:
        withCompletedRuns.length === 1
          ? "Your experiment has completed runs. Review the ranked results and promote the one you want to paper trade."
          : `${withCompletedRuns.length} experiments have completed runs. Pick one, review its results, and promote the run you want to paper trade.`,
      choices: withCompletedRuns.slice(0, MAX_SETUP_CHOICES).map((experiment) => ({
        id: experiment.experiment_id,
        label: experiment.name,
        detail: `${experiment.completed_runs} completed run${
          experiment.completed_runs === 1 ? "" : "s"
        } · ${experiment.symbols.join(", ")} ${experiment.intervals.join(", ")}`,
        href: runSelectionHref(experiment.experiment_id),
      })),
      totalChoices: withCompletedRuns.length,
      overflowHref: "/experiments#saved-experiments",
    };
  }

  if (experiments.length > 0) {
    return {
      kind: "open_experiments",
      label: "Open experiments",
      hint: "Your experiments don't have completed runs yet. Run one to get results you can choose from.",
      choices: [
        {
          id: "saved-experiments",
          label: "Open experiments",
          detail: "",
          href: "/experiments#saved-experiments",
        },
      ],
      totalChoices: 1,
    };
  }

  return {
    kind: "create_experiment",
    label: "Create your first experiment",
    hint: "Start by testing a strategy on historical data. Its completed runs become the strategies you can paper trade.",
    choices: [
      {
        id: "sweep-builder",
        label: "Create your first experiment",
        detail: "",
        href: "/experiments#sweep-builder",
      },
    ],
    totalChoices: 1,
  };
}

// Candidates are the furthest step, so experiments only matter when no
// candidate can continue. An experiments failure is ignored in that case.
export function resolvePaperSetup(
  candidates: PaperSetupSource<CandidateResult[]>,
  experiments: PaperSetupSource<ExperimentResult[]>,
): PaperSetupResolution {
  if (candidates.error) {
    return { status: "error", source: "candidates", error: candidates.error };
  }
  if (!candidates.value) {
    return { status: "loading" };
  }

  const candidateStep = continueSetupStep(candidates.value);
  if (candidateStep) {
    return { status: "ready", step: candidateStep };
  }

  if (experiments.error) {
    return { status: "error", source: "experiments", error: experiments.error };
  }
  if (!experiments.value) {
    return { status: "loading" };
  }

  return { status: "ready", step: experimentSetupStep(experiments.value) };
}
