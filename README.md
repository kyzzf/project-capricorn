# Project Capricorn (CAPRI)

```text
         .  ·  .
      . :░▒░:  ·
    · ░▒▓██▓▒░ .
     ▒▓█▓▒▓█▓▒
    · ░▒▓██▓░  ·
      :░▒▒░:
        · .
```

**An autonomous, persistent cognitive orchestration construct.**

> **Attribution & Unofficial Fork Notice:** Project Capricorn (CAPRI) is an independent, unofficial project derived from the MIT-licensed source code of [T3 Code](https://github.com/pingdotgg/t3code). It is not affiliated with, endorsed by, or maintained by T3 Tools, Inc. See [TRADEMARK.md](./TRADEMARK.md) and [LICENSE](./LICENSE).

---

## Vision

Project Capricorn (**CAPRI**) is a persistent cognitive orchestration layer integrated directly into the development environment (its **Relic**). Rather than acting as another stateless chat sidebar, CAPRI maintains a continuous identity, decomposes natural-language objectives into dependency-aware tasks, surfaces ambiguities through a centralized Decision Queue, constructs structured execution prompts, and dispatches work to underlying coding agents (Codex, Claude Code, Cursor, OpenCode, Antigravity, and others).

**CAPRICORN is the intelligence. The host environment is the Relic. Engrams are its perspectives. Coding agents are its execution units.**

---

## Architecture

CAPRI is organized into six modular subsystems isolated inside the monorepo to minimize upstream merge friction:

```text
CAPRICORN
├── RELIC          (apps/server/src/capri/CapriService.ts)
│   └── Host integration, WebSocket RPC + live streams, event-driven agent monitoring
├── SOULKILLER     (apps/server/src/capri/soulkiller.ts, engrams.ts)
│   └── 11 cognitive Engrams, complexity/uncertainty scoring, adaptive synthesis, prompt builder
├── MIKOSHI        (apps/server/src/capri/mikoshi.ts)
│   └── 6-tier persistent SQLite memory, selective retrieval, episodic learning, JSON export
├── ORCHESTRATOR   (apps/server/src/capri/CapriService.ts, commands.ts)
│   └── 12-state dependency-aware task queue, centralized Decision Queue, crash recovery, agent dispatch
├── BLACKWALL      (apps/server/src/capri/blackwall.ts)
│   └── 4 autonomy levels, destructive/security guardrails, token & concurrency budgets, audit log
└── MANIFESTATION  (apps/web/src/capri/)
    └── Floating animated ASCII construct, 10 behavioral states, context-aware anchoring, Relic Console UI
```

All shared wire schemas and RPC contracts live in [`packages/contracts/src/capri.ts`](./packages/contracts/src/capri.ts), and persistent state is stored in SQLite via [`apps/server/src/persistence/Migrations/128_CapricornState.ts`](./apps/server/src/persistence/Migrations/128_CapricornState.ts).

---

## Core Capabilities

### 1. The Engram Architecture (11 Cognitive Perspectives)

Instead of spinning up eleven separate LLM instances on every prompt, CAPRI models specialized reasoning perspectives as structured **Engrams**:

| Engram         | Cognitive Function                                         |
| -------------- | ---------------------------------------------------------- |
| **Architect**  | System design, modularity, and structural boundaries       |
| **Engineer**   | Concrete implementation, type safety, and edge cases       |
| **Strategist** | Prioritization, sequencing, and dependency ordering        |
| **Skeptic**    | Challenging assumptions and surfacing underspecified scope |
| **Guardian**   | Security, privacy, secret safety, and blast-radius control |
| **Designer**   | User experience, visual hierarchy, and ergonomics          |
| **Optimizer**  | Token efficiency, rendering cost, and runtime performance  |
| **Researcher** | Codebase grounding and technical discovery                 |
| **Auditor**    | Falsifiable acceptance criteria, testing, and verification |
| **Pragmatist** | Simplicity, YAGNI, and minimal vertical slices             |
| **Visionary**  | Creative reframings and high-leverage product craft        |

### 2. SOULKILLER: Token-Efficient Adaptive Synthesis

SOULKILLER scores task complexity and uncertainty deterministically and selects the cheapest reasoning mode capable of handling the request:

- **REFLEX:** Direct interpretation for simple, localized tasks (zero Engram overhead).
- **SYNTHESIS:** Selects 2 to 4 relevant Engrams and consolidates their perspectives in one pass.
- **CONVERGENCE:** Multi-perspective evaluation with targeted critique where meaningful uncertainty exists.
- **COUNCIL:** Deep evaluation for high-risk, ambiguous, or multi-system architectural tasks.

Synthesis is evidence-weighted rather than majority-vote: a single well-supported objection (for example from Guardian or Skeptic) overrides weaker consensus and holds execution for user authorization.

### 3. Persistent Task Queue & Centralized Decision Queue

Every objective enters a durable SQLite-backed task lifecycle (`INBOX`, `ANALYZING`, `AWAITING_INPUT`, `PLANNING`, `QUEUED`, `READY`, `EXECUTING`, `VERIFYING`, `BLOCKED`, `COMPLETED`, `FAILED`, `CANCELLED`).

- Missing architectural decisions move only that task to `AWAITING_INPUT` and surface concise options with trade-offs and a recommended default in the centralized **Decision Queue**, while unrelated tasks keep progressing.
- Answering a decision persists the preference in **MIKOSHI**, regenerates the execution prompt, and resumes the task automatically.
- Tasks dispatch to real coding agent threads via `ThreadLaunchService` and are monitored reactively via `EventSink` with zero LLM polling.

### 4. MIKOSHI: Six-Tier Persistent Memory

MIKOSHI stores structured memories in SQLite across six tiers: `identity`, `user`, `project`, `episodic`, `procedural`, and `working`. Retrieval is selective and token-bounded so full conversation history is never dumped into context. All memories can be inspected, added, deleted, and exported as JSON from the Relic Console.

### 5. BLACKWALL: Autonomy & Safety Boundaries

BLACKWALL enforces four configurable autonomy levels:

- **OBSERVER:** Analyzes and recommends without dispatching.
- **ASSISTANT:** Synthesizes plans and prompts, requiring approval before dispatch (default).
- **ORCHESTRATOR:** Dispatches authorized unblocked tasks and asks when clarification is needed.
- **AUTONOMOUS:** Manages approved objectives, dependencies, and verification within configured budgets.

Destructive operations, credential exposure, external side-effects, token budgets, concurrency caps, and recursive loop limits are enforced across all levels, backed by a global stop/resume toggle and a persistent audit log. External content is wrapped inside `<untrusted-data>` boundaries.

### 6. MANIFESTATION: The Living Construct

CAPRI inhabits the interface as a lightweight, floating animated ASCII/Unicode construct with 10 deterministic behavioral states (`dormant`, `listening`, `thinking`, `synthesizing`, `awaiting_input`, `dispatching`, `executing`, `warning`, `completed`, `error`). It shifts smoothly between screen anchors based on operational state and automatically pauses rendering when the tab is hidden or `prefers-reduced-motion` is enabled.

Press **`Cmd+Shift+K`** (macOS) or **`Ctrl+Shift+K`** (Windows/Linux), or click the floating construct, to open the 6-tab **Relic Console** (`Construct`, `Queue`, `Decisions`, `Mikoshi`, `Engrams`, `Blackwall`).

---

## Commands & Directives

CAPRI supports both slash commands and natural-language directives:

```text
/capri
/capri task <objective>
/capri queue
/capri status
/capri focus
/capri plan <objective>
/capri review <scope>
/capri ask <question>
/capri memory
/capri engrams
/capri pause
/capri resume
/capri budget
```

Natural-language examples:

- _"Build a modular authentication system for this project."_
- _"Give this task to Codex and have Claude review the implementation."_
- _"What decisions are currently blocking progress?"_
- _"Continue everything that doesn't require my approval."_
- _"Find a cheaper way of completing these tasks."_

---

## Getting Started

### Prerequisites

- Node.js 24+ (26 recommended)
- pnpm (`pnpm@12+`)

### Install & Run

```bash
pnpm install
pnpm dev
```

Open the local URL printed by Vite (default `http://localhost:5733/`), pair using the one-time pairing URL printed in the server log, then click the floating **CAPRI** construct or press **`Cmd+Shift+K`**.

### Run CAPRI Tests

```bash
./node_modules/.bin/vp test run \
  apps/server/src/capri/capri.test.ts \
  apps/server/src/capri/CapriService.integration.test.ts \
  apps/web/src/capri/CapriAsciiEngine.test.ts
```

---

## License

Source code is licensed under the [MIT License](./LICENSE).
