import test from "node:test";
import assert from "node:assert/strict";

import {
  createWorkspacePanel,
  normalizeWorkspaceState,
  normalizeWorkspaceCollectionState,
  buildDefaultWorkspaceCollectionState,
  visibleWorkspacePanels,
} from "../src/components/workspace/chartPanelTypes.ts";

test("normalizeWorkspaceState preserves legacy chart sets and their pane counts", () => {
  const legacyState = normalizeWorkspaceState({
    selectedPreset: "grid",
    presets: {
      focus: {
        panels: [createWorkspacePanel("focus", 0)],
        layout: {
          kind: "focus",
          rowWeights: [1],
        },
      },
      split: {
        panels: [
          createWorkspacePanel("split", 0),
          createWorkspacePanel("split", 1),
          createWorkspacePanel("split", 2),
        ],
        layout: {
          kind: "split",
          rowWeights: [1, 1],
          columnRatios: [0.55, 0.45],
        },
      },
      grid: {
        panels: [
          createWorkspacePanel("grid", 0),
          createWorkspacePanel("grid", 1),
          createWorkspacePanel("grid", 2),
          createWorkspacePanel("grid", 3),
          createWorkspacePanel("grid", 4),
          createWorkspacePanel("grid", 5),
        ],
        layout: {
          kind: "grid",
          rowWeights: [1, 1, 1],
          columnRatios: [0.5, 0.5, 0.5],
        },
      },
    },
  });

  assert.equal(legacyState.presets.focus.panels.length, 1);
  assert.equal(legacyState.presets.split.panels.length, 3);
  assert.equal(legacyState.presets.grid.panels.length, 6);
  assert.equal(legacyState.presets.split.layout.rowWeights.length, 2);
  assert.equal(legacyState.presets.grid.layout.rowWeights.length, 3);
  assert.equal(legacyState.presets.grid.panels.at(-1)?.title, "ES 1d");
});

test("added and removed panes round-trip with the selected chart and its settings", () => {
  const state = buildDefaultWorkspaceCollectionState();
  const desk = state.workspaces[0];
  const panels = desk.presets.grid.panels;
  panels.push(createWorkspacePanel("grid", 4));
  desk.activePanelId = panels[4].id;
  desk.viewPreset = "focus";
  for (const count of [5, 3]) {
    panels.splice(0, panels.length - count);
    const saved = normalizeWorkspaceCollectionState(JSON.parse(JSON.stringify(state))).workspaces[0];
    assert.deepEqual(saved.presets.grid.panels, panels);
    assert.equal(saved.viewPreset, "focus");
    assert.equal(saved.activePanelId, desk.activePanelId);
    for (const view of ["focus", "split", "grid"] as const) {
      const visible = visibleWorkspacePanels(saved.presets.grid.panels, view, saved.activePanelId);
      assert.ok(visible.some((panel) => panel.id === desk.activePanelId));
      assert.equal(visible.length, view === "focus" ? 1 : view === "split" ? 2 : count);
    }
  }
});
