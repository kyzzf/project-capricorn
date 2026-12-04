/* oxlint-disable t3code/no-untranslated-copy -- Project Capricorn fork-only construct UI copy */
import type {
  CapriAutonomyLevel,
  CapriMemoryTier,
  CapriSnapshot,
  CapriTask,
  EnvironmentId,
  ProjectId,
} from "@t3tools/contracts";
import { useState } from "react";
import {
  DEFAULT_CAPRI_VISUAL_PREFS,
  renderCapriConstructFrame,
  stateLabel,
  type CapriVisualPreferences,
} from "./CapriAsciiEngine";

export type CapriTab = "construct" | "queue" | "decisions" | "mikoshi" | "engrams" | "blackwall";

interface CapriConsoleDrawerProps {
  readonly open: boolean;
  readonly onClose: () => void;
  readonly snapshot: CapriSnapshot;
  readonly environmentId: EnvironmentId;
  readonly activeProjectId: ProjectId | null;
  readonly activeTab: CapriTab;
  readonly onTabChange: (tab: CapriTab) => void;
  readonly visualPrefs: CapriVisualPreferences;
  readonly onVisualPrefsChange: (next: CapriVisualPreferences) => void;
  readonly lastReply: string | null;
  readonly busy: boolean;
  readonly onSubmitCommand: (text: string) => Promise<void>;
  readonly onAnswerDecision: (
    decisionId: string,
    answer: string,
    dismiss?: boolean,
  ) => Promise<void>;
  readonly onUpdateTask: (
    taskId: string,
    action:
      | "update_prompt"
      | "approve_prompt"
      | "regenerate_prompt"
      | "dispatch"
      | "pause"
      | "resume"
      | "retry"
      | "cancel",
    generatedPrompt?: string,
  ) => Promise<void>;
  readonly onUpsertMemory: (input: {
    readonly tier: CapriMemoryTier;
    readonly key: string;
    readonly content: string;
    readonly tags: ReadonlyArray<string>;
  }) => Promise<void>;
  readonly onDeleteMemory: (memoryId: string) => Promise<void>;
  readonly onToggleEngram: (id: string, enabled: boolean) => Promise<void>;
  readonly onUpdatePolicy: (patch: {
    readonly autonomyLevel?: CapriAutonomyLevel;
    readonly globalPaused?: boolean;
    readonly maxConcurrentTasks?: number;
    readonly maxTokensPerTask?: number;
    readonly maxDailyTokens?: number;
  }) => Promise<void>;
}

const AUTONOMY_LEVELS: ReadonlyArray<CapriAutonomyLevel> = [
  "OBSERVER",
  "ASSISTANT",
  "ORCHESTRATOR",
  "AUTONOMOUS",
];

const MEMORY_TIERS: ReadonlyArray<CapriMemoryTier> = [
  "identity",
  "user",
  "project",
  "episodic",
  "procedural",
  "working",
];

const QUICK_COMMANDS: ReadonlyArray<string> = [
  "Plan the next five improvements for this project",
  "What decisions are currently blocking progress?",
  "Continue everything that doesn't require my approval",
  "Find a cheaper way of completing these tasks",
  "/capri status",
];

function statusBadgeClass(status: CapriTask["status"]): string {
  switch (status) {
    case "COMPLETED":
      return "bg-success/15 text-success border-success/30";
    case "EXECUTING":
    case "VERIFYING":
      return "bg-info/15 text-info border-info/30";
    case "AWAITING_INPUT":
      return "bg-warning/15 text-warning border-warning/30";
    case "FAILED":
    case "BLOCKED":
      return "bg-destructive/15 text-destructive border-destructive/30";
    case "CANCELLED":
      return "bg-muted text-muted-foreground border-border";
    default:
      return "bg-secondary text-secondary-foreground border-border";
  }
}

