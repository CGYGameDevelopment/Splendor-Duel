import { NO_WORK, THINK_MS, add, perSecond } from './measure';
import type { SpeedResult, Work } from './measure';

/** Positions the Python bot looks at per decision by default: 16 worlds, 512 rounds. */
const DESKTOP_POSITIONS = 16 * 512;

export interface Results {
  device: string;
  /** Workers a real game uses here. */
  gameSize: number;
  speeds: readonly SpeedResult[];
  minutes: readonly Work[];
  /** Longest time the page went without drawing, in milliseconds. */
  longestFreezeMs: number;
  /** Battery level from 0 to 1 at the start and now, where the browser tells. */
  battery: { start: number; now: number; charging: boolean } | null;
  /** Whether the page was ever hidden, which spoils the timings. */
  wasHidden: boolean;
  /** Why the check ended early, if it did. */
  problem: string | null;
}

const percent = (part: number, whole: number) => `${Math.round((part / whole) * 100)}%`;

/** Positions per second for each worker count, over both passes. */
export function speedBySize(speeds: readonly SpeedResult[]): Map<number, number> {
  const work = new Map<number, Work>();
  for (const speed of speeds) work.set(speed.workers, add(work.get(speed.workers) ?? NO_WORK, speed.work));
  return new Map([...work].map(([workers, done]) => [workers, perSecond(done)]));
}

/** The results as text to copy. */
export function report(results: Results): string {
  const { speeds, minutes, gameSize, battery } = results;
  const lines = ['Splendor Duel phone check', results.device];

  const bySize = speedBySize(speeds);
  if (bySize.size > 0) {
    lines.push('', `AI first ready after ${(speeds[0].loadMs / 1000).toFixed(1)} s`, 'Positions per second:');
    for (const [workers, speed] of [...bySize].sort(([a], [b]) => a - b)) {
      lines.push(`  ${workers} worker${workers === 1 ? '' : 's'}: ${Math.round(speed)}${workers === gameSize ? ' (used in games)' : ''}`);
    }
    const speed = bySize.get(gameSize);
    if (speed !== undefined) {
      const each = (speed * THINK_MS) / 1000;
      lines.push(`In ${THINK_MS / 1000} s: ${Math.round(each)} positions, ${percent(each, DESKTOP_POSITIONS)} of the desktop bot's ${DESKTOP_POSITIONS}`);
    }
  }

  if (minutes.length > 0) {
    lines.push('', `Long run with ${gameSize} worker${gameSize === 1 ? '' : 's'}, positions per second by minute:`,
      `  ${minutes.map(work => Math.round(perSecond(work))).join(', ')}`,
      `Last minute at ${percent(perSecond(minutes[minutes.length - 1]), perSecond(minutes[0]))} of the first`);
  }

  lines.push('', `Longest page freeze: ${Math.round(results.longestFreezeMs)} ms`);
  if (battery) {
    lines.push(`Battery: ${Math.round(battery.start * 100)}% to ${Math.round(battery.now * 100)}%${battery.charging ? ' (charging)' : ''}`);
  }
  if (results.wasHidden) lines.push('Note: the page was hidden for part of the check, so the numbers may be too low');
  if (results.problem) lines.push(`Ended early: ${results.problem}`);
  return lines.join('\n');
}
