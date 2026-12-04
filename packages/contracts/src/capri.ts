import * as Schema from "effect/Schema";
import { ProjectId, ThreadId } from "./baseSchemas.ts";

export const CapriTaskStatus = Schema.Literals([
  "INBOX",
  "ANALYZING",
  "AWAITING_INPUT",
  "PLANNING",
  "QUEUED",
  "READY",
  "EXECUTING",
  "VERIFYING",
  "BLOCKED",
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);
export type CapriTaskStatus = typeof CapriTaskStatus.Type;

export const CapriReasoningMode = Schema.Literals([
  "REFLEX",
  "SYNTHESIS",
  "CONVERGENCE",
  "COUNCIL",
]);
export type CapriReasoningMode = typeof CapriReasoningMode.Type;

export const CapriAutonomyLevel = Schema.Literals([
  "OBSERVER",
  "ASSISTANT",
  "ORCHESTRATOR",
  "AUTONOMOUS",
]);
export type CapriAutonomyLevel = typeof CapriAutonomyLevel.Type;

export const CapriVisualState = Schema.Literals([
  "dormant",
  "listening",
  "thinking",
  "synthesizing",
  "awaiting_input",
  "dispatching",
  "executing",
  "warning",
  "completed",
  "error",
]);
export type CapriVisualState = typeof CapriVisualState.Type;

export const CapriAnchor = Schema.Literals(["idle", "composer", "decision", "thread", "queue"]);
export type CapriAnchor = typeof CapriAnchor.Type;

export const CapriMemoryTier = Schema.Literals([
  "identity",
  "user",
  "project",
  "episodic",
  "procedural",
  "working",
]);
export type CapriMemoryTier = typeof CapriMemoryTier.Type;

export const CapriTaskPriority = Schema.Literals(["low", "normal", "high", "critical"]);
export type CapriTaskPriority = typeof CapriTaskPriority.Type;

export const CapriEngram = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
  cognitiveFunction: Schema.String,
  objectives: Schema.Array(Schema.String),
  expertise: Schema.Array(Schema.String),
  reasoningPerspective: Schema.String,
  evaluationCriteria: Schema.Array(Schema.String),
  activationConditions: Schema.Array(Schema.String),
  importance: Schema.Number,
  tokenCostHint: Schema.Number,
  enabled: Schema.Boolean,
  builtIn: Schema.Boolean,
});
export type CapriEngram = typeof CapriEngram.Type;

export const CapriEngramPerspective = Schema.Struct({
  engramId: Schema.String,
  engramName: Schema.String,
  stance: Schema.Literals(["support", "caution", "object", "refine"]),
  confidence: Schema.Number,
  insight: Schema.String,
  risk: Schema.NullOr(Schema.String),
});
export type CapriEngramPerspective = typeof CapriEngramPerspective.Type;

export const CapriSynthesisSummary = Schema.Struct({
  mode: CapriReasoningMode,
  complexityScore: Schema.Number,
  uncertaintyScore: Schema.Number,
  selectedEngrams: Schema.Array(Schema.String),
  perspectives: Schema.Array(CapriEngramPerspective),
  unifiedDecision: Schema.String,
  overridingObjection: Schema.NullOr(Schema.String),
  assumptions: Schema.Array(Schema.String),
  risks: Schema.Array(Schema.String),
  tradeOffs: Schema.Array(Schema.String),
  estimatedTokens: Schema.Number,
  actualTokens: Schema.Number,
  usedLlm: Schema.Boolean,
  synthesizedAt: Schema.String,
});
export type CapriSynthesisSummary = typeof CapriSynthesisSummary.Type;

export const CapriDecisionOption = Schema.Struct({
  id: Schema.String,
  label: Schema.String,
  description: Schema.String,
  tradeOff: Schema.NullOr(Schema.String),
  recommended: Schema.Boolean,
});
export type CapriDecisionOption = typeof CapriDecisionOption.Type;

export const CapriDecisionQuestion = Schema.Struct({
  id: Schema.String,
  taskId: Schema.NullOr(Schema.String),
  projectId: Schema.NullOr(ProjectId),
  source: Schema.Literals(["capri", "agent"]),
  threadId: Schema.NullOr(ThreadId),
  providerRequestId: Schema.NullOr(Schema.String),
  question: Schema.String,
  context: Schema.String,
  options: Schema.Array(CapriDecisionOption),
  status: Schema.Literals(["pending", "answered", "dismissed"]),
  answer: Schema.NullOr(Schema.String),
  createdAt: Schema.String,
  answeredAt: Schema.NullOr(Schema.String),
});
export type CapriDecisionQuestion = typeof CapriDecisionQuestion.Type;

