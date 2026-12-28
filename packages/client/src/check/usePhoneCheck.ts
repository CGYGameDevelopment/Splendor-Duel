import { useEffect, useRef, useState } from 'react';
import { MAX_WORKERS, defaultPoolSize, openWorkerPool } from '../ai/workerPool';
import { WORLDS, measure } from './measure';
import { samplePositions } from './positions';
import type { Results } from './report';

/** Not in the DOM types: only Chrome has it. */
interface Battery { level: number; charging: boolean }
type BatteryNavigator = Navigator & { getBattery?: () => Promise<Battery> };

const POSITIONS = 12;
const THINKS_PER_PASS = 3;

export interface PhoneCheck {
  /** What is being measured, or null when nothing is. */
  stage: string | null;
  results: Results | null;
  start: (longRunMinutes: number) => void;
  stop: () => void;
}

/** Calls `onGap` with the time between frames until aborted. */
function watchFrames(signal: AbortSignal, onGap: (ms: number) => void): void {
  let last: number | null = null;
  const frame = (now: number) => {
    if (signal.aborted) return;
    // Hidden pages draw nothing, which is no freeze.
    if (last !== null && !document.hidden) onGap(now - last);
    last = document.hidden ? null : now;
    requestAnimationFrame(frame);
  };
  document.addEventListener('visibilitychange', () => { last = null; }, { signal });
  requestAnimationFrame(frame);
}

async function runCheck(
  longRunMinutes: number,
  stop: AbortSignal,
  onStage: (stage: string) => void,
  onResults: (results: Results) => void,
): Promise<void> {
  const cores = navigator.hardwareConcurrency || 1;
  const gameSize = defaultPoolSize();
  let results: Results = {
    device: `${cores} cores, screen ${screen.width}x${screen.height}\n${navigator.userAgent}`,
    gameSize,
    speeds: [],
    minutes: [],
    longestFreezeMs: 0,
    battery: null,
    wasHidden: document.hidden,
    problem: null,
  };
  const update = (change: Partial<Results>) => { results = { ...results, ...change }; };

  const over = new AbortController();
  document.addEventListener('visibilitychange', () => update({ wasHidden: true }), { signal: over.signal });
  watchFrames(over.signal, gap => {
    if (gap > results.longestFreezeMs) update({ longestFreezeMs: gap });
  });
  // The phone would otherwise lock during the long run. Not every browser allows it.
  const awake = await navigator.wakeLock?.request('screen').catch(() => null);
  const battery = await (navigator as BatteryNavigator).getBattery?.().catch(() => null);
  const charge = battery?.level;
  const share = () => {
    if (battery && charge !== undefined) {
      update({ battery: { start: charge, now: battery.level, charging: battery.charging } });
    }
    onResults(results);
  };

  try {
    await measure({
      openPool: size => openWorkerPool(WORLDS, size),
      positions: samplePositions(POSITIONS),
      signal: stop,
      onStage,
      onSpeed: speed => { update({ speeds: [...results.speeds, speed] }); share(); },
      onMinute: work => { update({ minutes: [...results.minutes, work] }); share(); },
    }, {
      sizes: Array.from({ length: Math.min(MAX_WORKERS, cores) }, (_, i) => i + 1),
      thinks: THINKS_PER_PASS,
      longRunSize: gameSize,
      longRunMinutes,
    });
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    update({ problem: stop.aborted ? 'stopped by hand' : reason });
  } finally {
    over.abort();
    await awake?.release();
  }
  share();
}

export function usePhoneCheck(): PhoneCheck {
  const [stage, setStage] = useState<string | null>(null);
  const [results, setResults] = useState<Results | null>(null);
  const running = useRef<AbortController | null>(null);
  useEffect(() => () => running.current?.abort(), []);

  const start = (longRunMinutes: number) => {
    const stopper = new AbortController();
    running.current = stopper;
    setResults(null);
    setStage('Starting');
    void runCheck(longRunMinutes, stopper.signal, setStage, setResults).finally(() => setStage(null));
  };
  return { stage, results, start, stop: () => running.current?.abort() };
}
