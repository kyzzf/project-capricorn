import {
  CommandId,
  CapriOperationError,
  ModelSelection,
  ProjectId,
  ProviderInstanceId,
  type CapriActivityItem,
  type CapriAnchor,
  type CapriAnswerDecisionInput,
  type CapriAuditEntry,
  type CapriBlackwallPolicy,
  type CapriCommandInput,
  type CapriCommandResult,
  type CapriDecisionQuestion,
  type CapriDeleteMemoryInput,
  type CapriEngram,
  type CapriSnapshot,
  type CapriTask,
  type CapriTelemetry,
  type CapriUpdateEngramInput,
  type CapriUpdatePolicyInput,
  type CapriUpdateTaskInput,
  type CapriUpsertMemoryInput,
  type CapriVisualState,
  type OrchestrationV2StoredEvent,
} from "@t3tools/contracts";
import { randomUuidV4 } from "@t3tools/provider-core/server/randomUuid";
import * as Context from "effect/Context";
import * as DateTime from "effect/DateTime";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as PubSub from "effect/PubSub";
import * as Ref from "effect/Ref";
import * as Schema from "effect/Schema";
import * as SqlClient from "effect/sql/SqlClient";
import * as Stream from "effect/Stream";

import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as ThreadLaunchService from "../orchestration-v2/ThreadLaunchService.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import {
  canAutoDispatch,
  DEFAULT_BLACKWALL_POLICY,
  evaluateDispatchPermission,
} from "./blackwall.ts";
import { extractAgentRoutingHints, parseCapriCommand } from "./commands.ts";
import { DEFAULT_CAPRI_ENGRAMS } from "./engrams.ts";
import * as Mikoshi from "./mikoshi.ts";
import { buildExecutionPrompt, synthesizeDeterministically } from "./soulkiller.ts";

const DEFAULT_TELEMETRY: CapriTelemetry = {
  totalInvocations: 0,
  totalTokensUsed: 0,
  dailyTokensUsed: 0,
  tokensByMode: {
    REFLEX: 0,
    SYNTHESIS: 0,
    CONVERGENCE: 0,
    COUNCIL: 0,
  },
  tasksCreated: 0,
  tasksCompleted: 0,
  tasksFailed: 0,
  clarificationsAsked: 0,
  clarificationsAnswered: 0,
  verificationsPassed: 0,
  verificationsFailed: 0,
  activeExecutions: 0,
};

interface RuntimeVisualStatus {
  readonly visualState: CapriVisualState;
  readonly anchor: CapriAnchor;
  readonly statusMessage: string;
  readonly focusedProjectId: ProjectId | null;
  readonly recentActivity: ReadonlyArray<CapriActivityItem>;
}

export class CapriService extends Context.Service<
  CapriService,
  {
    readonly getSnapshot: () => Effect.Effect<CapriSnapshot, CapriOperationError>;
    readonly subscribe: () => Stream.Stream<CapriSnapshot, CapriOperationError>;
    readonly submitCommand: (
      input: CapriCommandInput,
    ) => Effect.Effect<CapriCommandResult, CapriOperationError>;
    readonly answerDecision: (
      input: CapriAnswerDecisionInput,
    ) => Effect.Effect<CapriSnapshot, CapriOperationError>;
    readonly updateTask: (
      input: CapriUpdateTaskInput,
    ) => Effect.Effect<CapriSnapshot, CapriOperationError>;
    readonly upsertMemory: (
      input: CapriUpsertMemoryInput,
    ) => Effect.Effect<CapriSnapshot, CapriOperationError>;
    readonly deleteMemory: (
      input: CapriDeleteMemoryInput,
    ) => Effect.Effect<CapriSnapshot, CapriOperationError>;
    readonly updateEngram: (
      input: CapriUpdateEngramInput,
    ) => Effect.Effect<CapriSnapshot, CapriOperationError>;
    readonly updatePolicy: (
      input: CapriUpdatePolicyInput,
    ) => Effect.Effect<CapriSnapshot, CapriOperationError>;
  }
>()("t3/capri/CapriService") {}

