export type ParsedCapriCommand =
  | { readonly kind: "status" }
  | { readonly kind: "queue" }
  | { readonly kind: "focus"; readonly target: string }
  | { readonly kind: "plan"; readonly objective: string }
  | { readonly kind: "review"; readonly scope: string }
  | { readonly kind: "ask"; readonly question: string }
  | { readonly kind: "memory"; readonly query: string }
  | { readonly kind: "engrams" }
  | { readonly kind: "pause" }
  | { readonly kind: "resume" }
  | { readonly kind: "budget"; readonly arg: string }
  | { readonly kind: "decisions" }
  | { readonly kind: "continue_ready" }
  | { readonly kind: "optimize_cost" }
  | { readonly kind: "task"; readonly objective: string; readonly askBeforeArchitecture: boolean };

export function parseCapriCommand(rawInput: string): ParsedCapriCommand {
  const trimmed = rawInput.trim();
  const withoutPrefix = trimmed
    .replace(/^\/capri\b/i, "")
    .replace(/^capri[:,]?\s+/i, "")
    .trim();

  if (trimmed.toLowerCase() === "/capri" || withoutPrefix.length === 0) {
    return { kind: "status" };
  }

  // Explicit slash subcommands: /capri <subcommand> [args]
  if (/^\/capri\b/i.test(trimmed)) {
    const [sub = "", ...rest] = withoutPrefix.split(/\s+/);
    const arg = rest.join(" ").trim();
    switch (sub.toLowerCase()) {
      case "status":
        return { kind: "status" };
      case "queue":
        return { kind: "queue" };
      case "focus":
        return { kind: "focus", target: arg };
      case "plan":
        return { kind: "plan", objective: arg || "Plan the next improvements for this project" };
      case "review":
        return { kind: "review", scope: arg || "active projects" };
      case "ask":
        return { kind: "ask", question: arg };
      case "memory":
        return { kind: "memory", query: arg };
      case "engrams":
        return { kind: "engrams" };
      case "pause":
        return { kind: "pause" };
      case "resume":
        return { kind: "resume" };
      case "budget":
        return { kind: "budget", arg };
      case "task":
        return {
          kind: "task",
          objective: arg || "Untitled task",
          askBeforeArchitecture: /ask\s+me\s+before\s+deciding/i.test(arg),
        };
      default:
        return {
          kind: "task",
          objective: withoutPrefix,
          askBeforeArchitecture: /ask\s+me\s+before\s+deciding/i.test(withoutPrefix),
        };
    }
  }

  // Natural-language intent routing
  const lower = withoutPrefix.toLowerCase();
  if (
    /\b(what\s+decisions|blocking\s+progress|pending\s+questions|decision\s+queue)\b/.test(lower)
  ) {
    return { kind: "decisions" };
  }
  if (
    /\b(continue\s+everything|dispatch\s+ready|run\s+everything\s+that\s+doesn'?t\s+require)\b/.test(
      lower,
    )
  ) {
    return { kind: "continue_ready" };
  }
  if (/\b(cheaper\s+way|reduce\s+cost|lower\s+token|optimize\s+budget)\b/.test(lower)) {
    return { kind: "optimize_cost" };
  }
  if (/^(pause|stop|halt)\b/.test(lower)) {
    return { kind: "pause" };
  }
  if (/^(resume|unpause)\b/.test(lower)) {
    return { kind: "resume" };
  }
  if (/^(plan\s+the\s+next|plan\s+improvements|plan\b)/.test(lower)) {
    return { kind: "plan", objective: withoutPrefix };
  }
  if (/^(review\s+all|review\s+active|review\b)/.test(lower)) {
    return { kind: "review", scope: withoutPrefix };
  }
  if (/^(show\s+queue|list\s+tasks|task\s+queue)\b/.test(lower)) {
    return { kind: "queue" };
  }
  if (/^(show\s+memory|what\s+do\s+you\s+remember|mikoshi)\b/.test(lower)) {
    return { kind: "memory", query: withoutPrefix };
  }

  return {
    kind: "task",
    objective: withoutPrefix,
    askBeforeArchitecture: /ask\s+me\s+before\s+deciding/i.test(withoutPrefix),
  };
}

export interface RequestedAgentRouting {
  readonly primaryProviderHint: string | null;
  readonly reviewerProviderHint: string | null;
}

export function extractAgentRoutingHints(text: string): RequestedAgentRouting {
  const lower = text.toLowerCase();
  const providerRegex = /\b(codex|claude|cursor|opencode|antigravity|gemini|grok|kiro)\b/gi;
  const matches = [...lower.matchAll(providerRegex)].map((m) => m[1]!.toLowerCase());

  let primaryProviderHint: string | null = null;
  let reviewerProviderHint: string | null = null;

  const reviewMatch =
    /\b(?:have|let|ask)\s+(codex|claude|cursor|opencode|antigravity|gemini|grok|kiro)\s+review\b/i.exec(
      text,
    );
  if (reviewMatch) {
    reviewerProviderHint = reviewMatch[1]!.toLowerCase();
  }

  for (const match of matches) {
    if (match !== reviewerProviderHint && primaryProviderHint === null) {
      primaryProviderHint = match;
    }
  }

  return { primaryProviderHint, reviewerProviderHint };
}
