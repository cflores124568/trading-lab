import { A, useLocation, useNavigate } from "@solidjs/router";
import { batch, createEffect, createMemo, createSignal } from "solid-js";
import { createStore, reconcile } from "solid-js/store";
import { createChartLinks } from "../services/chartLinks";
import AppShell from "../components/AppShell";
import WorkspaceGrid from "../components/workspace/WorkspaceGrid";
import WorkspaceToolbar from "../components/workspace/WorkspaceToolbar";
import {
  buildSavedWorkspace,
  cloneWorkspaceState,
  createWorkspaceCopyName,
  createWorkspacePanel,
  normalizeWorkspaceCollectionState,
  normalizePanelTitle,
  normalizeWorkspaceName,
  MAX_WORKSPACE_PANELS,
  reconcileWorkspaceLayout,
  visibleWorkspacePanels,
  WORKSPACE_PRESET_OPTIONS,
  type ChartPanelConfig,
  type ChartPanelQuery,
  type SavedWorkspace,
  type WorkspaceLayout,
  type WorkspacePreset,
} from "../components/workspace/chartPanelTypes";
import {
  applyWorkspaceLaunch,
  describeWorkspaceLaunchSource,
  loadWorkspaceCollectionState,
  parseWorkspaceLaunchSearch,
  saveWorkspaceCollectionState,
} from "../components/workspace/workspacePersistence";