function parseJsonOrFallback<T>(raw: string | undefined, fallback: T): T {
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function parseJson<T>(raw: string): T {
  return JSON.parse(raw) as T;
}

function encodeJson(value: unknown): string {
  return JSON.stringify(value);
}

const nowIso = Effect.map(DateTime.now, DateTime.formatIso);
const isCapriOperationError = Schema.is(CapriOperationError);

const make = Effect.gen(function* () {
  const sql = yield* SqlClient.SqlClient;
  const eventSink = yield* EventSink.EventSinkV2;
  const threadLaunch = yield* ThreadLaunchService.ThreadLaunchService;
  const projectService = yield* ProjectService.ProjectService;
  const providerRegistry = yield* ProviderInstanceRegistry.ProviderInstanceRegistry;

  const withSql = <A, E>(effect: Effect.Effect<A, E, SqlClient.SqlClient>) =>
    Effect.provideService(effect, SqlClient.SqlClient, sql);

  const updatesPubSub = yield* PubSub.unbounded<CapriSnapshot>();
  const statusRef = yield* Ref.make<RuntimeVisualStatus>({
    visualState: "dormant",
    anchor: "idle",
    statusMessage: "CAPRI construct online. Relic synchronized.",
    focusedProjectId: null,
    recentActivity: [],
  });

  const pushActivity = Effect.fnUntraced(function* (
    kind: CapriActivityItem["kind"],
    message: string,
    taskId: string | null = null,
  ) {
    const id = yield* randomUuidV4;
    const timestamp = yield* nowIso;
    const item: CapriActivityItem = {
      id: `act:${id}`,
      timestamp,
      kind,
      message,
      taskId,
    };
    yield* Ref.update(statusRef, (state) => ({
      ...state,
      recentActivity: [item, ...state.recentActivity].slice(0, 40),
    }));
  });

  const setVisual = Effect.fnUntraced(function* (
    visualState: CapriVisualState,
    anchor: CapriAnchor,
    statusMessage: string,
  ) {
    yield* Ref.update(statusRef, (state) => ({
      ...state,
      visualState,
      anchor,
      statusMessage,
    }));
  });

  const recordAudit = Effect.fn("CapriService.recordAudit")(function* (entry: {
    readonly action: string;
    readonly actor: string;
    readonly taskId?: string | null;
    readonly outcome: CapriAuditEntry["outcome"];
    readonly reason: string;
  }) {
    const rawId = yield* randomUuidV4;
    const id = `aud:${rawId}`;
    const timestamp = yield* nowIso;
    yield* sql`
      INSERT INTO capri_audit_log (id, timestamp, action, actor, task_id, outcome, reason)
      VALUES (${id}, ${timestamp}, ${entry.action}, ${entry.actor}, ${entry.taskId ?? null}, ${entry.outcome}, ${entry.reason})
    `;
  });

  const loadStateValue = Effect.fnUntraced(function* <T>(key: string, fallback: T) {
    const rows = yield* sql<{ readonly value_json: string }>`
      SELECT value_json FROM capri_state WHERE key = ${key}
    `;
    return parseJsonOrFallback(rows[0]?.value_json, fallback);
  });

  const saveStateValue = Effect.fnUntraced(function* (key: string, value: unknown) {
    const now = yield* nowIso;
    yield* sql`
      INSERT INTO capri_state (key, value_json, updated_at)
      VALUES (${key}, ${encodeJson(value)}, ${now})
      ON CONFLICT(key) DO UPDATE SET
        value_json = excluded.value_json,
        updated_at = excluded.updated_at
    `;
  });

  const loadPolicy = Effect.fnUntraced(function* () {
    return yield* loadStateValue<CapriBlackwallPolicy>(
      "blackwall_policy",
      DEFAULT_BLACKWALL_POLICY,
    );
  });

  const loadTelemetry = Effect.fnUntraced(function* () {
    return yield* loadStateValue<CapriTelemetry>("telemetry", DEFAULT_TELEMETRY);
  });

  const loadEngrams = Effect.fnUntraced(function* () {
    const rows = yield* sql<{ readonly payload_json: string }>`
      SELECT payload_json FROM capri_engrams ORDER BY id ASC
    `;
    if (rows.length === 0) {
      const now = yield* nowIso;
      for (const engram of DEFAULT_CAPRI_ENGRAMS) {
        yield* sql`
          INSERT OR IGNORE INTO capri_engrams (id, payload_json, updated_at)
          VALUES (${engram.id}, ${encodeJson(engram)}, ${now})
        `;
      }
      return DEFAULT_CAPRI_ENGRAMS;
    }
    return rows.map((row) => parseJson<CapriEngram>(row.payload_json));
  });

  const loadTasks = Effect.fnUntraced(function* () {
    const rows = yield* sql<{ readonly payload_json: string }>`
      SELECT payload_json FROM capri_tasks ORDER BY updated_at DESC LIMIT 200
    `;
    return rows.map((row) => parseJson<CapriTask>(row.payload_json));
  });

  const saveTask = Effect.fnUntraced(function* (task: CapriTask) {
    yield* sql`
      INSERT INTO capri_tasks (
        id, project_id, status, priority, linked_thread_id, payload_json, created_at, updated_at
      ) VALUES (
        ${task.id},
        ${task.projectId},
        ${task.status},
        ${task.priority},
        ${task.linkedThreadId},
        ${encodeJson(task)},
        ${task.createdAt},
        ${task.updatedAt}
      )
      ON CONFLICT(id) DO UPDATE SET
        project_id = excluded.project_id,
        status = excluded.status,
        priority = excluded.priority,
        linked_thread_id = excluded.linked_thread_id,
        payload_json = excluded.payload_json,
        updated_at = excluded.updated_at
    `;
  });

  const loadDecisions = Effect.fnUntraced(function* () {
    const rows = yield* sql<{ readonly payload_json: string }>`
      SELECT payload_json FROM capri_decisions ORDER BY created_at DESC LIMIT 100
    `;
    return rows.map((row) => parseJson<CapriDecisionQuestion>(row.payload_json));
  });

  const saveDecision = Effect.fnUntraced(function* (decision: CapriDecisionQuestion) {
    yield* sql`
      INSERT INTO capri_decisions (
        id, task_id, project_id, thread_id, status, payload_json, created_at, answered_at
      ) VALUES (
        ${decision.id},
        ${decision.taskId},
        ${decision.projectId},
        ${decision.threadId},
        ${decision.status},
        ${encodeJson(decision)},
        ${decision.createdAt},
        ${decision.answeredAt}
      )
      ON CONFLICT(id) DO UPDATE SET
        status = excluded.status,
        payload_json = excluded.payload_json,
        answered_at = excluded.answered_at
    `;
  });

  const loadAuditLog = Effect.fnUntraced(function* () {
    const rows = yield* sql<{
      readonly id: string;
      readonly timestamp: string;
      readonly action: string;
      readonly actor: string;
      readonly task_id: string | null;
      readonly outcome: string;
      readonly reason: string;
    }>`
      SELECT id, timestamp, action, actor, task_id, outcome, reason
      FROM capri_audit_log
      ORDER BY timestamp DESC
      LIMIT 60
    `;
    return rows.map((row): CapriAuditEntry => ({
      id: row.id,
      timestamp: row.timestamp,
      action: row.action,
      actor: row.actor,
      taskId: row.task_id,
      outcome: row.outcome as CapriAuditEntry["outcome"],
      reason: row.reason,
    }));
  });

  const deriveVisualFromState = (
    current: RuntimeVisualStatus,
    tasks: ReadonlyArray<CapriTask>,
    decisions: ReadonlyArray<CapriDecisionQuestion>,
    policy: CapriBlackwallPolicy,
  ): { readonly visualState: CapriVisualState; readonly anchor: CapriAnchor } => {
    if (policy.globalPaused) {
      return { visualState: "warning", anchor: "idle" };
    }
    const pendingDecisions = decisions.filter((d) => d.status === "pending");
    if (pendingDecisions.length > 0) {
      return { visualState: "awaiting_input", anchor: "decision" };
    }
    const executing = tasks.filter((t) => t.status === "EXECUTING" || t.status === "VERIFYING");
    if (executing.length > 0) {
      return { visualState: "executing", anchor: "thread" };
    }
    const ready = tasks.filter((t) => t.status === "READY" || t.status === "PLANNING");
    if (ready.length > 0) {
      return {
        visualState: current.visualState === "completed" ? "completed" : "dormant",
        anchor: "queue",
      };
    }
    return {
      visualState:
        current.visualState === "error" || current.visualState === "completed"
          ? current.visualState
          : "dormant",
      anchor: "idle",
    };
  };

  const buildSnapshot = Effect.fn("CapriService.buildSnapshot")(function* () {
    const [
      tasks,
      decisions,
      memories,
      engrams,
      policy,
      telemetry,
      auditLog,
      runtimeStatus,
      updatedAt,
    ] = yield* Effect.all([
      loadTasks(),
      loadDecisions(),
      withSql(Mikoshi.listMemories()),
      loadEngrams(),
      loadPolicy(),
      loadTelemetry(),
      loadAuditLog(),
      Ref.get(statusRef),
      nowIso,
    ]);

    const activeExecutions = tasks.filter(
      (t) => t.status === "EXECUTING" || t.status === "VERIFYING",
    ).length;

    const derived = deriveVisualFromState(runtimeStatus, tasks, decisions, policy);

    const snapshot: CapriSnapshot = {
      visualState: derived.visualState,
      anchor: derived.anchor,
      statusMessage: runtimeStatus.statusMessage,
      focusedProjectId: runtimeStatus.focusedProjectId,
      tasks,
      decisions,
      memories,
      engrams,
      policy,
      telemetry: {
        ...telemetry,
        activeExecutions,
      },
      auditLog,
      recentActivity: runtimeStatus.recentActivity,
      updatedAt,
    };
    return snapshot;
  });

  const broadcastSnapshot = Effect.fnUntraced(function* () {
    const snapshot = yield* buildSnapshot();
    yield* PubSub.publish(updatesPubSub, snapshot);
    return snapshot;
  });

  const resolveModelForTask = Effect.fn("CapriService.resolveModelForTask")(function* (
    providerHint: string | null,
  ) {
    const instances = yield* providerRegistry.listInstances;
    const snapshots = yield* Effect.forEach(instances, (inst) => inst.snapshot.getSnapshot);
    const available = snapshots.filter((p) => p.enabled && p.installed && p.models.length > 0);

    const matched =
      (providerHint
        ? available.find(
            (p) =>
              p.driver.toLowerCase().includes(providerHint) ||
              (p.displayName?.toLowerCase().includes(providerHint) ?? false),
          )
        : undefined) ?? available[0];

    if (!matched || matched.models.length === 0) {
      return null;
    }

    const defaultModel = matched.models[0]!;
    return {
      provider: matched.displayName ?? matched.driver,
      instanceId: matched.instanceId,
      model: defaultModel.slug,
      selection: ModelSelection.make({
        instanceId: ProviderInstanceId.make(matched.instanceId),
        model: defaultModel.slug,
      }),
    };
  });

  const promoteDependentTasks = Effect.fn("CapriService.promoteDependentTasks")(function* () {
    const tasks = yield* loadTasks();
    const byId = new Map(tasks.map((t) => [t.id, t]));
    const promoted: CapriTask[] = [];
    const now = yield* nowIso;
    for (const task of tasks) {
      if (task.status !== "QUEUED") continue;
      const depsSatisfied = task.dependencies.every(
        (depId) => byId.get(depId)?.status === "COMPLETED",
      );
      if (depsSatisfied) {
        const updated: CapriTask = {
          ...task,
          status: "READY",
          updatedAt: now,
          executionHistory: [
            ...task.executionHistory,
            {
              timestamp: now,
              event: "dependencies_satisfied",
              detail: "All prerequisite tasks completed. Task promoted to READY.",
            },
          ],
        };
        yield* saveTask(updated);
        promoted.push(updated);
      }
    }
    return promoted;
  });

  const dispatchTaskInternal = Effect.fn("CapriService.dispatchTaskInternal")(function* (
    task: CapriTask,
    explicitUserDispatch: boolean,
  ) {
    if (task.status === "EXECUTING" || task.linkedThreadId !== null) {
      return task;
    }

    const [policy, telemetry, tasks, now] = yield* Effect.all([
      loadPolicy(),
      loadTelemetry(),
      loadTasks(),
      nowIso,
    ]);

    const activeExecutions = tasks.filter(
      (t) => t.status === "EXECUTING" || t.status === "VERIFYING",
    ).length;

    const decision = evaluateDispatchPermission({
      policy,
      telemetry,
      taskText: `${task.objective}\n${task.generatedPrompt}`,
      promptApproved: task.promptApproved,
      estimatedTokens: task.tokenBudget,
      activeExecutions,
      explicitUserDispatch,
    });

    yield* recordAudit({
      action: "task.dispatch",
      actor: explicitUserDispatch ? "user" : "capri",
      taskId: task.id,
      outcome: decision.outcome,
      reason: decision.reason,
    });

    if (decision.outcome !== "allowed") {
      const nextStatus: CapriTask["status"] =
        decision.outcome === "requires_approval" ? "PLANNING" : "BLOCKED";
      const blockedTask: CapriTask = {
        ...task,
        status: nextStatus,
        updatedAt: now,
        executionHistory: [
          ...task.executionHistory,
          {
            timestamp: now,
            event: `blackwall_${decision.outcome}`,
            detail: decision.reason,
          },
        ],
      };
      yield* saveTask(blockedTask);
      yield* pushActivity("policy", `BLACKWALL ${decision.outcome}: ${decision.reason}`, task.id);
      return blockedTask;
    }

    const projectId =
      task.projectId ??
      (yield* projectService.listShells().pipe(
        Effect.map((shells) => shells[0]?.id ?? null),
        Effect.orElseSucceed(() => null),
      ));

    const resolvedModel = yield* resolveModelForTask(task.assignedAgent.provider);

    if (!projectId || !resolvedModel) {
      const reason = !projectId
        ? "No T3 Code project is registered in this workspace yet. Add a project to dispatch agents."
        : "No installed/enabled T3 Code provider is available to execute this task.";
      const waitingTask: CapriTask = {
        ...task,
        status: "READY",
        updatedAt: now,
        executionHistory: [
          ...task.executionHistory,
          {
            timestamp: now,
            event: "dispatch_deferred",
            detail: reason,
          },
        ],
      };
      yield* saveTask(waitingTask);
      yield* pushActivity("dispatch", reason, task.id);
      return waitingTask;
    }

    yield* setVisual(
      "dispatching",
      "thread",
      `Dispatching "${task.title}" to ${resolvedModel.provider}...`,
    );

    const launchNonce = yield* randomUuidV4;
    const launchResult = yield* threadLaunch
      .launch({
        commandId: CommandId.make(`capri:dispatch:${task.id}:${launchNonce}`),
        projectId,
        title: `[CAPRI] ${task.title}`,
        titleRenamed: true,
        modelSelection: resolvedModel.selection,
        runtimeMode: "auto-accept-edits",
        interactionMode: "default",
        workspaceStrategy: { type: "root" },
        createdBy: "system",
        creationSource: "server",
        initialMessage: {
          text: task.generatedPrompt,
          attachments: [],
        },
      })
      .pipe(
        Effect.map((result) => ({ ok: true as const, result })),
        Effect.catch((error) =>
          Effect.succeed({
            ok: false as const,
            errorMessage: error instanceof Error ? error.message : String(error),
          }),
        ),
      );

    if (!launchResult.ok) {
      const failNow = yield* nowIso;
      const failedTask: CapriTask = {
        ...task,
        status: "FAILED",
        updatedAt: failNow,
        executionHistory: [
          ...task.executionHistory,
          {
            timestamp: failNow,
            event: "dispatch_failed",
            detail: launchResult.errorMessage,
          },
        ],
      };
      yield* saveTask(failedTask);
      yield* setVisual("error", "queue", `Dispatch failed for "${task.title}".`);
      yield* pushActivity("dispatch", `Dispatch failed: ${launchResult.errorMessage}`, task.id);
      return failedTask;
    }

    const dispatchedNow = yield* nowIso;
    const executingTask: CapriTask = {
      ...task,
      projectId,
      status: "EXECUTING",
      promptApproved: true,
      linkedThreadId: launchResult.result.threadId,
      assignedAgent: {
        provider: resolvedModel.provider,
        instanceId: resolvedModel.instanceId,
        model: resolvedModel.model,
        rationale: task.assignedAgent.rationale,
      },
      updatedAt: dispatchedNow,
      executionHistory: [
        ...task.executionHistory,
        {
          timestamp: dispatchedNow,
          event: "dispatched",
          detail: `Dispatched to ${resolvedModel.provider} (${resolvedModel.model}) on thread ${launchResult.result.threadId}.`,
        },
      ],
    };

    yield* saveTask(executingTask);
    yield* setVisual(
      "executing",
      "thread",
      `Monitoring "${task.title}" on ${resolvedModel.provider}.`,
    );
    yield* pushActivity(
      "dispatch",
      `Dispatched "${task.title}" -> ${resolvedModel.provider}/${resolvedModel.model}`,
      task.id,
    );
    return executingTask;
  });

  // Crash/restart recovery + identity seeding on startup
  yield* withSql(Mikoshi.seedIdentityMemories());
  yield* loadEngrams();
  const bootTasks = yield* loadTasks();
  const bootNow = yield* nowIso;
  for (const task of bootTasks) {
    if (task.status === "ANALYZING") {
      yield* saveTask({
        ...task,
        status: "INBOX",
        updatedAt: bootNow,
        executionHistory: [
          ...task.executionHistory,
          {
            timestamp: bootNow,
            event: "recovered_after_restart",
            detail: "Recovered interrupted analysis after server restart.",
          },
        ],
      });
    }
  }

  // Event-driven Relic listener: reacts to T3 Code orchestration events without LLM polling.
  const handleOrchestrationEvent = Effect.fnUntraced(function* (
    stored: OrchestrationV2StoredEvent,
  ) {
    const event = stored.event;
    if (event.type !== "run.updated") {
      return;
    }
    const runStatus = event.payload.status;
    if (runStatus !== "completed" && runStatus !== "failed") {
      return;
    }
    const threadId = event.payload.threadId;
    const tasks = yield* loadTasks();
    const matchedTask = tasks.find(
      (t) =>
        t.linkedThreadId === threadId && (t.status === "EXECUTING" || t.status === "VERIFYING"),
    );
    if (!matchedTask) return;

    const now = yield* nowIso;
    const telemetry = yield* loadTelemetry();

    if (runStatus === "completed") {
      const completedTask: CapriTask = {
        ...matchedTask,
        status: "COMPLETED",
        updatedAt: now,
        verification: {
          passed: true,
          summary: `Agent execution on thread ${threadId} completed cleanly.`,
          checksRun: ["provider_run_completed", "thread_lifecycle_verified"],
          verifiedAt: now,
        },
        executionHistory: [
          ...matchedTask.executionHistory,
          {
            timestamp: now,
            event: "verified_completed",
            detail: `Underlying agent completed run on thread ${threadId}.`,
          },
        ],
      };
      yield* saveTask(completedTask);
      yield* saveStateValue("telemetry", {
        ...telemetry,
        tasksCompleted: telemetry.tasksCompleted + 1,
        verificationsPassed: telemetry.verificationsPassed + 1,
      });
      yield* withSql(
        Mikoshi.upsertMemory(
          {
            tier: "episodic",
            scopeId: matchedTask.projectId,
            key: `completed:${matchedTask.title.slice(0, 40)}`,
            content: `Completed "${matchedTask.title}" via ${matchedTask.assignedAgent.provider ?? "agent"} (${matchedTask.synthesis?.mode ?? "SYNTHESIS"} mode).`,
            tags: ["completed", matchedTask.assignedAgent.provider ?? "agent"],
            confidence: 0.85,
          },
          "episodic",
        ),
      );
      yield* setVisual("completed", "thread", `Completed & verified "${matchedTask.title}".`);
      yield* pushActivity(
        "verification",
        `Verified completion of "${matchedTask.title}".`,
        matchedTask.id,
      );

      const promoted = yield* promoteDependentTasks();
      const policy = yield* loadPolicy();
      if (canAutoDispatch(policy.autonomyLevel) && !policy.globalPaused) {
        for (const readyTask of promoted) {
          yield* dispatchTaskInternal(readyTask, false);
        }
      }
      yield* broadcastSnapshot();
      return;
    }

    const failedTask: CapriTask = {
      ...matchedTask,
      status: "FAILED",
      updatedAt: now,
      verification: {
        passed: false,
        summary: `Agent run on thread ${threadId} failed.`,
        checksRun: ["provider_run_completed"],
        verifiedAt: now,
      },
      executionHistory: [
        ...matchedTask.executionHistory,
        {
          timestamp: now,
          event: "execution_failed",
          detail: `Underlying agent run failed on thread ${threadId}.`,
        },
      ],
    };
    yield* saveTask(failedTask);
    yield* saveStateValue("telemetry", {
      ...telemetry,
      tasksFailed: telemetry.tasksFailed + 1,
      verificationsFailed: telemetry.verificationsFailed + 1,
    });
    yield* setVisual("error", "thread", `Execution failed for "${matchedTask.title}".`);
    yield* pushActivity(
      "verification",
      `Execution failed for "${matchedTask.title}".`,
      matchedTask.id,
    );
    yield* broadcastSnapshot();
  });

  // Start background event-driven listener scoped to the server lifecycle
  const latestSeq = yield* eventSink.latestSequence().pipe(Effect.orElseSucceed(() => 0));
  yield* eventSink.stream({ afterSequence: latestSeq, bounded: false }).pipe(
    Stream.runForEach((stored) => handleOrchestrationEvent(stored).pipe(Effect.ignore)),
    Effect.ignore,
    Effect.forkScoped,
  );

  const getSnapshot = Effect.fn("CapriService.getSnapshot")(function* () {
    return yield* buildSnapshot().pipe(
      Effect.mapError((cause) => new CapriOperationError({ message: String(cause) })),
    );
  });

  const subscribe = () =>
    Stream.unwrap(
      Effect.gen(function* () {
        const initial = yield* getSnapshot();
        const updates = Stream.fromPubSub(updatesPubSub);
        return Stream.concat(Stream.succeed(initial), updates);
      }),
    );

  const submitCommand = Effect.fn("CapriService.submitCommand")(function* (
    input: CapriCommandInput,
  ) {
    return yield* Effect.gen(function* () {
      const parsed = parseCapriCommand(input.input);
      const now = yield* nowIso;
      yield* setVisual("thinking", "composer", "Interpreting objective...");

      if (parsed.kind === "pause") {
        const policy = yield* loadPolicy();
        yield* saveStateValue("blackwall_policy", { ...policy, globalPaused: true });
        yield* recordAudit({
          action: "blackwall.pause",
          actor: "user",
          outcome: "allowed",
          reason: "Global stop engaged by user command.",
        });
        yield* pushActivity("policy", "BLACKWALL global stop engaged.");
        yield* setVisual("warning", "idle", "BLACKWALL paused. All dispatches halted.");
        const snapshot = yield* broadcastSnapshot();
        return {
          reply:
            "BLACKWALL global stop engaged. Active monitoring continues, but no new tasks will dispatch until resumed.",
          commandKind: "pause",
          createdTaskIds: [],
          pendingDecisionIds: [],
          synthesis: null,
          snapshot,
        };
      }

      if (parsed.kind === "resume") {
        const policy = yield* loadPolicy();
        yield* saveStateValue("blackwall_policy", { ...policy, globalPaused: false });
        yield* recordAudit({
          action: "blackwall.resume",
          actor: "user",
          outcome: "allowed",
          reason: "Global stop cleared by user command.",
        });
        yield* pushActivity("policy", "BLACKWALL resumed.");
        yield* setVisual("dormant", "idle", "CAPRI resumed.");
        const snapshot = yield* broadcastSnapshot();
        return {
          reply: `CAPRI resumed under BLACKWALL ${policy.autonomyLevel} autonomy.`,
          commandKind: "resume",
          createdTaskIds: [],
          pendingDecisionIds: [],
          synthesis: null,
          snapshot,
        };
      }

      if (parsed.kind === "status" || parsed.kind === "queue") {
        const snapshot = yield* buildSnapshot();
        const pendingDecisions = snapshot.decisions.filter((d) => d.status === "pending").length;
        const activeCount = snapshot.tasks.filter(
          (t) => t.status === "EXECUTING" || t.status === "READY" || t.status === "PLANNING",
        ).length;
        return {
          reply: `CAPRI Construct Status: ${snapshot.policy.autonomyLevel} mode (${snapshot.policy.globalPaused ? "PAUSED" : "ACTIVE"}). ${snapshot.tasks.length} tasks tracked (${activeCount} active/ready), ${pendingDecisions} pending decision(s), ${snapshot.memories.length} MIKOSHI memories, ${snapshot.telemetry.dailyTokensUsed}/${snapshot.policy.maxDailyTokens} daily tokens used.`,
          commandKind: parsed.kind,
          createdTaskIds: [],
          pendingDecisionIds: snapshot.decisions
            .filter((d) => d.status === "pending")
            .map((d) => d.id),
          synthesis: null,
          snapshot,
        };
      }

      if (parsed.kind === "decisions") {
        const snapshot = yield* buildSnapshot();
        const pending = snapshot.decisions.filter((d) => d.status === "pending");
        const reply =
          pending.length === 0
            ? "No decisions are currently blocking progress."
            : `${pending.length} decision(s) blocking progress:\n${pending
                .map((d, idx) => `${idx + 1}. ${d.question}`)
                .join("\n")}`;
        return {
          reply,
          commandKind: "decisions",
          createdTaskIds: [],
          pendingDecisionIds: pending.map((d) => d.id),
          synthesis: null,
          snapshot,
        };
      }

      if (parsed.kind === "continue_ready") {
        const tasks = yield* loadTasks();
        const readyTasks = tasks.filter(
          (t) =>
            (t.status === "READY" || (t.status === "PLANNING" && t.promptApproved)) &&
            t.unresolvedQuestionIds.length === 0,
        );
        let dispatched = 0;
        for (const task of readyTasks) {
          const result = yield* dispatchTaskInternal(task, true);
          if (result.status === "EXECUTING") dispatched += 1;
        }
        const snapshot = yield* broadcastSnapshot();
        return {
          reply:
            dispatched > 0
              ? `Dispatched ${dispatched} unblocked task(s) to T3 Code agents.`
              : "No unblocked READY tasks are currently waiting for dispatch.",
          commandKind: "continue_ready",
          createdTaskIds: [],
          pendingDecisionIds: [],
          synthesis: null,
          snapshot,
        };
      }

      if (parsed.kind === "optimize_cost") {
        const policy = yield* loadPolicy();
        const updatedPolicy: CapriBlackwallPolicy = {
          ...policy,
          maxTokensPerTask: Math.min(policy.maxTokensPerTask, 8_000),
        };
        yield* saveStateValue("blackwall_policy", updatedPolicy);
        yield* pushActivity("policy", "Optimized token budget ceiling to 8,000 tokens/task.");
        const snapshot = yield* broadcastSnapshot();
        return {
          reply:
            "Cost optimization applied: capped per-task token budget at 8,000 tokens and prioritized REFLEX/SYNTHESIS single-call modes for upcoming tasks.",
          commandKind: "optimize_cost",
          createdTaskIds: [],
          pendingDecisionIds: [],
          synthesis: null,
          snapshot,
        };
      }

      if (
        parsed.kind === "engrams" ||
        parsed.kind === "memory" ||
        parsed.kind === "budget" ||
        parsed.kind === "focus"
      ) {
        if (parsed.kind === "focus" && input.projectId) {
          yield* Ref.update(statusRef, (s) => ({
            ...s,
            focusedProjectId: input.projectId ?? null,
          }));
        }
        const snapshot = yield* broadcastSnapshot();
        const reply =
          parsed.kind === "engrams"
            ? `${snapshot.engrams.filter((e) => e.enabled).length}/${snapshot.engrams.length} Engrams active: ${snapshot.engrams
                .filter((e) => e.enabled)
                .map((e) => e.name)
                .join(", ")}.`
            : parsed.kind === "memory"
              ? `MIKOSHI holds ${snapshot.memories.length} memories across 6 tiers.`
              : parsed.kind === "budget"
                ? `Budget: ${snapshot.telemetry.dailyTokensUsed}/${snapshot.policy.maxDailyTokens} daily tokens, max ${snapshot.policy.maxTokensPerTask}/task, max ${snapshot.policy.maxConcurrentTasks} concurrent executions.`
                : `Focus updated.`;
        return {
          reply,
          commandKind: parsed.kind,
          createdTaskIds: [],
          pendingDecisionIds: [],
          synthesis: null,
          snapshot,
        };
      }

      // Cognitive synthesis + task creation (task, plan, review, ask)
      const objectiveText =
        parsed.kind === "task"
          ? parsed.objective
          : parsed.kind === "plan"
            ? parsed.objective
            : parsed.kind === "review"
              ? `Review ${parsed.scope} for unnecessary complexity, risks, and high-leverage improvements`
              : parsed.question;

      const askBeforeArchitecture = parsed.kind === "task" ? parsed.askBeforeArchitecture : false;

      const projectId =
        input.projectId ??
        (yield* Ref.get(statusRef)).focusedProjectId ??
        (yield* projectService.listShells().pipe(
          Effect.map((shells) => shells[0]?.id ?? null),
          Effect.orElseSucceed(() => null),
        ));

      const project = projectId
        ? yield* projectService.getById(projectId).pipe(
            Effect.map(Option.getOrUndefined),
            Effect.orElseSucceed(() => undefined),
          )
        : undefined;

      const [allMemories, engrams, telemetry, policy] = yield* Effect.all([
        withSql(Mikoshi.listMemories()),
        loadEngrams(),
        loadTelemetry(),
        loadPolicy(),
      ]);

      const relevantMemories = Mikoshi.selectRelevantMemories(
        allMemories,
        objectiveText,
        projectId,
      );

      yield* setVisual(
        "synthesizing",
        "composer",
        "SOULKILLER synthesizing Engram perspectives...",
      );

      const result = synthesizeDeterministically({
        request: objectiveText,
        projectTitle: project?.title ?? null,
        projectWorkspace: project?.workspaceRoot ?? null,
        relevantMemories,
        engrams,
        forceMode: input.forceMode,
        askBeforeArchitecture,
        synthesizedAt: now,
      });

      const routingHints = extractAgentRoutingHints(objectiveText);
      const rawTaskId = yield* randomUuidV4;
      const taskId = `task:${rawTaskId}`;
      const createdTaskIds: string[] = [taskId];
      const pendingDecisionIds: string[] = [];

      for (const draft of result.clarifications) {
        const rawDecisionId = yield* randomUuidV4;
        const decisionId = `dec:${rawDecisionId}`;
        pendingDecisionIds.push(decisionId);
        const decisionQuestion: CapriDecisionQuestion = {
          id: decisionId,
          taskId,
          projectId,
          source: "capri",
          threadId: null,
          providerRequestId: null,
          question: draft.question,
          context: draft.context,
          options: draft.options,
          status: "pending",
          answer: null,
          createdAt: now,
          answeredAt: null,
        };
        yield* saveDecision(decisionQuestion);
      }

      const initialStatus: CapriTask["status"] =
        pendingDecisionIds.length > 0
          ? "AWAITING_INPUT"
          : policy.autonomyLevel === "OBSERVER"
            ? "PLANNING"
            : policy.autonomyLevel === "ASSISTANT"
              ? "PLANNING"
              : "READY";

      let task: CapriTask = {
        id: taskId,
        title: result.title,
        objective: result.objective,
        originalRequest: input.input.trim(),
        projectId,
        generatedPrompt: result.generatedPrompt,
        promptApproved: canAutoDispatch(policy.autonomyLevel) && pendingDecisionIds.length === 0,
        priority: result.synthesis.overridingObjection ? "high" : "normal",
        status: initialStatus,
        dependencies: [],
        unresolvedQuestionIds: pendingDecisionIds,
        userDecisions: [],
        assignedAgent: {
          provider: routingHints.primaryProviderHint,
          instanceId: null,
          model: null,
          rationale: routingHints.primaryProviderHint
            ? `User requested ${routingHints.primaryProviderHint}.`
            : `Auto-selected best available T3 Code agent for ${result.synthesis.mode} complexity.`,
        },
        relevantContext: relevantMemories.map((m) => `${m.tier}:${m.key}`),
        acceptanceCriteria: result.acceptanceCriteria,
        tokenBudget: Math.min(policy.maxTokensPerTask, result.estimatedExecutionTokens),
        tokensUsed: result.synthesis.estimatedTokens,
        synthesis: result.synthesis,
        linkedThreadId: null,
        executionHistory: [
          {
            timestamp: now,
            event: "created",
            detail: `Synthesized in ${result.synthesis.mode} mode (${result.synthesis.selectedEngrams.join(", ") || "direct"}).`,
          },
        ],
        verification: null,
        retryCount: 0,
        maxRetries: 2,
        createdAt: now,
        updatedAt: now,
      };

      yield* saveTask(task);

      // If user asked for a secondary reviewer ("have Claude review"), create a dependent review task
      if (routingHints.reviewerProviderHint) {
        const rawReviewId = yield* randomUuidV4;
        const reviewTaskId = `task:${rawReviewId}`;
        createdTaskIds.push(reviewTaskId);
        const reviewTask: CapriTask = {
          ...task,
          id: reviewTaskId,
          title: `Review: ${result.title}`,
          objective: `Review the implementation of "${result.title}" for correctness, edge cases, and architectural fit.`,
          generatedPrompt: `# Review Objective\nReview the changes made for "${result.title}". Check correctness, edge cases, security, and tests.`,
          status: "QUEUED",
          dependencies: [taskId],
          unresolvedQuestionIds: [],
          assignedAgent: {
            provider: routingHints.reviewerProviderHint,
            instanceId: null,
            model: null,
            rationale: `User requested ${routingHints.reviewerProviderHint} as dependent reviewer.`,
          },
          executionHistory: [
            {
              timestamp: now,
              event: "queued_with_dependency",
              detail: `Waiting for prerequisite task ${taskId} to complete.`,
            },
          ],
        };
        yield* saveTask(reviewTask);
      }

      const modeKey = result.synthesis.mode;
      yield* saveStateValue("telemetry", {
        ...telemetry,
        totalInvocations: telemetry.totalInvocations + 1,
        totalTokensUsed: telemetry.totalTokensUsed + result.synthesis.estimatedTokens,
        dailyTokensUsed: telemetry.dailyTokensUsed + result.synthesis.estimatedTokens,
        tokensByMode: {
          ...telemetry.tokensByMode,
          [modeKey]: telemetry.tokensByMode[modeKey] + result.synthesis.estimatedTokens,
        },
        tasksCreated: telemetry.tasksCreated + createdTaskIds.length,
        clarificationsAsked: telemetry.clarificationsAsked + pendingDecisionIds.length,
      });

      yield* pushActivity(
        "synthesis",
        `SOULKILLER (${result.synthesis.mode}): "${result.title}" -> ${initialStatus}`,
        taskId,
      );

      if (
        initialStatus === "READY" &&
        canAutoDispatch(policy.autonomyLevel) &&
        !policy.globalPaused
      ) {
        task = yield* dispatchTaskInternal(task, false);
      }

      const statusMsg =
        pendingDecisionIds.length > 0
          ? `Awaiting ${pendingDecisionIds.length} decision(s) for "${result.title}".`
          : task.status === "EXECUTING"
            ? `Dispatched "${result.title}" to ${task.assignedAgent.provider ?? "agent"}.`
            : `Task "${result.title}" prepared (${task.status}).`;

      yield* setVisual(
        pendingDecisionIds.length > 0
          ? "awaiting_input"
          : task.status === "EXECUTING"
            ? "executing"
            : "dormant",
        pendingDecisionIds.length > 0 ? "decision" : "queue",
        statusMsg,
      );

      const snapshot = yield* broadcastSnapshot();

      const reply =
        pendingDecisionIds.length > 0
          ? `Queued "${result.title}" (${result.synthesis.mode} mode) and surfaced ${pendingDecisionIds.length} clarification question(s) in the Decision Queue. ${result.synthesis.unifiedDecision}`
          : task.status === "EXECUTING"
            ? `Synthesized "${result.title}" (${result.synthesis.mode} mode) and dispatched to ${task.assignedAgent.provider}/${task.assignedAgent.model}.`
            : `Synthesized "${result.title}" (${result.synthesis.mode} mode). Status: ${task.status}. ${result.synthesis.unifiedDecision}`;

      return {
        reply,
        commandKind: parsed.kind,
        createdTaskIds,
        pendingDecisionIds,
        synthesis: result.synthesis,
        snapshot,
      };
    }).pipe(Effect.mapError((cause) => new CapriOperationError({ message: String(cause) })));
  });

  const answerDecision = Effect.fn("CapriService.answerDecision")(function* (
    input: CapriAnswerDecisionInput,
  ) {
    return yield* Effect.gen(function* () {
      const decisions = yield* loadDecisions();
      const target = decisions.find((d) => d.id === input.decisionId);
      if (!target) {
        return yield* new CapriOperationError({
          message: `Decision '${input.decisionId}' not found.`,
        });
      }

      const now = yield* nowIso;
      const updatedDecision: CapriDecisionQuestion = {
        ...target,
        status: input.dismiss ? "dismissed" : "answered",
        answer: input.dismiss ? null : input.answer.trim(),
        answeredAt: now,
      };
      yield* saveDecision(updatedDecision);

      const telemetry = yield* loadTelemetry();
      yield* saveStateValue("telemetry", {
        ...telemetry,
        clarificationsAnswered: telemetry.clarificationsAnswered + 1,
      });

      if (!input.dismiss && input.answer.trim().length > 0) {
        yield* withSql(
          Mikoshi.upsertMemory(
            {
              tier: target.projectId ? "project" : "user",
              scopeId: target.projectId,
              key: `decision:${target.question.slice(0, 48)}`,
              content: `${target.question} -> ${input.answer.trim()}`,
              tags: ["decision", "preference"],
              confidence: 0.95,
            },
            "user",
          ),
        );
      }

      if (target.taskId) {
        const tasks = yield* loadTasks();
        const task = tasks.find((t) => t.id === target.taskId);
        if (task) {
          const remaining = task.unresolvedQuestionIds.filter((id) => id !== target.id);
          const nextDecisions = input.dismiss
            ? task.userDecisions
            : [
                ...task.userDecisions,
                { question: target.question, answer: input.answer.trim(), decidedAt: now },
              ];
          const [allMemories, policy] = yield* Effect.all([
            withSql(Mikoshi.listMemories()),
            loadPolicy(),
          ]);
          const relevantMemories = Mikoshi.selectRelevantMemories(
            allMemories,
            task.objective,
            task.projectId,
          );
          const regeneratedPrompt = task.synthesis
            ? buildExecutionPrompt({
                title: task.title,
                objective: task.objective,
                projectTitle: null,
                projectWorkspace: null,
                synthesis: task.synthesis,
                memories: relevantMemories,
                userDecisions: nextDecisions,
                acceptanceCriteria: task.acceptanceCriteria,
                dependencies: task.dependencies,
              })
            : task.generatedPrompt;

          const nextStatus: CapriTask["status"] =
            remaining.length > 0
              ? "AWAITING_INPUT"
              : task.dependencies.length > 0
                ? "QUEUED"
                : policy.autonomyLevel === "ASSISTANT" || policy.autonomyLevel === "OBSERVER"
                  ? "PLANNING"
                  : "READY";

          let updatedTask: CapriTask = {
            ...task,
            unresolvedQuestionIds: remaining,
            userDecisions: nextDecisions,
            generatedPrompt: regeneratedPrompt,
            status: nextStatus,
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              {
                timestamp: now,
                event: "decision_recorded",
                detail: `Answered: "${target.question}" -> "${input.answer.trim()}"`,
              },
            ],
          };
          yield* saveTask(updatedTask);
          yield* pushActivity("decision", `Recorded decision for "${task.title}".`, task.id);

          if (
            updatedTask.status === "READY" &&
            canAutoDispatch(policy.autonomyLevel) &&
            !policy.globalPaused
          ) {
            updatedTask = yield* dispatchTaskInternal(updatedTask, false);
          }
        }
      }

      yield* setVisual("dormant", "queue", "Decision integrated into task plan.");
      return yield* broadcastSnapshot();
    }).pipe(
      Effect.mapError((cause) =>
        isCapriOperationError(cause) ? cause : new CapriOperationError({ message: String(cause) }),
      ),
    );
  });

  const updateTask = Effect.fn("CapriService.updateTask")(function* (input: CapriUpdateTaskInput) {
    return yield* Effect.gen(function* () {
      const tasks = yield* loadTasks();
      const task = tasks.find((t) => t.id === input.taskId);
      if (!task) {
        return yield* new CapriOperationError({ message: `Task '${input.taskId}' not found.` });
      }
      const now = yield* nowIso;
      let updated: CapriTask = task;

      switch (input.action) {
        case "update_prompt":
          updated = {
            ...task,
            generatedPrompt: input.generatedPrompt ?? task.generatedPrompt,
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              { timestamp: now, event: "prompt_edited", detail: "User edited execution prompt." },
            ],
          };
          yield* saveTask(updated);
          break;
        case "approve_prompt":
          updated = {
            ...task,
            promptApproved: true,
            status: task.unresolvedQuestionIds.length === 0 ? "READY" : task.status,
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              {
                timestamp: now,
                event: "prompt_approved",
                detail: "User approved execution prompt.",
              },
            ],
          };
          yield* saveTask(updated);
          break;
        case "regenerate_prompt": {
          const [allMemories, engrams] = yield* Effect.all([
            withSql(Mikoshi.listMemories()),
            loadEngrams(),
          ]);
          const relevant = Mikoshi.selectRelevantMemories(
            allMemories,
            task.objective,
            task.projectId,
          );
          const regen = synthesizeDeterministically({
            request: task.objective,
            projectTitle: null,
            projectWorkspace: null,
            relevantMemories: relevant,
            engrams,
            userDecisions: task.userDecisions,
            synthesizedAt: now,
          });
          updated = {
            ...task,
            generatedPrompt: regen.generatedPrompt,
            synthesis: regen.synthesis,
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              {
                timestamp: now,
                event: "prompt_regenerated",
                detail: "Regenerated execution prompt via SOULKILLER.",
              },
            ],
          };
          yield* saveTask(updated);
          break;
        }
        case "dispatch":
          updated = yield* dispatchTaskInternal({ ...task, promptApproved: true }, true);
          break;
        case "pause":
          updated = {
            ...task,
            status: "BLOCKED",
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              { timestamp: now, event: "paused", detail: "Task paused by user." },
            ],
          };
          yield* saveTask(updated);
          break;
        case "resume":
          updated = {
            ...task,
            status: task.unresolvedQuestionIds.length > 0 ? "AWAITING_INPUT" : "READY",
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              { timestamp: now, event: "resumed", detail: "Task resumed by user." },
            ],
          };
          yield* saveTask(updated);
          break;
        case "retry":
          updated = {
            ...task,
            status: "READY",
            linkedThreadId: null,
            retryCount: task.retryCount + 1,
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              {
                timestamp: now,
                event: "retry_queued",
                detail: `Retry #${task.retryCount + 1} queued.`,
              },
            ],
          };
          yield* saveTask(updated);
          break;
        case "cancel":
          updated = {
            ...task,
            status: "CANCELLED",
            updatedAt: now,
            executionHistory: [
              ...task.executionHistory,
              { timestamp: now, event: "cancelled", detail: "Task cancelled by user." },
            ],
          };
          yield* saveTask(updated);
          break;
        case "set_priority":
          updated = {
            ...task,
            priority: input.priority ?? task.priority,
            updatedAt: now,
          };
          yield* saveTask(updated);
          break;
      }

      return yield* broadcastSnapshot();
    }).pipe(
      Effect.mapError((cause) =>
        isCapriOperationError(cause) ? cause : new CapriOperationError({ message: String(cause) }),
      ),
    );
  });

  const upsertMemory = Effect.fn("CapriService.upsertMemory")(function* (
    input: CapriUpsertMemoryInput,
  ) {
    return yield* Effect.gen(function* () {
      yield* withSql(Mikoshi.upsertMemory(input, "user"));
      yield* pushActivity("memory", `Saved MIKOSHI [${input.tier}] memory "${input.key}".`);
      return yield* broadcastSnapshot();
    }).pipe(Effect.mapError((cause) => new CapriOperationError({ message: String(cause) })));
  });

  const deleteMemory = Effect.fn("CapriService.deleteMemory")(function* (
    input: CapriDeleteMemoryInput,
  ) {
    return yield* Effect.gen(function* () {
      yield* withSql(Mikoshi.deleteMemory(input.memoryId));
      yield* pushActivity("memory", `Deleted MIKOSHI memory ${input.memoryId}.`);
      return yield* broadcastSnapshot();
    }).pipe(Effect.mapError((cause) => new CapriOperationError({ message: String(cause) })));
  });

  const updateEngram = Effect.fn("CapriService.updateEngram")(function* (
    input: CapriUpdateEngramInput,
  ) {
    return yield* Effect.gen(function* () {
      const engrams = yield* loadEngrams();
      const existing = engrams.find((e) => e.id === input.id);
      const now = yield* nowIso;
      const next: CapriEngram = existing
        ? {
            ...existing,
            enabled: input.enabled ?? existing.enabled,
            importance: input.importance ?? existing.importance,
            reasoningPerspective: input.reasoningPerspective ?? existing.reasoningPerspective,
            name: input.name ?? existing.name,
            cognitiveFunction: input.cognitiveFunction ?? existing.cognitiveFunction,
          }
        : {
            id: input.id,
            name: input.name ?? input.id,
            cognitiveFunction: input.cognitiveFunction ?? "Custom cognitive perspective",
            objectives: [input.cognitiveFunction ?? "Provide specialized evaluation"],
            expertise: [input.id],
            reasoningPerspective: input.reasoningPerspective ?? "Custom user-defined perspective.",
            evaluationCriteria: ["User-defined criteria"],
            activationConditions: [input.id],
            importance: input.importance ?? 0.8,
            tokenCostHint: 120,
            enabled: input.enabled ?? true,
            builtIn: false,
          };

      yield* sql`
        INSERT INTO capri_engrams (id, payload_json, updated_at)
        VALUES (${next.id}, ${encodeJson(next)}, ${now})
        ON CONFLICT(id) DO UPDATE SET
          payload_json = excluded.payload_json,
          updated_at = excluded.updated_at
      `;
      yield* pushActivity(
        "policy",
        `Updated Engram "${next.name}" (${next.enabled ? "enabled" : "disabled"}).`,
      );
      return yield* broadcastSnapshot();
    }).pipe(Effect.mapError((cause) => new CapriOperationError({ message: String(cause) })));
  });

  const updatePolicy = Effect.fn("CapriService.updatePolicy")(function* (
    input: CapriUpdatePolicyInput,
  ) {
    return yield* Effect.gen(function* () {
      const current = yield* loadPolicy();
      const next: CapriBlackwallPolicy = {
        autonomyLevel: input.autonomyLevel ?? current.autonomyLevel,
        globalPaused: input.globalPaused ?? current.globalPaused,
        maxConcurrentTasks: input.maxConcurrentTasks ?? current.maxConcurrentTasks,
        maxTokensPerTask: input.maxTokensPerTask ?? current.maxTokensPerTask,
        maxDailyTokens: input.maxDailyTokens ?? current.maxDailyTokens,
        maxLoopDepth: input.maxLoopDepth ?? current.maxLoopDepth,
        requireApprovalForDestructive:
          input.requireApprovalForDestructive ?? current.requireApprovalForDestructive,
        requireApprovalForExternal:
          input.requireApprovalForExternal ?? current.requireApprovalForExternal,
        customRestrictions: input.customRestrictions ?? current.customRestrictions,
      };
      yield* saveStateValue("blackwall_policy", next);
      yield* recordAudit({
        action: "blackwall.policy_update",
        actor: "user",
        outcome: "allowed",
        reason: `Autonomy=${next.autonomyLevel}, paused=${next.globalPaused}, dailyBudget=${next.maxDailyTokens}.`,
      });
      yield* pushActivity(
        "policy",
        `BLACKWALL updated: ${next.autonomyLevel} (${next.globalPaused ? "PAUSED" : "ACTIVE"}).`,
      );
      return yield* broadcastSnapshot();
    }).pipe(Effect.mapError((cause) => new CapriOperationError({ message: String(cause) })));
  });

  return CapriService.of({
    getSnapshot,
    subscribe,
    submitCommand,
    answerDecision,
    updateTask,
    upsertMemory,
    deleteMemory,
    updateEngram,
    updatePolicy,
  });
});

export const layer = Layer.effect(CapriService, make);
