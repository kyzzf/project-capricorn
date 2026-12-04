import { ProjectId, ProviderInstanceId, ThreadId } from "@t3tools/contracts";
import * as Effect from "effect/Effect";
import * as Layer from "effect/Layer";
import * as Option from "effect/Option";
import * as Stream from "effect/Stream";
import { describe, expect, it } from "@effect/vitest";

import * as EventSink from "../orchestration-v2/EventSink.ts";
import * as ThreadLaunchService from "../orchestration-v2/ThreadLaunchService.ts";
import * as Sqlite from "../persistence/Sqlite.ts";
import * as ProjectService from "../project/ProjectService.ts";
import * as ProviderInstanceRegistry from "../provider/ProviderInstanceRegistry.ts";
import * as CapriService from "./CapriService.ts";

describe("CapriService — End-to-End SQLite Integration", () => {
  it.effect(
    "runs the full vertical slice: command -> clarification -> MIKOSHI -> prompt -> BLACKWALL -> dispatch",
    () =>
      Effect.gen(function* () {
        const launchedThreads: Array<{ readonly title: string; readonly prompt: string }> = [];
        const testProjectId = ProjectId.make("project:capri-test");
        const testThreadId = ThreadId.make("thread:capri-dispatched-1");

        const mockEventSink = Layer.succeed(EventSink.EventSinkV2, {
          latestSequence: () => Effect.succeed(0),
          stream: () => Stream.empty,
        } as unknown as EventSink.EventSinkV2["Service"]);

        const mockThreadLaunch = Layer.succeed(ThreadLaunchService.ThreadLaunchService, {
          launch: (input) => {
            launchedThreads.push({
              title: input.title,
              prompt: input.initialMessage?.text ?? "",
            });
            return Effect.succeed({
              threadId: testThreadId,
              created: true,
            } as unknown as Effect.Success<
              ReturnType<ThreadLaunchService.ThreadLaunchService["Service"]["launch"]>
            >);
          },
        } as unknown as ThreadLaunchService.ThreadLaunchService["Service"]);

        const mockProjectService = Layer.succeed(ProjectService.ProjectService, {
          listShells: () =>
            Effect.succeed([
              {
                id: testProjectId,
                title: "Capricorn Test Workspace",
                workspaceRoot: "/tmp/capricorn-test",
              },
            ] as unknown as Effect.Success<
              ReturnType<ProjectService.ProjectService["Service"]["listShells"]>
            >),
          getById: () =>
            Effect.succeed(
              Option.some({
                id: testProjectId,
                title: "Capricorn Test Workspace",
                workspaceRoot: "/tmp/capricorn-test",
              } as unknown as Option.Option.Value<
                Effect.Success<ReturnType<ProjectService.ProjectService["Service"]["getById"]>>
              >),
            ),
        } as unknown as ProjectService.ProjectService["Service"]);

        const mockProviderRegistry = Layer.succeed(
          ProviderInstanceRegistry.ProviderInstanceRegistry,
          {
            listInstances: Effect.succeed([
              {
                snapshot: {
                  getSnapshot: Effect.succeed({
                    instanceId: ProviderInstanceId.make("inst-codex"),
                    driver: "codex",
                    displayName: "Codex",
                    enabled: true,
                    installed: true,
                    models: [{ slug: "gpt-5.4", name: "GPT-5.4" }],
                  }),
                },
              },
            ] as unknown as Effect.Success<
              ProviderInstanceRegistry.ProviderInstanceRegistry["Service"]["listInstances"]
            >),
          } as unknown as ProviderInstanceRegistry.ProviderInstanceRegistry["Service"],
        );

        const testLayer = CapriService.layer.pipe(
          Layer.provide(
            Layer.mergeAll(
              Sqlite.layerMemory,
              mockEventSink,
              mockThreadLaunch,
              mockProjectService,
              mockProviderRegistry,
            ),
          ),
        );

        const program = Effect.gen(function* () {
          const capri = yield* CapriService.CapriService;

          // 1. Initial boot seeds 3 identity memories and 11 Engrams
          const initial = yield* capri.getSnapshot();
          expect(initial.engrams).toHaveLength(11);
          expect(initial.memories.filter((m) => m.tier === "identity")).toHaveLength(3);
          expect(initial.policy.autonomyLevel).toBe("ASSISTANT");

          // 2. Natural-language objective creates task + surfaces clarification question
          const cmdRes = yield* capri.submitCommand({
            input: "CAPRI, build a modular authentication system for this project.",
            projectId: testProjectId,
          });
          expect(cmdRes.createdTaskIds).toHaveLength(1);
          expect(cmdRes.pendingDecisionIds).toHaveLength(1);
          expect(cmdRes.snapshot.visualState).toBe("awaiting_input");
          const taskId = cmdRes.createdTaskIds[0]!;
          const decisionId = cmdRes.pendingDecisionIds[0]!;

          // 3. Answering the clarification records MIKOSHI memory and regenerates prompt
          const afterDecision = yield* capri.answerDecision({
            decisionId,
            answer: "HTTP-only Session Cookies (Recommended)",
          });
          const updatedTask = afterDecision.tasks.find((t) => t.id === taskId)!;
          expect(updatedTask.status).toBe("PLANNING");
          expect(updatedTask.generatedPrompt).toContain("HTTP-only Session Cookies");
          expect(
            afterDecision.memories.some((m) => m.content.includes("HTTP-only Session Cookies")),
          ).toBe(true);

          // 4. Explicit dispatch launches a real T3 Code agent thread via ThreadLaunchService
          const afterDispatch = yield* capri.updateTask({
            taskId,
            action: "dispatch",
          });
          const dispatchedTask = afterDispatch.tasks.find((t) => t.id === taskId)!;
          expect(dispatchedTask.status).toBe("EXECUTING");
          expect(dispatchedTask.linkedThreadId).toBe(testThreadId);
          expect(launchedThreads).toHaveLength(1);
          expect(launchedThreads[0]?.title).toContain("[CAPRI]");

          // 5. BLACKWALL pause halts orchestration and logs audit entry
          const pauseRes = yield* capri.submitCommand({ input: "/capri pause" });
          expect(pauseRes.snapshot.policy.globalPaused).toBe(true);
          expect(pauseRes.snapshot.visualState).toBe("warning");
          expect(pauseRes.snapshot.auditLog.some((a) => a.action === "blackwall.pause")).toBe(true);
        }).pipe(Effect.provide(testLayer));

        return yield* program;
      }),
  );
});