export const CapriExecutionEvent = Schema.Struct({
  timestamp: Schema.String,
  event: Schema.String,
  detail: Schema.String,
});
export type CapriExecutionEvent = typeof CapriExecutionEvent.Type;

export const CapriVerificationResult = Schema.Struct({
  passed: Schema.Boolean,
  summary: Schema.String,
  checksRun: Schema.Array(Schema.String),
  verifiedAt: Schema.String,
});
export type CapriVerificationResult = typeof CapriVerificationResult.Type;

export const CapriAssignedAgent = Schema.Struct({
  provider: Schema.NullOr(Schema.String),
  instanceId: Schema.NullOr(Schema.String),
  model: Schema.NullOr(Schema.String),
  rationale: Schema.String,
});
export type CapriAssignedAgent = typeof CapriAssignedAgent.Type;

export const CapriTask = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  objective: Schema.String,
  originalRequest: Schema.String,
  projectId: Schema.NullOr(ProjectId),
  generatedPrompt: Schema.String,
  promptApproved: Schema.Boolean,
  priority: CapriTaskPriority,
  status: CapriTaskStatus,
  dependencies: Schema.Array(Schema.String),
  unresolvedQuestionIds: Schema.Array(Schema.String),
  userDecisions: Schema.Array(
    Schema.Struct({
      question: Schema.String,
      answer: Schema.String,
      decidedAt: Schema.String,
    }),
  ),
  assignedAgent: CapriAssignedAgent,
  relevantContext: Schema.Array(Schema.String),
  acceptanceCriteria: Schema.Array(Schema.String),
  tokenBudget: Schema.Number,
  tokensUsed: Schema.Number,
  synthesis: Schema.NullOr(CapriSynthesisSummary),
  linkedThreadId: Schema.NullOr(ThreadId),
  executionHistory: Schema.Array(CapriExecutionEvent),
  verification: Schema.NullOr(CapriVerificationResult),
  retryCount: Schema.Number,
  maxRetries: Schema.Number,
  createdAt: Schema.String,
  updatedAt: Schema.String,
});
export type CapriTask = typeof CapriTask.Type;

export const CapriMemoryEntry = Schema.Struct({
  id: Schema.String,
  tier: CapriMemoryTier,
  scopeId: Schema.NullOr(Schema.String),
  key: Schema.String,
  content: Schema.String,
  tags: Schema.Array(Schema.String),
  confidence: Schema.Number,
  source: Schema.Literals(["system", "user", "inferred", "episodic"]),
  createdAt: Schema.String,
  updatedAt: Schema.String,
});
export type CapriMemoryEntry = typeof CapriMemoryEntry.Type;

export const CapriBlackwallPolicy = Schema.Struct({
  autonomyLevel: CapriAutonomyLevel,
  globalPaused: Schema.Boolean,
  maxConcurrentTasks: Schema.Number,
  maxTokensPerTask: Schema.Number,
  maxDailyTokens: Schema.Number,
  maxLoopDepth: Schema.Number,
  requireApprovalForDestructive: Schema.Boolean,
  requireApprovalForExternal: Schema.Boolean,
  customRestrictions: Schema.Array(Schema.String),
});
export type CapriBlackwallPolicy = typeof CapriBlackwallPolicy.Type;

export const CapriAuditEntry = Schema.Struct({
  id: Schema.String,
  timestamp: Schema.String,
  action: Schema.String,
  actor: Schema.String,
  taskId: Schema.NullOr(Schema.String),
  outcome: Schema.Literals(["allowed", "blocked", "requires_approval"]),
  reason: Schema.String,
});
export type CapriAuditEntry = typeof CapriAuditEntry.Type;

export const CapriTelemetry = Schema.Struct({
  totalInvocations: Schema.Number,
  totalTokensUsed: Schema.Number,
  dailyTokensUsed: Schema.Number,
  tokensByMode: Schema.Struct({
    REFLEX: Schema.Number,
    SYNTHESIS: Schema.Number,
    CONVERGENCE: Schema.Number,
    COUNCIL: Schema.Number,
  }),
  tasksCreated: Schema.Number,
  tasksCompleted: Schema.Number,
  tasksFailed: Schema.Number,
  clarificationsAsked: Schema.Number,
  clarificationsAnswered: Schema.Number,
  verificationsPassed: Schema.Number,
  verificationsFailed: Schema.Number,
  activeExecutions: Schema.Number,
});
export type CapriTelemetry = typeof CapriTelemetry.Type;

