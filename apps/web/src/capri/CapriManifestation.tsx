/* oxlint-disable t3code/no-untranslated-copy -- Project Capricorn fork-only construct UI copy */
import { useAtomValue } from "@effect/atom-react";
import type { CapriAnchor, EnvironmentId, ProjectId } from "@t3tools/contracts";
import { AsyncResult } from "effect/reactivity";
import { useEffect, useState } from "react";

import { useEnvironmentQuery } from "../state/query";
import { liveShellEnvironmentIdsAtom } from "../state/shell";
import { useAtomCommand } from "../state/use-atom-command";
import {
  DEFAULT_CAPRI_VISUAL_PREFS,
  frameIntervalMsForState,
  renderCapriConstructFrame,
  stateLabel,
  type CapriVisualPreferences,
} from "./CapriAsciiEngine";
import { CapriConsoleDrawer, type CapriTab } from "./CapriConsoleDrawer";
import {
  capriAnswerDecision,
  capriDeleteMemory,
  capriSnapshotSubscription,
  capriSubmitCommand,
  capriUpdateEngram,
  capriUpdatePolicy,
  capriUpdateTask,
  capriUpsertMemory,
} from "./capriClient";

const THEME_TEXT_CLASSES: Record<CapriVisualPreferences["theme"], string> = {
  cyan: "text-info border-info/35",
  amber: "text-warning border-warning/35",
  emerald: "text-success border-success/35",
  crimson: "text-destructive border-destructive/35",
};

const SIZE_CLASSES: Record<CapriVisualPreferences["size"], string> = {
  sm: "text-3xs leading-none px-2 py-1.5",
  md: "text-2xs leading-none px-2.5 py-2",
  lg: "text-xs leading-none px-3 py-2.5",
};

function anchorPositionClass(
  anchor: CapriAnchor,
  intensity: CapriVisualPreferences["movementIntensity"],
): string {
  if (intensity === "off") {
    return "bottom-5 right-5";
  }
  switch (anchor) {
    case "decision":
      return "bottom-20 right-6";
    case "composer":
      return "bottom-24 right-5";
    case "thread":
      return "top-16 right-5";
    case "queue":
      return "bottom-12 right-5";
    case "idle":
    default:
      return "bottom-5 right-5";
  }
}