export default function Dashboard() {
  const navigate = useNavigate();
  const location = useLocation();
  const [workspace, setWorkspace] = createStore(loadWorkspaceCollectionState());
  const links = createChartLinks();
  const [linked, setLinked] = createSignal(false);
  const [saved, setSaved] = createSignal(false);
  const [launchNotice, setLaunchNotice] = createSignal<string | null>(null);
  let hydratedLaunchSearch: string | null = null;
  const activeWorkspaceIndex = createMemo(() => {
    const index = workspace.workspaces.findIndex(
      (candidate) => candidate.id === workspace.selectedWorkspaceId,
    );

    return index === -1 ? 0 : index;
  });
  const activeWorkspace = createMemo(() => workspace.workspaces[activeWorkspaceIndex()]);
  const activePresetState = createMemo(() => {
    const currentWorkspace = activeWorkspace();
    return currentWorkspace.presets[currentWorkspace.selectedPreset];
  });
  const view = () => activeWorkspace().viewPreset ?? activeWorkspace().selectedPreset;
  const activePanel = () => activePresetState().panels.find((p) => p.id === activeWorkspace().activePanelId) ?? activePresetState().panels[0];
  const visiblePanels = () => visibleWorkspacePanels(activePresetState().panels, view(), activePanel()?.id, activeWorkspace().splitFirstId);
  const selectPanel = (id: string) => batch(() => {
    if (view() === "split") setWorkspace("workspaces", activeWorkspaceIndex(), "splitFirstId", visiblePanels()[0]?.id);
    setWorkspace("workspaces", activeWorkspaceIndex(), "activePanelId", id);
  });
  const replayHref = () => {
    const query = activePanel()?.query;
    if (query?.mode !== "historical") return "/replay";
    const params = new URLSearchParams({ workspaceId: activeWorkspace().id, symbol: query.symbol, interval: query.interval });
    if (query.startDate) params.set("start", query.startDate);
    if (query.endDate) params.set("end", query.endDate);
    return "/replay?" + params;
  };
  const canAddChart = createMemo(() => activePresetState().panels.length < MAX_WORKSPACE_PANELS);
  const canDeleteWorkspace = createMemo(() => workspace.workspaces.length > 1);
  const handleWorkspaceChange = (workspaceId: string) => {
    setWorkspace("selectedWorkspaceId", workspaceId);
  };

  const handleDefaultWorkspaceChange = (workspaceId: string) => {
    setWorkspace("defaultWorkspaceId", workspaceId);
  };

  const handleWorkspaceNameChange = (nextName: string) => {
    const workspaceIndex = activeWorkspaceIndex();
    const currentName = workspace.workspaces[workspaceIndex]?.name;
    setWorkspace(
      "workspaces",
      workspaceIndex,
      "name",
      normalizeWorkspaceName(nextName, currentName),
    );
  };

  const handleCreateWorkspace = () => {
    const currentWorkspace = activeWorkspace();
    const nextWorkspace = buildSavedWorkspace(
      createWorkspaceCopyName(
        currentWorkspace.name,
        workspace.workspaces.map((candidate) => candidate.name),
      ),
      cloneWorkspaceState(currentWorkspace),
      currentWorkspace.accountProfile,
    );

    batch(() => {
      setWorkspace("workspaces", (current) => [...current, nextWorkspace]);
      setWorkspace("selectedWorkspaceId", nextWorkspace.id);
    });
  };

  const [removed, setRemoved] = createSignal<{ item: SavedWorkspace; index: number; defaultFallback?: string }>();
  const undoRemoval = () => {
    const last = removed();
    if (!last) return;
    const items = [...workspace.workspaces];
    items.splice(last.index, 0, last.item);
    batch(() => {
      setWorkspace("workspaces", items);
      setWorkspace("selectedWorkspaceId", last.item.id);
      if (last.defaultFallback === workspace.defaultWorkspaceId) setWorkspace("defaultWorkspaceId", last.item.id);
      setRemoved(undefined);
    });
  };
  const handleDeleteWorkspace = () => {
    if (workspace.workspaces.length <= 1) {
      return;
    }

    const workspaceIndex = activeWorkspaceIndex();
    const item = workspace.workspaces[workspaceIndex];
    const wasDefault = item.id === workspace.defaultWorkspaceId;
    const nextWorkspaces = workspace.workspaces.filter((_, index) => index !== workspaceIndex);
    const fallbackWorkspace =
      nextWorkspaces[workspaceIndex] ??
      nextWorkspaces[workspaceIndex - 1] ??
      nextWorkspaces[0];

    batch(() => {
      setRemoved({ item: JSON.parse(JSON.stringify(item)), index: workspaceIndex, defaultFallback: wasDefault ? fallbackWorkspace.id : undefined });
      setWorkspace("workspaces", nextWorkspaces);
      setWorkspace("selectedWorkspaceId", fallbackWorkspace.id);
      if (wasDefault) {
        setWorkspace("defaultWorkspaceId", fallbackWorkspace.id);
      }
    });
  };

  const handlePresetChange = (nextPreset: WorkspacePreset) => {
    const index = activeWorkspaceIndex();
    const set = activeWorkspace().selectedPreset;
    const panels = [...activePresetState().panels];
    const minimum = nextPreset === "split" ? 2 : 1;
    batch(() => {
      if (panels.length < minimum) {
        while (panels.length < minimum) panels.push(createWorkspacePanel("grid", panels.length));
        setWorkspace("workspaces", index, "presets", set, "panels", panels);
      }
      setWorkspace("workspaces", index, "viewPreset", nextPreset);
    });
  };

  const handlePanelQueryChange = (panelId: string, nextQuery: ChartPanelQuery) => {
    const workspaceIndex = activeWorkspaceIndex();
    const preset = workspace.workspaces[workspaceIndex].selectedPreset;
    const panelIndex = workspace.workspaces[workspaceIndex].presets[preset].panels.findIndex(
      (panel) => panel.id === panelId,
    );

    if (panelIndex === -1) {
      return;
    }

    setWorkspace("workspaces", workspaceIndex, "presets", preset, "panels", panelIndex, "query", nextQuery);
  };

  const handlePanelTitleChange = (panelId: string, nextTitle: string) => {
    const workspaceIndex = activeWorkspaceIndex();
    const preset = workspace.workspaces[workspaceIndex].selectedPreset;
    const panelIndex = workspace.workspaces[workspaceIndex].presets[preset].panels.findIndex(
      (panel) => panel.id === panelId,
    );

    if (panelIndex === -1) {
      return;
    }

    const currentTitle =
      workspace.workspaces[workspaceIndex].presets[preset].panels[panelIndex]?.title ?? "Chart";
    setWorkspace(
      "workspaces",
      workspaceIndex,
      "presets",
      preset,
      "panels",
      panelIndex,
      "title",
      normalizePanelTitle(nextTitle, currentTitle),
    );
  };

  const handlePanelDuplicate = (panelId: string) => {
    const workspaceIndex = activeWorkspaceIndex();
    const preset = workspace.workspaces[workspaceIndex].selectedPreset;
    const currentPanels = workspace.workspaces[workspaceIndex].presets[preset].panels;
    const panelIndex = currentPanels.findIndex((panel) => panel.id === panelId);

    if (panelIndex === -1 || currentPanels.length >= MAX_WORKSPACE_PANELS) {
      return;
    }

    const sourcePanel = currentPanels[panelIndex];
    const duplicateSeed = createWorkspacePanel(preset, currentPanels.length);
    const duplicateQuery =
      sourcePanel.query.mode === "live"
        ? {
            ...sourcePanel.query,
            indicators: sourcePanel.query.indicators
              ? { ...sourcePanel.query.indicators }
              : undefined,
          }
        : {
            ...sourcePanel.query,
            indicators: sourcePanel.query.indicators
              ? { ...sourcePanel.query.indicators }
              : undefined,
          };
    const duplicatePanel = {
      id: duplicateSeed.id,
      title: normalizePanelTitle(`${sourcePanel.title} Copy`, sourcePanel.title),
      query: duplicateQuery,
    };
    const nextPanels = [
      ...currentPanels.slice(0, panelIndex + 1),
      duplicatePanel,
      ...currentPanels.slice(panelIndex + 1),
    ];
    const nextLayout = reconcileWorkspaceLayout(
      preset,
      workspace.workspaces[workspaceIndex].presets[preset].layout,
      nextPanels.length,
    );

    batch(() => {
      selectPanel(duplicatePanel.id);
      setWorkspace("workspaces", workspaceIndex, "viewPreset", "grid");
      setWorkspace("workspaces", workspaceIndex, "presets", preset, "panels", nextPanels);
      setWorkspace("workspaces", workspaceIndex, "presets", preset, "layout", nextLayout);
    });
  };

  const handleLayoutChange = (nextLayout: WorkspaceLayout) => {
    const workspaceIndex = activeWorkspaceIndex();
    setWorkspace("workspaces", workspaceIndex, "presets", view(), "layout", nextLayout);
  };

  const handleAddChart = () => {
    const workspaceIndex = activeWorkspaceIndex();
    const preset = workspace.workspaces[workspaceIndex].selectedPreset;
    const currentPanels = workspace.workspaces[workspaceIndex].presets[preset].panels;

    if (currentPanels.length >= MAX_WORKSPACE_PANELS) {
      return;
    }

    const nextPanels = [...currentPanels, createWorkspacePanel(preset, currentPanels.length)];
    const nextLayout = reconcileWorkspaceLayout(
      preset,
      workspace.workspaces[workspaceIndex].presets[preset].layout,
      nextPanels.length,
    );

    batch(() => {
      selectPanel(nextPanels[nextPanels.length - 1].id);
      setWorkspace("workspaces", workspaceIndex, "viewPreset", "grid");
      setWorkspace("workspaces", workspaceIndex, "presets", preset, "panels", nextPanels);
      setWorkspace("workspaces", workspaceIndex, "presets", preset, "layout", nextLayout);
    });
  };

  const [removedChart, setRemovedChart] = createSignal<{
    workspaceId: string;
    preset: WorkspacePreset;
    panel: ChartPanelConfig;
    index: number;
  }>();
  const undoChartRemoval = () => {
    const last = removedChart();
    if (!last || !canAddChart() || last.workspaceId !== activeWorkspace().id ||
        last.preset !== activeWorkspace().selectedPreset) return;
    const panels = [...activePresetState().panels];
    panels.splice(last.index, 0, last.panel);
    const index = activeWorkspaceIndex();
    const layout = reconcileWorkspaceLayout(last.preset, activePresetState().layout, panels.length);
    batch(() => {
      setWorkspace("workspaces", index, "presets", last.preset, "panels", panels);
      setWorkspace("workspaces", index, "presets", last.preset, "layout", layout);
      setWorkspace("workspaces", index, "activePanelId", last.panel.id);
      setRemovedChart(undefined);
    });
  };

  const handleRemovePanel = (panelId: string) => {
    const workspaceIndex = activeWorkspaceIndex();
    const preset = workspace.workspaces[workspaceIndex].selectedPreset;
    const currentPanels = workspace.workspaces[workspaceIndex].presets[preset].panels;

    if (currentPanels.length <= 1) {
      return;
    }

    const index = currentPanels.findIndex((panel) => panel.id === panelId);
    if (index < 0) return;
    setRemovedChart({ workspaceId: activeWorkspace().id, preset, panel: currentPanels[index], index });
    const nextPanels = currentPanels.filter((panel) => panel.id !== panelId);
    const nextLayout = reconcileWorkspaceLayout(
      preset,
      workspace.workspaces[workspaceIndex].presets[preset].layout,
      nextPanels.length,
    );

    batch(() => {
      setWorkspace("workspaces", workspaceIndex, "presets", preset, "panels", nextPanels);
      setWorkspace("workspaces", workspaceIndex, "presets", preset, "layout", nextLayout);
    });
  };

  const handlePanelMove = (panelId: string, targetPanelId: string) => {
    const workspaceIndex = activeWorkspaceIndex();
    const preset = workspace.workspaces[workspaceIndex].selectedPreset;
    const currentPanels = workspace.workspaces[workspaceIndex].presets[preset].panels;
    const sourceIndex = currentPanels.findIndex((panel) => panel.id === panelId);
    const targetIndex = currentPanels.findIndex((panel) => panel.id === targetPanelId);

    if (sourceIndex === -1 || targetIndex === -1 || sourceIndex === targetIndex) {
      return;
    }

    const nextPanels = [...currentPanels];
    const [movedPanel] = nextPanels.splice(sourceIndex, 1);
    nextPanels.splice(targetIndex, 0, movedPanel);
    setWorkspace("workspaces", workspaceIndex, "presets", preset, "panels", nextPanels);
  };

  createEffect(() => {
    const nextLaunch = parseWorkspaceLaunchSearch(location.search);
    if (!nextLaunch || hydratedLaunchSearch === location.search) {
      return;
    }

    hydratedLaunchSearch = location.search;
    const nextState = applyWorkspaceLaunch(workspace, nextLaunch);
    const workspaceName =
      nextState.workspaces.find((candidate) => candidate.id === nextState.selectedWorkspaceId)?.name ??
      "workspace";

    batch(() => {
      setWorkspace(reconcile(nextState));
      setLaunchNotice(`Opened ${describeWorkspaceLaunchSource(nextLaunch.source)} in ${workspaceName}.`);
    });

    navigate("/", { replace: true });
  });

  createEffect(() => {
    setSaved(saveWorkspaceCollectionState(normalizeWorkspaceCollectionState(workspace)));
  });

  return (
    <AppShell
      title="Dashboard"
      subtitle="Compare markets and timeframes. Save your layout, then move into replay or research."
      mainClass="workspace-page max-w-none"
      actions={
        <>
          <A
            href={replayHref()}
            class="app-button-primary rounded-xl"
          >
            {activePanel()?.query.mode === "historical" ? `Replay this ${activePanel().query.symbol} window` : "Open Replay Lab"}
          </A>
          <A
            href="/replay-sessions"
            class="app-button-secondary rounded-xl"
          >
            Saved Replay Sessions
          </A>
          <A
            href="/backtests/new"
            class="app-button-secondary rounded-xl"
          >
            New Backtest
          </A>
        </>
      }
    >
      {removed() && <div class="flex items-center gap-4 rounded-md border border-white/10 px-4 py-2 text-sm">
        <span role="status">Removed {removed()!.item.name}.</span>
        <button class="app-button-compact-secondary" onClick={undoRemoval}>Undo</button>
      </div>}
      {removedChart()?.workspaceId === activeWorkspace().id && removedChart()?.preset === activeWorkspace().selectedPreset && canAddChart() && (
        <div class="flex items-center gap-4 rounded-md border border-white/10 px-4 py-2 text-sm">
          <span role="status">Removed {removedChart()!.panel.query.symbol} · {removedChart()!.panel.query.interval}</span>
          <button class="app-button-compact-secondary" onClick={undoChartRemoval}>Undo chart removal</button>
        </div>
      )}
      {launchNotice() ? (
        <div class="rounded-2xl border border-green-700/70 bg-green-950/70 px-4 py-3 text-sm text-green-200 shadow-[0_12px_30px_rgba(0,0,0,0.2)]">
          {launchNotice()}
        </div>
      ) : null}

      <div class="flex min-h-0 flex-1 flex-col gap-6">
        <section class="flex min-h-0 w-full flex-1 flex-col overflow-hidden border-y border-white/8 bg-black/18 shadow-[0_18px_50px_rgba(0,0,0,0.24)]">
            <WorkspaceToolbar
              workspaceId={activeWorkspace().id}
              defaultWorkspaceId={workspace.defaultWorkspaceId}
              workspaceName={activeWorkspace().name}
              workspaceCount={workspace.workspaces.length}
              workspaces={workspace.workspaces.map((candidate) => ({
                id: candidate.id,
                name: candidate.name,
              }))}
              preset={view()}
              legacySet={activeWorkspace().legacyChartSets ? activeWorkspace().selectedPreset : undefined}
              onLegacySetChange={(set) => batch(() => {
                setWorkspace("workspaces", activeWorkspaceIndex(), "selectedPreset", set);
                setWorkspace("workspaces", activeWorkspaceIndex(), "viewPreset", set);
              })}
              options={WORKSPACE_PRESET_OPTIONS}
              linked={linked()}
              onToggleLinks={() => setLinked(!linked())}
              saved={saved()}
              canAddChart={canAddChart()}
              canDeleteWorkspace={canDeleteWorkspace()}
              onWorkspaceChange={handleWorkspaceChange}
              onDefaultWorkspaceChange={handleDefaultWorkspaceChange}
              onWorkspaceNameChange={handleWorkspaceNameChange}
              onCreateWorkspace={handleCreateWorkspace}
              onDeleteWorkspace={handleDeleteWorkspace}
              onPresetChange={handlePresetChange}
              onAddChart={handleAddChart}
            />
            <div class="min-h-0 flex-1">
              <WorkspaceGrid
                links={linked() ? links : undefined}
                preset={view()}
                panels={activePresetState().panels}
                visibleIds={visiblePanels().map((panel) => panel.id)}
                activeId={activePanel().id}
                onSelect={selectPanel}
                layout={activeWorkspace().presets[view()].layout}
                onLayoutChange={handleLayoutChange}
                onPanelTitleChange={handlePanelTitleChange}
                onPanelQueryChange={handlePanelQueryChange}
                onPanelRemove={handleRemovePanel}
                onPanelDuplicate={handlePanelDuplicate}
                onPanelMove={handlePanelMove}
              />
            </div>
        </section>
      </div>
    </AppShell>
  );
}
