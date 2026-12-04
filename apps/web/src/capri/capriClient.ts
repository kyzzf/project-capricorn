import { WS_METHODS } from "@t3tools/contracts";
import {
  createEnvironmentRpcCommand,
  createEnvironmentRpcSubscriptionAtomFamily,
} from "@t3tools/client-runtime/state/runtime";

import { connectionAtomRuntime } from "../connection/runtime";

export const capriSnapshotSubscription = createEnvironmentRpcSubscriptionAtomFamily(
  connectionAtomRuntime,
  {
    label: "environment-data:capri:snapshot",
    tag: WS_METHODS.capriSubscribe,
    idleTtlMs: 30_000,
  },
);

export const capriSubmitCommand = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:submit-command",
  tag: WS_METHODS.capriSubmitCommand,
});

export const capriAnswerDecision = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:answer-decision",
  tag: WS_METHODS.capriAnswerDecision,
});

export const capriUpdateTask = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:update-task",
  tag: WS_METHODS.capriUpdateTask,
});

export const capriUpsertMemory = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:upsert-memory",
  tag: WS_METHODS.capriUpsertMemory,
});

export const capriDeleteMemory = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:delete-memory",
  tag: WS_METHODS.capriDeleteMemory,
});

export const capriUpdateEngram = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:update-engram",
  tag: WS_METHODS.capriUpdateEngram,
});

export const capriUpdatePolicy = createEnvironmentRpcCommand(connectionAtomRuntime, {
  label: "environment-data:capri:update-policy",
  tag: WS_METHODS.capriUpdatePolicy,
});
