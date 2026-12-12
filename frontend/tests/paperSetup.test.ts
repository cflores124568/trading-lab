import test from "node:test";
import assert from "node:assert/strict";

import {
  continueSetupStep,
  experimentSetupStep,
  resolvePaperSetup,
  type PaperSetupResolution,
} from "../src/services/paperSetup.ts";
import type { CandidateResult, ExperimentResult } from "../src/services/api.ts";

function makeCandidate(overrides: Partial<CandidateResult> = {}): CandidateResult {
  return {
    candidate_id: "cand-1",
    experiment_id: "exp-1",
    experiment_name: "Opening range sweep",
    experiment_run_id: "run-1",
    backtest_id: "bt-1",
    symbol: "MES",
    interval: "5m",
    strategy_type: "orb",
    strategy_params: {},
    prop_firm_rules: {} as CandidateResult["prop_firm_rules"],
    experiment_snapshot: { name: "Opening range sweep", symbols: ["MES"], intervals: ["5m"] },
    lifecycle_status: "candidate",
    promotion_reason: "Ranked first",
    promoted_by: "local-user",
    promoted_at: "2026-11-01T00:00:00Z",
    paper_bot: null,
    notes: [],
    audit_log: [],
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    ...overrides,
  } as CandidateResult;
}

function makeExperiment(overrides: Partial<ExperimentResult> = {}): ExperimentResult {
  return {
    experiment_id: "exp-1",
    name: "Opening range sweep",
    symbols: ["MES"],
    intervals: ["5m"],
    status: "completed",
    total_runs: 4,
    completed_runs: 4,
    failed_runs: 0,
    last_run_at: "2026-11-02T00:00:00Z",
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-02T00:00:00Z",
    ...overrides,
  } as ExperimentResult;
}

function readyStep(resolution: PaperSetupResolution) {
  assert.equal(resolution.status, "ready");
  return (resolution as Extract<PaperSetupResolution, { status: "ready" }>).step;
}

test("waits for candidates before choosing a step", () => {
  assert.deepEqual(resolvePaperSetup({}, { value: [] }), { status: "loading" });
});

test("reports a candidate load failure instead of an empty account", () => {
  const error = new Error("Candidate storage unavailable");
  assert.deepEqual(resolvePaperSetup({ error }, { value: [] }), {
    status: "error",
    source: "candidates",
    error,
  });
});

test("one candidate links straight to its paper setup section", () => {
  const step = readyStep(resolvePaperSetup({ value: [makeCandidate()] }, {}));
  assert.equal(step.kind, "continue_setup");
  assert.equal(step.label, "Continue paper setup");
  assert.equal(step.choices.length, 1);
  assert.equal(step.choices[0].href, "/candidates/cand-1#paper-setup");
});

test("a candidate wins even while experiments are loading or failed", () => {
  const candidates = { value: [makeCandidate()] };
  assert.equal(readyStep(resolvePaperSetup(candidates, {})).kind, "continue_setup");
  assert.equal(
    readyStep(resolvePaperSetup(candidates, { error: new Error("down") })).kind,
    "continue_setup",
  );
});

test("several candidates become a bounded list to choose from", () => {
  const candidates = Array.from({ length: 7 }, (_, index) =>
    makeCandidate({ candidate_id: `cand-${index}`, symbol: index % 2 ? "MNQ" : "MES" }),
  );
  const step = continueSetupStep(candidates)!;
  assert.equal(step.choices.length, 5);
  assert.equal(step.totalChoices, 7);
  assert.equal(step.overflowHref, "/candidates");
  assert.deepEqual(
    step.choices.map((choice) => choice.href),
    candidates.slice(0, 5).map((candidate) => `/candidates/${candidate.candidate_id}#paper-setup`),
  );
});

test("rejected candidates fall through to experiment selection", () => {
  const resolution = resolvePaperSetup(
    { value: [makeCandidate({ lifecycle_status: "rejected" })] },
    { value: [makeExperiment()] },
  );
  const step = readyStep(resolution);
  assert.equal(step.kind, "choose_strategy");
  assert.equal(step.label, "Choose a strategy");
  assert.equal(step.choices[0].href, "/experiments/exp-1#ranked-results");
});

test("without a candidate, experiment loading and errors are not treated as empty", () => {
  assert.deepEqual(resolvePaperSetup({ value: [] }, {}), { status: "loading" });
  const error = new Error("Experiment storage unavailable");
  assert.deepEqual(resolvePaperSetup({ value: [] }, { error }), {
    status: "error",
    source: "experiments",
    error,
  });
});

test("experiments with completed runs are listed newest run first", () => {
  const step = experimentSetupStep([
    makeExperiment({ experiment_id: "older", last_run_at: "2026-10-01T00:00:00Z" }),
    makeExperiment({ experiment_id: "draft", completed_runs: 0, last_run_at: null }),
    makeExperiment({ experiment_id: "newer", last_run_at: "2026-11-20T00:00:00Z" }),
  ]);
  assert.equal(step.kind, "choose_strategy");
  assert.deepEqual(
    step.choices.map((choice) => choice.id),
    ["newer", "older"],
  );
});

test("experiments without completed runs open the experiment list", () => {
  const step = experimentSetupStep([makeExperiment({ completed_runs: 0, status: "draft" })]);
  assert.equal(step.kind, "open_experiments");
  assert.equal(step.label, "Open experiments");
  assert.equal(step.choices[0].href, "/experiments#saved-experiments");
});

test("a brand-new account starts by creating an experiment", () => {
  const step = readyStep(resolvePaperSetup({ value: [] }, { value: [] }));
  assert.equal(step.kind, "create_experiment");
  assert.equal(step.label, "Create your first experiment");
  assert.equal(step.choices[0].href, "/experiments#sweep-builder");
});

test("every setup link is a page route, never an action endpoint", () => {
  const steps = [
    continueSetupStep([makeCandidate()])!,
    experimentSetupStep([makeExperiment()]),
    experimentSetupStep([makeExperiment({ completed_runs: 0 })]),
    experimentSetupStep([]),
  ];
  for (const step of steps) {
    for (const choice of step.choices) {
      assert.match(choice.href, /^\/(candidates|experiments)(\/|#)/);
      assert.doesNotMatch(choice.href, /\/api\/|promote|status|runner|paper-session/);
    }
  }
});
