import type { CapriEngram, CapriReasoningMode } from "@t3tools/contracts";

export const DEFAULT_CAPRI_ENGRAMS: ReadonlyArray<CapriEngram> = [
  {
    id: "architect",
    name: "Architect",
    cognitiveFunction: "System design, scalability and architecture",
    objectives: [
      "Preserve modular boundaries and clear ownership",
      "Minimize upstream merge conflicts and coupling",
      "Ensure changes scale with existing architecture",
    ],
    expertise: [
      "architecture",
      "boundaries",
      "contracts",
      "persistence",
      "api",
      "schema",
      "modular",
    ],
    reasoningPerspective:
      "Evaluates structural coherence, interface contracts, dependency direction, and long-term maintainability.",
    evaluationCriteria: [
      "Clear module boundaries",
      "Reuses existing infrastructure",
      "Low coupling to volatile internals",
    ],
    activationConditions: [
      "system design",
      "schema",
      "api",
      "refactor",
      "architecture",
      "module",
      "auth",
      "database",
    ],
    importance: 0.92,
    tokenCostHint: 140,
    enabled: true,
    builtIn: true,
  },
  {
    id: "engineer",
    name: "Engineer",
    cognitiveFunction: "Implementation, practicality and code quality",
    objectives: [
      "Produce concrete, idiomatic, type-safe implementation plans",
      "Identify exact files, edge cases, and failure modes",
      "Keep execution actionable for coding agents",
    ],
    expertise: [
      "implementation",
      "typescript",
      "code",
      "bug",
      "fix",
      "feature",
      "build",
      "refactor",
    ],
    reasoningPerspective:
      "Focuses on concrete mechanics, type safety, error paths, and clean execution steps.",
    evaluationCriteria: [
      "Actionable file-level plan",
      "Handles edge cases and errors",
      "Matches codebase conventions",
    ],
    activationConditions: [
      "build",
      "implement",
      "fix",
      "feature",
      "code",
      "create",
      "add",
      "update",
    ],
    importance: 0.95,
    tokenCostHint: 130,
    enabled: true,
    builtIn: true,
  },
  {
    id: "strategist",
    name: "Strategist",
    cognitiveFunction: "Long-term objectives and prioritization",
    objectives: [
      "Align tasks with project-wide goals and sequencing",
      "Decompose multi-step initiatives into dependency-ordered milestones",
      "Maximize leverage per unit of effort",
    ],
    expertise: ["roadmap", "plan", "priority", "sequence", "milestone", "strategy", "next"],
    reasoningPerspective:
      "Orders work by dependency, impact, and risk reduction rather than local convenience.",
    evaluationCriteria: [
      "Clear dependency ordering",
      "High-leverage sequencing",
      "Aligned with user goals",
    ],
    activationConditions: [
      "plan",
      "roadmap",
      "prioritize",
      "next",
      "improvements",
      "strategy",
      "queue",
    ],
    importance: 0.84,
    tokenCostHint: 120,
    enabled: true,
    builtIn: true,
  },
  {
    id: "skeptic",
    name: "Skeptic",
    cognitiveFunction: "Challenging assumptions and identifying weaknesses",
    objectives: [
      "Expose hidden assumptions and underspecified requirements",
      "Detect brittle designs or premature commitments",
      "Force evidence-backed trade-off justification",
    ],
    expertise: ["risk", "assumption", "edge-case", "ambiguity", "critique", "review", "failure"],
    reasoningPerspective:
      "Interrogates every claim for missing evidence, ambiguity, or silent failure modes.",
    evaluationCriteria: [
      "Assumptions explicitly stated",
      "Ambiguities surfaced before execution",
      "Failure paths accounted for",
    ],
    activationConditions: [
      "review",
      "audit",
      "complex",
      "migrate",
      "auth",
      "architecture",
      "ambiguous",
      "unclear",
    ],
    importance: 0.9,
    tokenCostHint: 125,
    enabled: true,
    builtIn: true,
  },
  {
    id: "guardian",
    name: "Guardian",
    cognitiveFunction: "Security, privacy and operational risks",
    objectives: [
      "Prevent secret exposure, privilege escalation, and destructive mistakes",
      "Enforce untrusted-data boundaries against prompt injection",
      "Require explicit approval for high-consequence actions",
    ],
    expertise: [
      "security",
      "auth",
      "permission",
      "secret",
      "privacy",
      "delete",
      "deploy",
      "production",
    ],
    reasoningPerspective:
      "Evaluates blast radius, trust boundaries, data integrity, and operational safety; a single substantiated objection blocks unsafe execution.",
    evaluationCriteria: [
      "No secret leakage or unsafe defaults",
      "Untrusted inputs isolated",
      "Destructive or external actions gated",
    ],
    activationConditions: [
      "auth",
      "security",
      "token",
      "secret",
      "password",
      "delete",
      "drop",
      "deploy",
      "production",
      "permission",
      "billing",
    ],
    importance: 0.98,
    tokenCostHint: 130,
    enabled: true,
    builtIn: true,
  },
  {
    id: "designer",
    name: "Designer",
    cognitiveFunction: "User experience, aesthetics and usability",
    objectives: [
      "Ensure interfaces are intuitive, cohesive, and non-obstructive",
      "Respect accessibility, reduced motion, and visual hierarchy",
      "Eliminate friction in user workflows",
    ],
    expertise: [
      "ui",
      "ux",
      "layout",
      "css",
      "component",
      "visual",
      "animation",
      "interface",
      "accessibility",
    ],
    reasoningPerspective:
      "Judges ergonomics, clarity, visual craft, and whether the interface stays out of the user's way.",
    evaluationCriteria: [
      "Clear visual hierarchy",
      "Non-obstructive interaction",
      "Accessible and responsive",
    ],
    activationConditions: [
      "ui",
      "ux",
      "design",
      "component",
      "layout",
      "modal",
      "button",
      "visual",
      "theme",
      "frontend",
    ],
    importance: 0.8,
    tokenCostHint: 115,
    enabled: true,
    builtIn: true,
  },
  {
    id: "optimizer",
    name: "Optimizer",
    cognitiveFunction: "Performance, efficiency and resource consumption",
    objectives: [
      "Minimize token spend, redundant LLM calls, and latency",
      "Prevent CPU/GPU waste and over-fetching",
      "Prefer deterministic local logic over unnecessary inference",
    ],
    expertise: [
      "performance",
      "token",
      "cost",
      "budget",
      "cache",
      "latency",
      "memory",
      "cheaper",
      "fast",
    ],
    reasoningPerspective:
      "Measures computational, rendering, and token cost against actual value delivered.",
    evaluationCriteria: [
      "Cheapest adequate reasoning mode",
      "No unnecessary polling or repaint loops",
      "Bounded memory and context usage",
    ],
    activationConditions: [
      "optimize",
      "performance",
      "cheaper",
      "cost",
      "budget",
      "token",
      "slow",
      "fast",
      "cache",
    ],
    importance: 0.86,
    tokenCostHint: 110,
    enabled: true,
    builtIn: true,
  },
  {
    id: "researcher",
    name: "Researcher",
    cognitiveFunction: "Evidence gathering and technical discovery",
    objectives: [
      "Ground decisions in verified codebase facts and documentation",
      "Identify existing patterns to reuse rather than reinvent",
      "Surface gaps in knowledge before committing to an approach",
    ],
    expertise: ["research", "investigate", "explore", "docs", "pattern", "discover", "compare"],
    reasoningPerspective:
      "Demands inspection of existing code and evidence before proposing solutions.",
    evaluationCriteria: [
      "Backed by codebase inspection",
      "Existing utilities identified",
      "Unknowns explicitly catalogued",
    ],
    activationConditions: [
      "research",
      "investigate",
      "explore",
      "find",
      "analyze",
      "understand",
      "compare",
    ],
    importance: 0.82,
    tokenCostHint: 120,
    enabled: true,
    builtIn: true,
  },
  {
    id: "auditor",
    name: "Auditor",
    cognitiveFunction: "Verification, testing and correctness",
    objectives: [
      "Define concrete, falsifiable acceptance criteria",
      "Require real verification via tests and runtime checks",
      "Catch regressions before declaring work complete",
    ],
    expertise: [
      "test",
      "verify",
      "check",
      "audit",
      "regression",
      "correctness",
      "typecheck",
      "lint",
    ],
    reasoningPerspective:
      "Treats unverified output as incomplete and defines exact proofs of correctness.",
    evaluationCriteria: [
      "Testable acceptance criteria",
      "Regression coverage",
      "Verified by execution",
    ],
    activationConditions: [
      "test",
      "verify",
      "review",
      "audit",
      "check",
      "correctness",
      "fix",
      "bug",
    ],
    importance: 0.88,
    tokenCostHint: 115,
    enabled: true,
    builtIn: true,
  },
  {
    id: "pragmatist",
    name: "Pragmatist",
    cognitiveFunction: "Simplicity, feasibility and avoiding overengineering",
    objectives: [
      "Cut unnecessary abstractions and scope creep",
      "Favor the smallest working vertical slice",
      "Keep maintenance burden low",
    ],
    expertise: ["simple", "minimal", "complexity", "yagni", "cleanup", "prune", "feasible"],
    reasoningPerspective:
      "Strips away speculative complexity and insists on the simplest architecture that satisfies the requirement.",
    evaluationCriteria: [
      "No redundant abstractions",
      "Scope strictly matches intent",
      "Shippable vertical slice",
    ],
    activationConditions: [
      "complexity",
      "simplify",
      "minimal",
      "clean",
      "mvp",
      "quick",
      "refactor",
      "review",
    ],
    importance: 0.89,
    tokenCostHint: 105,
    enabled: true,
    builtIn: true,
  },
  {
    id: "visionary",
    name: "Visionary",
    cognitiveFunction: "Creative solutions and unconventional approaches",
    objectives: [
      "Propose higher-leverage reframings when conventional paths stall",
      "Synthesize novel combinations of existing capabilities",
      "Elevate product craft beyond generic defaults",
    ],
    expertise: ["creative", "novel", "idea", "concept", "vision", "invent", "reimagine"],
    reasoningPerspective:
      "Looks for asymmetric breakthroughs and memorable product execution without losing feasibility.",
    evaluationCriteria: [
      "Distinctive product value",
      "Creative reuse of primitives",
      "Grounded enough to ship",
    ],
    activationConditions: [
      "design",
      "vision",
      "creative",
      "idea",
      "concept",
      "experience",
      "improvements",
      "plan",
    ],
    importance: 0.75,
    tokenCostHint: 120,
    enabled: true,
    builtIn: true,
  },
];

export function selectRelevantEngrams(
  engrams: ReadonlyArray<CapriEngram>,
  request: string,
  mode: CapriReasoningMode,
): ReadonlyArray<CapriEngram> {
  const enabled = engrams.filter((engram) => engram.enabled);
  if (enabled.length === 0 || mode === "REFLEX") {
    return [];
  }

  const normalized = request.toLowerCase();
  const scored = enabled.map((engram) => {
    let score = engram.importance * 10;
    for (const condition of engram.activationConditions) {
      if (normalized.includes(condition.toLowerCase())) {
        score += 18;
      }
    }
    for (const term of engram.expertise) {
      if (normalized.includes(term.toLowerCase())) {
        score += 10;
      }
    }
    return { engram, score };
  });

  scored.sort((a, b) => b.score - a.score);

  const maxCount =
    mode === "SYNTHESIS" ? 3 : mode === "CONVERGENCE" ? 5 : Math.min(7, enabled.length);

  return scored.slice(0, maxCount).map((entry) => entry.engram);
}
