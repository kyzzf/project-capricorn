import { describe, expect, it } from "vite-plus/test";
import { frameIntervalMsForState, renderCapriConstructFrame, stateLabel } from "./CapriAsciiEngine";

const ALL_STATES = [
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
] as const;

describe("CAPRI — Living Construct ASCII Engine", () => {
  it("renders deterministic 7x15 frames for every behavioral state", () => {
    for (const state of ALL_STATES) {
      const frameA = renderCapriConstructFrame(state, 4, false);
      const frameB = renderCapriConstructFrame(state, 4, false);
      expect(frameA).toBe(frameB);

      const lines = frameA.split("\n");
      expect(lines).toHaveLength(7);
      for (const line of lines) {
        expect(line).toHaveLength(15);
      }
      expect(frameIntervalMsForState(state)).toBeGreaterThanOrEqual(100);
      expect(stateLabel(state).length).toBeGreaterThan(0);
    }
  });

  it("freezes animation deterministically when reducedMotion is enabled", () => {
    const f0 = renderCapriConstructFrame("synthesizing", 0, true);
    const f9 = renderCapriConstructFrame("synthesizing", 9, true);
    expect(f0).toBe(f9);
  });
});
