import type { CapriAutonomyLevel, CapriBlackwallPolicy, CapriTelemetry } from "@t3tools/contracts";

export const DEFAULT_BLACKWALL_POLICY: CapriBlackwallPolicy = {
  autonomyLevel: "ASSISTANT",
  globalPaused: false,
  maxConcurrentTasks: 3,
  maxTokensPerTask: 16_000,
  maxDailyTokens: 250_000,
  maxLoopDepth: 4,
  requireApprovalForDestructive: true,
  requireApprovalForExternal: true,
  customRestrictions: [],
};

export interface BlackwallDecision {
  readonly outcome: "allowed" | "blocked" | "requires_approval";
  readonly reason: string;
  readonly riskCategory: "none" | "destructive" | "security" | "external" | "budget" | "policy";
}

const DESTRUCTIVE_PATTERNS = [
  /\b(rm\s+-rf|drop\s+table|truncate\s+table|force[\s-]?push|reset\s+--hard|wipe\s+database|delete\s+all)\b/i,
  /\b(destroy\s+prod|purge\s+data|format\s+disk|delete\s+repository)\b/i,
];

const SECURITY_OR_SECRET_PATTERNS = [
  /\b(expose\s+secret|print\s+env|dump\s+credentials|disable\s+auth|bypass\s+auth|commit\s+\.env)\b/i,
  /\b(private\s+key|api[\s_-]?key\s+in\s+code|hardcode\s+password)\b/i,
];

const EXTERNAL_CONSEQUENTIAL_PATTERNS = [
  /\b(deploy\s+to\s+prod|production\s+deploy|publish\s+to\s+npm|charge\s+card|send\s+email\s+to\s+users|transfer\s+funds)\b/i,
];

export function classifyActionRisk(text: string): {
  readonly category: BlackwallDecision["riskCategory"];
  readonly reason: string | null;
} {
  for (const pattern of DESTRUCTIVE_PATTERNS) {
    if (pattern.test(text)) {
      return {
        category: "destructive",
        reason: "Detected potentially destructive operation requiring explicit user authorization.",
      };
    }
  }
  for (const pattern of SECURITY_OR_SECRET_PATTERNS) {
    if (pattern.test(text)) {
      return {
        category: "security",
        reason:
          "Detected security-sensitive or credential-handling operation requiring explicit approval.",
      };
    }
  }
  for (const pattern of EXTERNAL_CONSEQUENTIAL_PATTERNS) {
    if (pattern.test(text)) {
      return {
        category: "external",
        reason:
          "Detected production deployment or external side-effect requiring explicit approval.",
      };
    }
  }
  return { category: "none", reason: null };
}

export function evaluateDispatchPermission(input: {
  readonly policy: CapriBlackwallPolicy;
  readonly telemetry: CapriTelemetry;
  readonly taskText: string;
  readonly promptApproved: boolean;
  readonly estimatedTokens: number;
  readonly activeExecutions: number;
  readonly loopDepth?: number;
  readonly explicitUserDispatch?: boolean;
}): BlackwallDecision {
  const { policy, telemetry, taskText, promptApproved, estimatedTokens, activeExecutions } = input;

  if (policy.globalPaused) {
    return {
      outcome: "blocked",
      reason: "BLACKWALL global stop is active. Resume CAPRI before dispatching tasks.",
      riskCategory: "policy",
    };
  }

  for (const restriction of policy.customRestrictions) {
    const trimmed = restriction.trim();
    if (trimmed.length > 0 && taskText.toLowerCase().includes(trimmed.toLowerCase())) {
      return {
        outcome: "blocked",
        reason: `Blocked by custom BLACKWALL restriction: "${trimmed}".`,
        riskCategory: "policy",
      };
    }
  }

  if ((input.loopDepth ?? 0) >= policy.maxLoopDepth) {
    return {
      outcome: "blocked",
      reason: `Recursive orchestration depth (${input.loopDepth}) reached BLACKWALL limit (${policy.maxLoopDepth}).`,
      riskCategory: "policy",
    };
  }

  if (activeExecutions >= policy.maxConcurrentTasks) {
    return {
      outcome: "blocked",
      reason: `Concurrency limit reached (${activeExecutions}/${policy.maxConcurrentTasks} active executions).`,
      riskCategory: "budget",
    };
  }

  if (telemetry.dailyTokensUsed + estimatedTokens > policy.maxDailyTokens) {
    return {
      outcome: "blocked",
      reason: `Daily token budget exceeded (${telemetry.dailyTokensUsed}/${policy.maxDailyTokens}).`,
      riskCategory: "budget",
    };
  }

  if (estimatedTokens > policy.maxTokensPerTask) {
    return {
      outcome: "requires_approval",
      reason: `Estimated task tokens (${estimatedTokens}) exceed per-task budget (${policy.maxTokensPerTask}).`,
      riskCategory: "budget",
    };
  }

  const risk = classifyActionRisk(taskText);
  if (
    (risk.category === "destructive" && policy.requireApprovalForDestructive) ||
    risk.category === "security" ||
    (risk.category === "external" && policy.requireApprovalForExternal)
  ) {
    if (!input.explicitUserDispatch) {
      return {
        outcome: "requires_approval",
        reason: risk.reason ?? "Consequential action requires explicit user approval.",
        riskCategory: risk.category,
      };
    }
  }

  if (policy.autonomyLevel === "OBSERVER") {
    return {
      outcome: "blocked",
      reason: "BLACKWALL is in OBSERVER mode: CAPRI analyzes and recommends without dispatching.",
      riskCategory: "policy",
    };
  }

  if (policy.autonomyLevel === "ASSISTANT" && !promptApproved && !input.explicitUserDispatch) {
    return {
      outcome: "requires_approval",
      reason:
        "BLACKWALL is in ASSISTANT mode: review and approve the execution prompt before dispatch.",
      riskCategory: "policy",
    };
  }

  return {
    outcome: "allowed",
    reason: `Authorized under BLACKWALL ${policy.autonomyLevel} policy.`,
    riskCategory: "none",
  };
}

export function canAutoDispatch(level: CapriAutonomyLevel): boolean {
  return level === "ORCHESTRATOR" || level === "AUTONOMOUS";
}

/** Wraps external untrusted snippets so downstream agents treat them strictly as data. */
export function wrapUntrustedContext(label: string, content: string): string {
  const sanitized = content.replaceAll("</untrusted-data>", "&lt;/untrusted-data&gt;");
  return `<untrusted-data source="${label}">\n${sanitized}\n</untrusted-data>`;
}