export function CapriConsoleDrawer(props: CapriConsoleDrawerProps) {
  const { snapshot, open, onClose, activeTab, onTabChange } = props;
  const [commandInput, setCommandInput] = useState("");
  const [expandedTaskId, setExpandedTaskId] = useState<string | null>(null);
  const [promptDrafts, setPromptDrafts] = useState<Record<string, string>>({});
  const [customAnswers, setCustomAnswers] = useState<Record<string, string>>({});
  const [memoryTierFilter, setMemoryTierFilter] = useState<CapriMemoryTier | "all">("all");
  const [newMemTier, setNewMemTier] = useState<CapriMemoryTier>("project");
  const [newMemKey, setNewMemKey] = useState("");
  const [newMemContent, setNewMemContent] = useState("");

  if (!open) return null;

  const pendingDecisions = snapshot.decisions.filter((d) => d.status === "pending");
  const filteredMemories =
    memoryTierFilter === "all"
      ? snapshot.memories
      : snapshot.memories.filter((m) => m.tier === memoryTierFilter);

  const handleSend = async (text?: string) => {
    const value = (text ?? commandInput).trim();
    if (!value || props.busy) return;
    setCommandInput("");
    await props.onSubmitCommand(value);
  };

  const handleExportMemories = () => {
    const blob = new Blob([JSON.stringify(snapshot.memories, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "capri-mikoshi-memories.json";
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div
      className="fixed inset-y-3 right-3 z-50 flex w-full max-w-xl flex-col overflow-hidden rounded-xl border border-border bg-popover text-popover-foreground shadow-2xl"
      role="dialog"
      aria-label="Project Capricorn Relic Console"
    >
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <div className="flex items-center gap-3">
          <pre className="font-mono text-3xs leading-none text-info select-none">
            {renderCapriConstructFrame(snapshot.visualState, 0, true)}
          </pre>
          <div>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-semibold tracking-widest uppercase">
                CAPRICORN // RELIC
              </span>
              <span className="rounded border border-info/30 bg-info/10 px-1.5 py-0.5 font-mono text-3xs text-info">
                {stateLabel(snapshot.visualState)}
              </span>
              {snapshot.policy.globalPaused ? (
                <span className="rounded border border-destructive/30 bg-destructive/15 px-1.5 py-0.5 font-mono text-3xs text-destructive">
                  PAUSED
                </span>
              ) : null}
            </div>
            <p className="mt-0.5 text-xs text-muted-foreground">{snapshot.statusMessage}</p>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() =>
              void props.onUpdatePolicy({ globalPaused: !snapshot.policy.globalPaused })
            }
            className="rounded-md border border-border px-2 py-1 font-mono text-2xs hover:bg-accent"
          >
            {snapshot.policy.globalPaused ? "Resume" : "Stop"}
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-border px-2 py-1 text-xs hover:bg-accent"
          >
            x
          </button>
        </div>
      </div>

      <div className="flex gap-1 overflow-x-auto border-b border-border px-3 py-1.5 font-mono text-2xs">
        {(
          [
            ["construct", "Construct"],
            ["queue", `Queue (${snapshot.tasks.length})`],
            ["decisions", `Decisions (${pendingDecisions.length})`],
            ["mikoshi", `Mikoshi (${snapshot.memories.length})`],
            ["engrams", `Engrams (${snapshot.engrams.filter((e) => e.enabled).length})`],
            ["blackwall", "Blackwall"],
          ] as const
        ).map(([tab, label]) => (
          <button
            key={tab}
            type="button"
            onClick={() => onTabChange(tab)}
            className={`shrink-0 rounded-md px-2.5 py-1 transition-colors ${
              activeTab === tab
                ? "bg-primary text-primary-foreground"
                : "text-muted-foreground hover:bg-accent hover:text-foreground"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-y-auto p-4 text-xs">
        {activeTab === "construct" ? (
          <div className="space-y-4">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleSend();
              }}
              className="space-y-2"
            >
              <textarea
                value={commandInput}
                onChange={(e) => setCommandInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void handleSend();
                  }
                }}
                rows={3}
                placeholder='Tell CAPRI an objective naturally or use /capri commands (e.g. "Build a modular authentication system", "/capri plan ...")'
                className="w-full resize-none rounded-lg border border-border bg-background px-3 py-2 text-xs focus:ring-1 focus:ring-ring focus:ring-inset focus:outline-none"
              />
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-3xs text-muted-foreground">
                  Autonomy: {snapshot.policy.autonomyLevel} · Daily tokens:{" "}
                  {snapshot.telemetry.dailyTokensUsed.toLocaleString()}/
                  {snapshot.policy.maxDailyTokens.toLocaleString()}
                </span>
                <button
                  type="submit"
                  disabled={props.busy || commandInput.trim().length === 0}
                  className="rounded-md bg-primary px-3 py-1.5 font-mono text-2xs text-primary-foreground disabled:opacity-50"
                >
                  {props.busy ? "Synthesizing..." : "Invoke CAPRI"}
                </button>
              </div>
            </form>

            {props.lastReply ? (
              <div className="rounded-lg border border-info/30 bg-info/5 p-3">
                <div className="mb-1 font-mono text-3xs tracking-wider text-info uppercase">
                  CAPRI Response
                </div>
                <p className="whitespace-pre-wrap text-foreground">{props.lastReply}</p>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <div className="font-mono text-3xs tracking-wider text-muted-foreground uppercase">
                Quick Directives
              </div>
              <div className="flex flex-wrap gap-1.5">
                {QUICK_COMMANDS.map((cmd) => (
                  <button
                    key={cmd}
                    type="button"
                    onClick={() => void handleSend(cmd)}
                    className="rounded-md border border-border bg-background/60 px-2 py-1 text-2xs text-muted-foreground hover:border-info/40 hover:text-foreground"
                  >
                    {cmd}
                  </button>
                ))}
              </div>
            </div>

            {snapshot.tasks[0]?.synthesis ? (
              <div className="space-y-2 rounded-lg border border-border bg-background/50 p-3">
                <div className="flex items-center justify-between">
                  <span className="font-mono text-3xs tracking-wider text-muted-foreground uppercase">
                    Latest SOULKILLER Synthesis
                  </span>
                  <span className="rounded bg-secondary px-1.5 py-0.5 font-mono text-3xs">
                    {snapshot.tasks[0].synthesis.mode} · C:
                    {snapshot.tasks[0].synthesis.complexityScore} · U:
                    {snapshot.tasks[0].synthesis.uncertaintyScore}
                  </span>
                </div>
                <p className="text-foreground">{snapshot.tasks[0].synthesis.unifiedDecision}</p>
                {snapshot.tasks[0].synthesis.overridingObjection ? (
                  <p className="rounded border border-warning/30 bg-warning/10 p-2 text-warning">
                    Objection: {snapshot.tasks[0].synthesis.overridingObjection}
                  </p>
                ) : null}
                <div className="flex flex-wrap gap-1">
                  {snapshot.tasks[0].synthesis.selectedEngrams.map((name) => (
                    <span
                      key={name}
                      className="rounded border border-border px-1.5 py-0.5 font-mono text-3xs text-muted-foreground"
                    >
                      {name}
                    </span>
                  ))}
                </div>
              </div>
            ) : null}

            <div className="space-y-1.5">
              <div className="font-mono text-3xs tracking-wider text-muted-foreground uppercase">
                Recent Activity
              </div>
              {snapshot.recentActivity.length === 0 ? (
                <p className="text-muted-foreground">No construct activity yet.</p>
              ) : (
                <div className="space-y-1">
                  {snapshot.recentActivity.slice(0, 8).map((item) => (
                    <div
                      key={item.id}
                      className="flex items-start justify-between gap-2 rounded border border-border/60 px-2.5 py-1.5"
                    >
                      <span className="text-foreground">{item.message}</span>
                      <span className="shrink-0 font-mono text-3xs text-muted-foreground">
                        {item.kind}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : null}

        {activeTab === "queue" ? (
          <div className="space-y-3">
            {snapshot.tasks.length === 0 ? (
              <p className="text-muted-foreground">
                No tasks in the persistent queue. Describe an objective in the Construct tab.
              </p>
            ) : (
              snapshot.tasks.map((task) => {
                const expanded = expandedTaskId === task.id;
                const draftPrompt = promptDrafts[task.id] ?? task.generatedPrompt;
                return (
                  <div
                    key={task.id}
                    className="space-y-2 rounded-lg border border-border bg-background/60 p-3"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="font-medium text-foreground">{task.title}</div>
                        <div className="mt-0.5 font-mono text-3xs text-muted-foreground">
                          {task.synthesis?.mode ?? "REFLEX"} · Priority: {task.priority} · Agent:{" "}
                          {task.assignedAgent.provider ?? "auto"}
                          {task.dependencies.length > 0
                            ? ` · Deps: ${task.dependencies.length}`
                            : ""}
                        </div>
                      </div>
                      <span
                        className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-3xs ${statusBadgeClass(task.status)}`}
                      >
                        {task.status}
                      </span>
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={() => setExpandedTaskId(expanded ? null : task.id)}
                        className="rounded border border-border px-2 py-0.5 font-mono text-3xs hover:bg-accent"
                      >
                        {expanded ? "Hide Prompt" : "Inspect Prompt"}
                      </button>
                      {task.status === "PLANNING" || task.status === "READY" ? (
                        <button
                          type="button"
                          onClick={() => void props.onUpdateTask(task.id, "dispatch")}
                          className="rounded border border-info/40 bg-info/15 px-2 py-0.5 font-mono text-3xs text-info hover:bg-info/25"
                        >
                          Dispatch to Agent
                        </button>
                      ) : null}
                      {task.status === "PLANNING" && !task.promptApproved ? (
                        <button
                          type="button"
                          onClick={() => void props.onUpdateTask(task.id, "approve_prompt")}
                          className="rounded border border-success/40 px-2 py-0.5 font-mono text-3xs text-success hover:bg-success/15"
                        >
                          Approve
                        </button>
                      ) : null}
                      {task.status === "FAILED" || task.status === "BLOCKED" ? (
                        <button
                          type="button"
                          onClick={() =>
                            void props.onUpdateTask(
                              task.id,
                              task.status === "FAILED" ? "retry" : "resume",
                            )
                          }
                          className="rounded border border-border px-2 py-0.5 font-mono text-3xs hover:bg-accent"
                        >
                          {task.status === "FAILED" ? "Retry" : "Resume"}
                        </button>
                      ) : null}
                      {task.status !== "COMPLETED" && task.status !== "CANCELLED" ? (
                        <button
                          type="button"
                          onClick={() => void props.onUpdateTask(task.id, "cancel")}
                          className="rounded border border-border px-2 py-0.5 font-mono text-3xs text-destructive hover:bg-destructive/10"
                        >
                          Cancel
                        </button>
                      ) : null}
                      {task.linkedThreadId ? (
                        <span className="rounded border border-border px-2 py-0.5 font-mono text-3xs text-info">
                          Thread: {task.linkedThreadId.slice(0, 14)}...
                        </span>
                      ) : null}
                    </div>

                    {expanded ? (
                      <div className="space-y-2 border-t border-border pt-2">
                        <textarea
                          value={draftPrompt}
                          onChange={(e) =>
                            setPromptDrafts((prev) => ({ ...prev, [task.id]: e.target.value }))
                          }
                          rows={8}
                          className="w-full rounded border border-border bg-background p-2 font-mono text-2xs"
                        />
                        <div className="flex gap-1.5">
                          <button
                            type="button"
                            onClick={() =>
                              void props.onUpdateTask(task.id, "update_prompt", draftPrompt)
                            }
                            className="rounded border border-border px-2 py-1 font-mono text-3xs hover:bg-accent"
                          >
                            Save Prompt
                          </button>
                          <button
                            type="button"
                            onClick={() => void props.onUpdateTask(task.id, "regenerate_prompt")}
                            className="rounded border border-border px-2 py-1 font-mono text-3xs hover:bg-accent"
                          >
                            Regenerate
                          </button>
                        </div>
                      </div>
                    ) : null}
                  </div>
                );
              })
            )}
          </div>
        ) : null}

        {activeTab === "decisions" ? (
          <div className="space-y-3">
            {pendingDecisions.length === 0 ? (
              <p className="text-muted-foreground">
                Decision Queue is clear. No pending questions across projects or agents.
              </p>
            ) : (
              pendingDecisions.map((decision) => (
                <div
                  key={decision.id}
                  className="space-y-2.5 rounded-lg border border-warning/30 bg-warning/5 p-3"
                >
                  <div>
                    <div className="font-mono text-3xs text-warning uppercase">
                      {decision.source} clarification
                    </div>
                    <div className="mt-0.5 font-medium text-foreground">{decision.question}</div>
                    <p className="mt-1 text-muted-foreground">{decision.context}</p>
                  </div>
                  <div className="space-y-1.5">
                    {decision.options.map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => void props.onAnswerDecision(decision.id, opt.label)}
                        className={`w-full rounded-md border p-2 text-left transition-colors ${
                          opt.recommended
                            ? "border-info/40 bg-info/10 hover:bg-info/20"
                            : "border-border bg-background/60 hover:bg-accent"
                        }`}
                      >
                        <div className="font-medium text-foreground">{opt.label}</div>
                        <div className="text-2xs text-muted-foreground">{opt.description}</div>
                        {opt.tradeOff ? (
                          <div className="mt-0.5 font-mono text-3xs text-warning">
                            Trade-off: {opt.tradeOff}
                          </div>
                        ) : null}
                      </button>
                    ))}
                  </div>
                  <div className="flex gap-1.5">
                    <input
                      type="text"
                      value={customAnswers[decision.id] ?? ""}
                      onChange={(e) =>
                        setCustomAnswers((prev) => ({ ...prev, [decision.id]: e.target.value }))
                      }
                      placeholder="Or enter a custom decision..."
                      className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs"
                    />
                    <button
                      type="button"
                      onClick={() => {
                        const ans = (customAnswers[decision.id] ?? "").trim();
                        if (ans) void props.onAnswerDecision(decision.id, ans);
                      }}
                      className="rounded bg-primary px-2.5 py-1 font-mono text-3xs text-primary-foreground"
                    >
                      Submit
                    </button>
                    <button
                      type="button"
                      onClick={() => void props.onAnswerDecision(decision.id, "", true)}
                      className="rounded border border-border px-2 py-1 font-mono text-3xs hover:bg-accent"
                    >
                      Dismiss
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>
        ) : null}

        {activeTab === "mikoshi" ? (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap gap-1">
                {(["all", ...MEMORY_TIERS] as const).map((tier) => (
                  <button
                    key={tier}
                    type="button"
                    onClick={() => setMemoryTierFilter(tier)}
                    className={`rounded border px-2 py-0.5 font-mono text-3xs ${
                      memoryTierFilter === tier
                        ? "border-info/40 bg-info/15 text-info"
                        : "border-border text-muted-foreground"
                    }`}
                  >
                    {tier}
                  </button>
                ))}
              </div>
              <button
                type="button"
                onClick={handleExportMemories}
                className="rounded border border-border px-2 py-0.5 font-mono text-3xs hover:bg-accent"
              >
                Export JSON
              </button>
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (!newMemKey.trim() || !newMemContent.trim()) return;
                void props.onUpsertMemory({
                  tier: newMemTier,
                  key: newMemKey.trim(),
                  content: newMemContent.trim(),
                  tags: [newMemTier],
                });
                setNewMemKey("");
                setNewMemContent("");
              }}
              className="space-y-1.5 rounded-lg border border-border bg-background/50 p-2.5"
            >
              <div className="flex gap-1.5">
                <select
                  value={newMemTier}
                  onChange={(e) => setNewMemTier(e.target.value as CapriMemoryTier)}
                  className="rounded border border-border bg-background px-2 py-1 font-mono text-3xs"
                >
                  {MEMORY_TIERS.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
                <input
                  value={newMemKey}
                  onChange={(e) => setNewMemKey(e.target.value)}
                  placeholder="Memory key (e.g. auth-convention)"
                  className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs"
                />
              </div>
              <div className="flex gap-1.5">
                <input
                  value={newMemContent}
                  onChange={(e) => setNewMemContent(e.target.value)}
                  placeholder="Fact, preference, or convention to persist..."
                  className="flex-1 rounded border border-border bg-background px-2 py-1 text-xs"
                />
                <button
                  type="submit"
                  className="rounded bg-primary px-2.5 py-1 font-mono text-3xs text-primary-foreground"
                >
                  Store
                </button>
              </div>
            </form>

            <div className="space-y-1.5">
              {filteredMemories.map((mem) => (
                <div
                  key={mem.id}
                  className="flex items-start justify-between gap-2 rounded-lg border border-border/70 bg-background/40 p-2.5"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="rounded bg-secondary px-1.5 py-0.5 font-mono text-3xs uppercase">
                        {mem.tier}
                      </span>
                      <span className="truncate font-medium text-foreground">{mem.key}</span>
                    </div>
                    <p className="mt-1 text-muted-foreground">{mem.content}</p>
                  </div>
                  {mem.tier !== "identity" ? (
                    <button
                      type="button"
                      onClick={() => void props.onDeleteMemory(mem.id)}
                      className="shrink-0 rounded border border-border px-1.5 py-0.5 font-mono text-3xs text-destructive hover:bg-destructive/10"
                    >
                      Del
                    </button>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        ) : null}

        {activeTab === "engrams" ? (
          <div className="space-y-2">
            {snapshot.engrams.map((engram) => (
              <div
                key={engram.id}
                className="flex items-start justify-between gap-3 rounded-lg border border-border/70 bg-background/50 p-2.5"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-medium text-foreground">{engram.name}</span>
                    <span className="font-mono text-3xs text-muted-foreground">
                      weight {Math.round(engram.importance * 100)}% · ~{engram.tokenCostHint}t
                    </span>
                  </div>
                  <div className="text-2xs text-info">{engram.cognitiveFunction}</div>
                  <p className="mt-0.5 text-2xs text-muted-foreground">
                    {engram.reasoningPerspective}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => void props.onToggleEngram(engram.id, !engram.enabled)}
                  className={`shrink-0 rounded border px-2 py-1 font-mono text-3xs ${
                    engram.enabled
                      ? "border-success/40 bg-success/15 text-success"
                      : "border-border text-muted-foreground"
                  }`}
                >
                  {engram.enabled ? "ACTIVE" : "OFF"}
                </button>
              </div>
            ))}
          </div>
        ) : null}

        {activeTab === "blackwall" ? (
          <div className="space-y-4">
            <div className="space-y-2 rounded-lg border border-border bg-background/50 p-3">
              <div className="font-mono text-3xs tracking-wider text-muted-foreground uppercase">
                Autonomy Level
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                {AUTONOMY_LEVELS.map((level) => (
                  <button
                    key={level}
                    type="button"
                    onClick={() => void props.onUpdatePolicy({ autonomyLevel: level })}
                    className={`rounded border px-2.5 py-1.5 font-mono text-2xs ${
                      snapshot.policy.autonomyLevel === level
                        ? "border-info/50 bg-info/15 text-info"
                        : "border-border text-muted-foreground hover:bg-accent"
                    }`}
                  >
                    {level}
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-2 rounded-lg border border-border bg-background/50 p-3">
              <div className="font-mono text-3xs tracking-wider text-muted-foreground uppercase">
                Construct Manifestation Preferences
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <label className="flex items-center gap-1.5">
                  <span className="text-muted-foreground">Size</span>
                  <select
                    value={props.visualPrefs.size}
                    onChange={(e) =>
                      props.onVisualPrefsChange({
                        ...props.visualPrefs,
                        size: e.target.value as CapriVisualPreferences["size"],
                      })
                    }
                    className="rounded border border-border bg-background px-2 py-0.5 font-mono text-3xs"
                  >
                    <option value="sm">sm</option>
                    <option value="md">md</option>
                    <option value="lg">lg</option>
                  </select>
                </label>
                <label className="flex items-center gap-1.5">
                  <span className="text-muted-foreground">Motion</span>
                  <select
                    value={props.visualPrefs.movementIntensity}
                    onChange={(e) =>
                      props.onVisualPrefsChange({
                        ...props.visualPrefs,
                        movementIntensity: e.target
                          .value as CapriVisualPreferences["movementIntensity"],
                      })
                    }
                    className="rounded border border-border bg-background px-2 py-0.5 font-mono text-3xs"
                  >
                    <option value="off">off</option>
                    <option value="subtle">subtle</option>
                    <option value="fluid">fluid</option>
                  </select>
                </label>
                <label className="flex items-center gap-1.5">
                  <span className="text-muted-foreground">Theme</span>
                  <select
                    value={props.visualPrefs.theme}
                    onChange={(e) =>
                      props.onVisualPrefsChange({
                        ...props.visualPrefs,
                        theme: e.target.value as CapriVisualPreferences["theme"],
                      })
                    }
                    className="rounded border border-border bg-background px-2 py-0.5 font-mono text-3xs"
                  >
                    <option value="cyan">cyan</option>
                    <option value="amber">amber</option>
                    <option value="emerald">emerald</option>
                    <option value="crimson">crimson</option>
                  </select>
                </label>
                <button
                  type="button"
                  onClick={() => props.onVisualPrefsChange(DEFAULT_CAPRI_VISUAL_PREFS)}
                  className="rounded border border-border px-2 py-0.5 font-mono text-3xs hover:bg-accent"
                >
                  Reset
                </button>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-2 font-mono text-2xs">
              <div className="rounded border border-border p-2">
                <div className="text-3xs text-muted-foreground">INVOCATIONS</div>
                <div className="text-sm font-semibold">{snapshot.telemetry.totalInvocations}</div>
              </div>
              <div className="rounded border border-border p-2">
                <div className="text-3xs text-muted-foreground">COMPLETED / FAILED</div>
                <div className="text-sm font-semibold">
                  {snapshot.telemetry.tasksCompleted} / {snapshot.telemetry.tasksFailed}
                </div>
              </div>
              <div className="rounded border border-border p-2">
                <div className="text-3xs text-muted-foreground">TOKENS (DAILY)</div>
                <div className="text-sm font-semibold">
                  {snapshot.telemetry.dailyTokensUsed.toLocaleString()}
                </div>
              </div>
              <div className="rounded border border-border p-2">
                <div className="text-3xs text-muted-foreground">DECISIONS ANSWERED</div>
                <div className="text-sm font-semibold">
                  {snapshot.telemetry.clarificationsAnswered}/
                  {snapshot.telemetry.clarificationsAsked}
                </div>
              </div>
            </div>

            <div className="space-y-1">
              <div className="font-mono text-3xs tracking-wider text-muted-foreground uppercase">
                BLACKWALL Audit Log
              </div>
              {snapshot.auditLog.length === 0 ? (
                <p className="text-muted-foreground">No audit entries recorded yet.</p>
              ) : (
                snapshot.auditLog.slice(0, 12).map((entry) => (
                  <div
                    key={entry.id}
                    className="rounded border border-border/60 px-2.5 py-1.5 text-2xs"
                  >
                    <div className="flex justify-between font-mono text-3xs">
                      <span>{entry.action}</span>
                      <span
                        className={
                          entry.outcome === "allowed"
                            ? "text-success"
                            : entry.outcome === "blocked"
                              ? "text-destructive"
                              : "text-warning"
                        }
                      >
                        {entry.outcome.toUpperCase()}
                      </span>
                    </div>
                    <div className="text-muted-foreground">{entry.reason}</div>
                  </div>
                ))
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