export function CapriManifestation({
  hidden = false,
  activeProjectId = null,
}: {
  readonly hidden?: boolean;
  readonly activeProjectId?: ProjectId | null;
}) {
  const liveEnvironmentIds = useAtomValue(liveShellEnvironmentIdsAtom);
  let environmentId: EnvironmentId | null = null;
  for (const id of liveEnvironmentIds) {
    environmentId = id;
    break;
  }

  const query = useEnvironmentQuery(
    environmentId === null ? null : capriSnapshotSubscription({ environmentId, input: {} }),
  );
  const snapshot = query.data ?? null;

  const submitCommand = useAtomCommand(capriSubmitCommand);
  const answerDecision = useAtomCommand(capriAnswerDecision);
  const updateTask = useAtomCommand(capriUpdateTask);
  const upsertMemory = useAtomCommand(capriUpsertMemory);
  const deleteMemory = useAtomCommand(capriDeleteMemory);
  const updateEngram = useAtomCommand(capriUpdateEngram);
  const updatePolicy = useAtomCommand(capriUpdatePolicy);

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<CapriTab>("construct");
  const [lastReply, setLastReply] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tick, setTick] = useState(0);
  const [visualPrefs, setVisualPrefs] = useState<CapriVisualPreferences>(
    DEFAULT_CAPRI_VISUAL_PREFS,
  );
  const [reducedMotion, setReducedMotion] = useState(
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  const visualState = snapshot?.visualState ?? "dormant";
  const anchor = snapshot?.anchor ?? "idle";
  const pendingDecisions = snapshot?.decisions.filter((d) => d.status === "pending") ?? [];

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- subscribes to browser prefers-reduced-motion media query
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (event: MediaQueryListEvent) => setReducedMotion(event.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- drives low-FPS ASCII construct frame interval and pauses when hidden
  useEffect(() => {
    if (
      hidden ||
      !visualPrefs.visible ||
      reducedMotion ||
      visualPrefs.movementIntensity === "off"
    ) {
      return;
    }
    const intervalMs = frameIntervalMsForState(visualState);
    const timer = window.setInterval(() => {
      if (!document.hidden) {
        setTick((t) => (t + 1) % 10_000);
      }
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [hidden, visualPrefs.visible, visualPrefs.movementIntensity, reducedMotion, visualState]);

  // oxlint-disable-next-line t3code/no-unreasoned-state-sync -- registers global Cmd/Ctrl+Shift+K shortcut for CAPRI console
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setDrawerOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleSubmitCommand = async (input: string) => {
    if (!environmentId) return;
    setBusy(true);
    try {
      const res = await submitCommand({
        environmentId,
        input: {
          input,
          projectId: activeProjectId,
        },
      });
      if (AsyncResult.isSuccess(res)) {
        setLastReply(res.value.reply);
        if (res.value.pendingDecisionIds.length > 0) {
          setActiveTab("decisions");
        }
      }
    } finally {
      setBusy(false);
    }
  };

  if (hidden || !environmentId || !snapshot || !visualPrefs.visible) {
    return null;
  }

  const asciiFrame = renderCapriConstructFrame(visualState, tick, reducedMotion);

  return (
    <>
      {!drawerOpen ? (
        <div
          className={`fixed z-40 flex flex-col items-end gap-1.5 transition-all duration-500 ${anchorPositionClass(anchor, visualPrefs.movementIntensity)}`}
        >
          {pendingDecisions.length > 0 ? (
            <button
              type="button"
              onClick={() => {
                setActiveTab("decisions");
                setDrawerOpen(true);
              }}
              className="max-w-xs rounded-lg border border-warning/40 bg-popover px-2.5 py-1.5 text-left text-2xs text-warning shadow-lg hover:border-warning"
            >
              <span className="font-mono text-3xs font-semibold uppercase">
                CAPRI · {pendingDecisions.length} Decision{pendingDecisions.length > 1 ? "s" : ""}
              </span>
              <div className="truncate text-muted-foreground">{pendingDecisions[0]?.question}</div>
            </button>
          ) : null}

          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            aria-label={`CAPRI Construct (${stateLabel(visualState)}) (Cmd+Shift+K)`}
            className={`group flex flex-col items-center rounded-xl border bg-popover shadow-xl transition-transform hover:scale-105 ${THEME_TEXT_CLASSES[visualPrefs.theme]}`}
          >
            <pre className={`font-mono select-none ${SIZE_CLASSES[visualPrefs.size]}`}>
              {asciiFrame}
            </pre>
            <div className="flex w-full items-center justify-between border-t border-border/60 px-2 py-0.5 font-mono text-3xs text-muted-foreground">
              <span>CAPRI</span>
              <span>{stateLabel(visualState)}</span>
            </div>
          </button>
        </div>
      ) : null}

      <CapriConsoleDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        snapshot={snapshot}
        environmentId={environmentId}
        activeProjectId={activeProjectId}
        activeTab={activeTab}
        onTabChange={setActiveTab}
        visualPrefs={visualPrefs}
        onVisualPrefsChange={setVisualPrefs}
        lastReply={lastReply}
        busy={busy}
        onSubmitCommand={handleSubmitCommand}
        onAnswerDecision={async (decisionId, answer, dismiss) => {
          await answerDecision({
            environmentId,
            input: {
              decisionId,
              answer,
              ...(dismiss === undefined ? {} : { dismiss }),
            },
          });
        }}
        onUpdateTask={async (taskId, action, generatedPrompt) => {
          await updateTask({
            environmentId,
            input: {
              taskId,
              action,
              ...(generatedPrompt === undefined ? {} : { generatedPrompt }),
            },
          });
        }}
        onUpsertMemory={async (input) => {
          await upsertMemory({
            environmentId,
            input: {
              tier: input.tier,
              scopeId: input.tier === "project" ? activeProjectId : null,
              key: input.key,
              content: input.content,
              tags: [...input.tags],
            },
          });
        }}
        onDeleteMemory={async (memoryId) => {
          await deleteMemory({ environmentId, input: { memoryId } });
        }}
        onToggleEngram={async (id, enabled) => {
          await updateEngram({ environmentId, input: { id, enabled } });
        }}
        onUpdatePolicy={async (patch) => {
          await updatePolicy({ environmentId, input: patch });
        }}
      />
    </>
  );
}