export const CapriActivityItem = Schema.Struct({
  id: Schema.String,
  timestamp: Schema.String,
  kind: Schema.Literals([
    "command",
    "synthesis",
    "decision",
    "dispatch",
    "verification",
    "policy",
    "memory",
  ]),
  message: Schema.String,
  taskId: Schema.NullOr(Schema.String),
});
export type CapriActivityItem = typeof CapriActivityItem.Type;

export const CapriSnapshot = Schema.Struct({
  visualState: CapriVisualState,
  anchor: CapriAnchor,
  statusMessage: Schema.String,
  focusedProjectId: Schema.NullOr(ProjectId),
  tasks: Schema.Array(CapriTask),
  decisions: Schema.Array(CapriDecisionQuestion),
  memories: Schema.Array(CapriMemoryEntry),
  engrams: Schema.Array(CapriEngram),
  policy: CapriBlackwallPolicy,
  telemetry: CapriTelemetry,
  auditLog: Schema.Array(CapriAuditEntry),
  recentActivity: Schema.Array(CapriActivityItem),
  updatedAt: Schema.String,
});
export type CapriSnapshot = typeof CapriSnapshot.Type;

export const CapriCommandInput = Schema.Struct({
  input: Schema.String,
  projectId: Schema.optional(Schema.NullOr(ProjectId)),
  threadId: Schema.optional(Schema.NullOr(ThreadId)),
  forceMode: Schema.optional(CapriReasoningMode),
});
export type CapriCommandInput = typeof CapriCommandInput.Type;

export const CapriCommandResult = Schema.Struct({
  reply: Schema.String,
  commandKind: Schema.String,
  createdTaskIds: Schema.Array(Schema.String),
  pendingDecisionIds: Schema.Array(Schema.String),
  synthesis: Schema.NullOr(CapriSynthesisSummary),
  snapshot: CapriSnapshot,
});
export type CapriCommandResult = typeof CapriCommandResult.Type;

export const CapriAnswerDecisionInput = Schema.Struct({
  decisionId: Schema.String,
  answer: Schema.String,
  dismiss: Schema.optional(Schema.Boolean),
});
export type CapriAnswerDecisionInput = typeof CapriAnswerDecisionInput.Type;

export const CapriUpdateTaskInput = Schema.Struct({
  taskId: Schema.String,
  action: Schema.Literals([
    "update_prompt",
    "approve_prompt",
    "regenerate_prompt",
    "dispatch",
    "pause",
    "resume",
    "retry",
    "cancel",
    "set_priority",
  ]),
  generatedPrompt: Schema.optional(Schema.String),
  priority: Schema.optional(CapriTaskPriority),
});
export type CapriUpdateTaskInput = typeof CapriUpdateTaskInput.Type;

export const CapriUpsertMemoryInput = Schema.Struct({
  id: Schema.optional(Schema.String),
  tier: CapriMemoryTier,
  scopeId: Schema.optional(Schema.NullOr(Schema.String)),
  key: Schema.String,
  content: Schema.String,
  tags: Schema.optional(Schema.Array(Schema.String)),
  confidence: Schema.optional(Schema.Number),
});
export type CapriUpsertMemoryInput = typeof CapriUpsertMemoryInput.Type;

export const CapriDeleteMemoryInput = Schema.Struct({
  memoryId: Schema.String,
});
export type CapriDeleteMemoryInput = typeof CapriDeleteMemoryInput.Type;

export const CapriUpdateEngramInput = Schema.Struct({
  id: Schema.String,
  enabled: Schema.optional(Schema.Boolean),
  importance: Schema.optional(Schema.Number),
  reasoningPerspective: Schema.optional(Schema.String),
  name: Schema.optional(Schema.String),
  cognitiveFunction: Schema.optional(Schema.String),
});
export type CapriUpdateEngramInput = typeof CapriUpdateEngramInput.Type;

export const CapriUpdatePolicyInput = Schema.Struct({
  autonomyLevel: Schema.optional(CapriAutonomyLevel),
  globalPaused: Schema.optional(Schema.Boolean),
  maxConcurrentTasks: Schema.optional(Schema.Number),
  maxTokensPerTask: Schema.optional(Schema.Number),
  maxDailyTokens: Schema.optional(Schema.Number),
  maxLoopDepth: Schema.optional(Schema.Number),
  requireApprovalForDestructive: Schema.optional(Schema.Boolean),
  requireApprovalForExternal: Schema.optional(Schema.Boolean),
  customRestrictions: Schema.optional(Schema.Array(Schema.String)),
});
export type CapriUpdatePolicyInput = typeof CapriUpdatePolicyInput.Type;

export class CapriOperationError extends Schema.TaggedError<CapriOperationError>()(
  "CapriOperationError",
  {
    message: Schema.String,
  },
) {}
