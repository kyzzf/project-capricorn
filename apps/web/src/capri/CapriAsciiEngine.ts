import type { CapriVisualState } from "@t3tools/contracts";

export interface CapriVisualPreferences {
  readonly visible: boolean;
  readonly size: "sm" | "md" | "lg";
  readonly movementIntensity: "off" | "subtle" | "fluid";
  readonly theme: "cyan" | "amber" | "emerald" | "crimson";
}

export const DEFAULT_CAPRI_VISUAL_PREFS: CapriVisualPreferences = {
  visible: true,
  size: "md",
  movementIntensity: "subtle",
  theme: "cyan",
};

const DENSITY_CHARS = [" ", "·", ":", "░", "▒", "▓", "█"] as const;
const GLITCH_CHARS = ["/", "\\", "┼", "╳", "░", "▓", "·", " "] as const;

const WIDTH = 15;
const HEIGHT = 7;
const CX = (WIDTH - 1) / 2;
const CY = (HEIGHT - 1) / 2;

export function frameIntervalMsForState(state: CapriVisualState): number {
  switch (state) {
    case "dormant":
      return 420;
    case "listening":
      return 240;
    case "thinking":
      return 160;
    case "synthesizing":
      return 130;
    case "awaiting_input":
      return 220;
    case "dispatching":
      return 120;
    case "executing":
      return 180;
    case "warning":
      return 150;
    case "completed":
      return 190;
    case "error":
      return 110;
  }
}

/** Deterministic, zero-LLM ASCII/Unicode holographic construct frame generator. */
export function renderCapriConstructFrame(
  state: CapriVisualState,
  tick: number,
  reducedMotion: boolean,
): string {
  const t = reducedMotion ? 0 : tick * 0.35;
  const rows: string[] = [];

  for (let y = 0; y < HEIGHT; y++) {
    let line = "";
    for (let x = 0; x < WIDTH; x++) {
      const dx = (x - CX) / 1.95;
      const dy = y - CY;
      const dist = Math.sqrt(dx * dx + dy * dy);
      const angle = Math.atan2(dy, dx);

      let energy = 0;

      switch (state) {
        case "dormant": {
          const breathe = 2.4 + Math.sin(t * 0.55) * 0.32;
          energy = 1 - dist / breathe + Math.sin(angle * 3 + t * 0.3) * 0.08;
          break;
        }
        case "listening": {
          const lean = dx * 0.14 * Math.cos(t * 0.8);
          const radius = 2.55 + Math.sin(t * 1.1) * 0.25;
          energy = 1 - dist / radius + lean + Math.cos(angle * 2 - t) * 0.1;
          break;
        }
        case "thinking": {
          const swirl = Math.sin(angle * 3 + t * 1.4 - dist * 1.1) * 0.28;
          energy = 1 - dist / 2.7 + swirl;
          break;
        }
        case "synthesizing": {
          const lobe1 = Math.hypot(dx - Math.cos(t) * 0.85, dy - Math.sin(t) * 0.5);
          const lobe2 = Math.hypot(dx + Math.cos(t) * 0.85, dy + Math.sin(t) * 0.5);
          const lobe3 = Math.hypot(dx - Math.sin(t * 1.3) * 0.6, dy + Math.cos(t * 1.3) * 0.6);
          const merged = Math.min(lobe1, lobe2, lobe3);
          energy = 1 - merged / 2.2 + 0.12;
          break;
        }
        case "awaiting_input": {
          const pulse = 2.1 + Math.abs(Math.sin(t * 1.1)) * 0.85;
          const ring = Math.abs(dist - pulse * 0.72) < 0.42 ? 0.35 : 0;
          energy = Math.max(1 - dist / pulse, ring);
          break;
        }
        case "dispatching": {
          const drift = Math.sin((x - tick * 0.9) * 0.7) * 0.24;
          const directional = 1 - Math.hypot(dx - 0.55, dy) / 2.6 + drift;
          energy = directional;
          break;
        }
        case "executing": {
          const wave = Math.sin(dist * 2.2 - t * 1.8) * 0.22;
          energy = 1 - dist / 2.65 + wave;
          break;
        }
        case "warning": {
          const jitter = (x * 7 + y * 13 + tick) % 5 === 0 ? -0.25 : 0.15;
          energy = 1 - dist / 2.5 + jitter;
          break;
        }
        case "completed": {
          const halo = Math.abs(dist - 1.9) < 0.35 ? 0.45 : 0;
          energy = Math.max(1 - dist / 2.3, halo);
          break;
        }
        case "error": {
          const hash = (x * 17 + y * 31 + tick * 7) % 11;
          if (dist < 2.6 && hash < 4) {
            line += GLITCH_CHARS[(x + y + tick) % GLITCH_CHARS.length];
            continue;
          }
          energy = 1 - dist / 2.35 - 0.15;
          break;
        }
      }

      if (energy <= 0.08) {
        line += " ";
      } else {
        const clamped = Math.max(0, Math.min(0.999, energy));
        const idx = Math.floor(clamped * DENSITY_CHARS.length);
        line += DENSITY_CHARS[idx];
      }
    }
    rows.push(line);
  }

  return rows.join("\n");
}

export function stateLabel(state: CapriVisualState): string {
  switch (state) {
    case "dormant":
      return "DORMANT";
    case "listening":
      return "LISTENING";
    case "thinking":
      return "THINKING";
    case "synthesizing":
      return "SYNTHESIZING";
    case "awaiting_input":
      return "AWAITING INPUT";
    case "dispatching":
      return "DISPATCHING";
    case "executing":
      return "EXECUTING";
    case "warning":
      return "BLACKWALL HOLD";
    case "completed":
      return "CONVERGED";
    case "error":
      return "ANOMALY";
  }
}
